"""The bank side: customer records, PIN checks, lockout and the audit log.

One JSON file is the "customer database" (``bank.json``). The HSM key lives in a
**separate** file (``hsm.key``), standing in for a hardware security module: a
copy of ``bank.json`` alone holds no PINs and no readable faces.

Rules (as at a real ATM):

* 3 wrong PINs in a row block the card (the counter survives across sessions);
* after a correct PIN, the face gets ``max_face_attempts`` tries in that session;
  if none matches, the card is blocked as *suspected stolen card and PIN*;
* a blocked card has to be unblocked at the branch (``unblock``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np

from . import cards
from . import crypto
from . import template as tpl

MAX_PIN_TRIES = 3
MAX_FACE_ATTEMPTS = 3


class BankError(Exception):
    pass


class UnknownCard(BankError):
    pass


class CardBlocked(BankError):
    pass


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _unb64(s: str) -> bytes:
    return base64.b64decode(s.encode())


class AuditLog:
    """Append-only list of events, optionally mirrored to a JSON-lines file."""

    def __init__(self, path: Optional[os.PathLike] = None, clock: Callable[[], float] = time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.events: List[dict] = []

    def log(self, event: str, card: str = "", **details) -> dict:
        e = {"time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(self.clock())),
             "event": event, "card": card, **details}
        self.events.append(e)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(e) + "\n")
        return e


@dataclass
class CardRecord:
    card_id: str
    masked: str
    customer: str
    pin_salt: bytes
    pin_hash: bytes
    sealed: crypto.SealedTemplate
    status: str = "active"          # active | blocked
    block_reason: str = ""
    pin_failures: int = 0
    enrolled_at: str = ""

    def to_json(self) -> dict:
        return {
            "card_id": self.card_id, "masked": self.masked, "customer": self.customer,
            "status": self.status, "block_reason": self.block_reason,
            "pin_failures": self.pin_failures, "enrolled_at": self.enrolled_at,
            "pin": {"kdf": "scrypt", "n": crypto.SCRYPT_N, "r": crypto.SCRYPT_R,
                    "p": crypto.SCRYPT_P, "salt": _b64(self.pin_salt), "hash": _b64(self.pin_hash)},
            "face_template": {"cipher": "AES-256-GCM", "kdf": "PBKDF2-HMAC-SHA256+HKDF",
                              "iterations": self.sealed.iterations,
                              "key_salt": _b64(self.sealed.key_salt),
                              "nonce": _b64(self.sealed.nonce),
                              "ciphertext": _b64(self.sealed.ciphertext)},
        }

    @classmethod
    def from_json(cls, d: dict) -> "CardRecord":
        t = d["face_template"]
        return cls(
            card_id=d["card_id"], masked=d["masked"], customer=d["customer"],
            pin_salt=_unb64(d["pin"]["salt"]), pin_hash=_unb64(d["pin"]["hash"]),
            sealed=crypto.SealedTemplate(_unb64(t["key_salt"]), _unb64(t["nonce"]),
                                         _unb64(t["ciphertext"]), int(t["iterations"])),
            status=d.get("status", "active"), block_reason=d.get("block_reason", ""),
            pin_failures=int(d.get("pin_failures", 0)), enrolled_at=d.get("enrolled_at", ""),
        )


class Bank:
    """Customer records + PIN/face rules. ``folder=None`` keeps everything in memory."""

    def __init__(self, folder: Optional[os.PathLike] = None, hsm_key: Optional[bytes] = None,
                 use_hsm: bool = True, iterations: int = crypto.PBKDF2_ITERATIONS,
                 clock: Callable[[], float] = time.time):
        self.folder = Path(folder) if folder else None
        self.iterations = iterations
        self.clock = clock
        self.records: Dict[str, CardRecord] = {}
        if use_hsm and hsm_key is None:
            hsm_key = self._load_or_create_hsm_key()
        self.hsm_key = hsm_key if use_hsm else None
        self.audit = AuditLog(self.folder / "audit.jsonl" if self.folder else None, clock)
        self._load()

    # ---------- storage ----------
    @property
    def db_path(self) -> Optional[Path]:
        return self.folder / "bank.json" if self.folder else None

    def _load_or_create_hsm_key(self) -> bytes:
        if self.folder is None:
            return crypto.new_hsm_key()
        p = self.folder / "hsm.key"
        if p.exists():
            k = p.read_bytes()
            if len(k) != crypto.HSM_KEY_BYTES:
                raise BankError(f"{p} must contain {crypto.HSM_KEY_BYTES} bytes")
            return k
        self.folder.mkdir(parents=True, exist_ok=True)
        k = crypto.new_hsm_key()
        p.write_bytes(k)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        return k

    def _load(self) -> None:
        p = self.db_path
        if p and p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if data.get("hsm") != (self.hsm_key is not None):
                raise BankError("this database was created with a different HSM setting")
            self.records = {d["card_id"]: CardRecord.from_json(d) for d in data["cards"]}

    def save(self) -> None:
        p = self.db_path
        if not p:
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        data = {"format": "bankface-db/1", "hsm": self.hsm_key is not None,
                "cards": [r.to_json() for r in self.records.values()]}
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(p)

    # ---------- cards ----------
    def card_id(self, pan: str) -> str:
        """Records are keyed by a keyed hash of the card number, not the number itself."""
        p = cards.normalize(pan).encode()
        if self.hsm_key is not None:
            return hmac.new(self.hsm_key, b"bankface card v1|" + p, hashlib.sha256).hexdigest()[:32]
        return hashlib.sha256(b"bankface card v1|" + p).hexdigest()[:32]

    def get(self, pan: str) -> CardRecord:
        cid = self.card_id(pan)
        if cid not in self.records:
            raise UnknownCard("card not known to this bank")
        return self.records[cid]

    def enrol(self, pan: str, pin: str, encoding, customer: str, overwrite: bool = False,
              enforce_policy: bool = True) -> CardRecord:
        """Branch enrolment: set the PIN and store the face template sealed with it."""
        pan = cards.normalize(pan)
        (crypto.check_pin_policy if enforce_policy else crypto.check_pin_format)(pin)
        cid = self.card_id(pan)
        if cid in self.records and not overwrite:
            raise BankError(f"card {cards.mask(pan)} is already enrolled")
        salt = os.urandom(crypto.SALT_BYTES)
        rec = CardRecord(
            card_id=cid, masked=cards.mask(pan), customer=customer or "customer",
            pin_salt=salt, pin_hash=crypto.hash_pin(pin, salt, self.hsm_key),
            sealed=crypto.seal_template(tpl.to_bytes(encoding), pin, cid, self.hsm_key,
                                        self.iterations),
            enrolled_at=time.strftime("%Y-%m-%d", time.gmtime(self.clock())),
        )
        self.records[cid] = rec
        self.audit.log("enrolled", rec.masked, customer=rec.customer)
        self.save()
        return rec

    def check_pin(self, rec: CardRecord, pin: str) -> bool:
        if rec.status == "blocked":
            raise CardBlocked(rec.block_reason or "card blocked")
        ok = crypto.verify_pin(pin, rec.pin_salt, rec.pin_hash, self.hsm_key)
        if ok:
            rec.pin_failures = 0
            self.audit.log("pin_ok", rec.masked)
        else:
            rec.pin_failures += 1
            self.audit.log("pin_wrong", rec.masked, failures=rec.pin_failures)
            if rec.pin_failures >= MAX_PIN_TRIES:
                self.block(rec, "3 wrong PINs")
        self.save()
        return ok

    def unseal_template(self, rec: CardRecord, pin: str) -> np.ndarray:
        """Decrypt the face template. Only possible with the right PIN (and HSM key)."""
        return tpl.from_bytes(crypto.open_template(rec.sealed, pin, rec.card_id, self.hsm_key))

    def block(self, rec: CardRecord, reason: str) -> None:
        rec.status, rec.block_reason = "blocked", reason
        self.audit.log("card_blocked", rec.masked, reason=reason)
        self.save()

    def unblock(self, pan: str) -> CardRecord:
        rec = self.get(pan)
        rec.status, rec.block_reason, rec.pin_failures = "active", "", 0
        self.audit.log("card_unblocked", rec.masked)
        self.save()
        return rec
