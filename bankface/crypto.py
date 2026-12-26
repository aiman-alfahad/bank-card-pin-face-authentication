"""PIN hashing and the PIN-bound encryption of face templates.

What the bank stores for each card (see :mod:`bankface.bank`):

* the **PIN hash**: ``scrypt(HMAC(hsm_key, PIN), salt)``. The PIN itself is never
  stored. Checking a PIN costs one scrypt call.
* the **face template, encrypted**: AES-256-GCM with a key derived from the PIN::

      k_pin = PBKDF2-HMAC-SHA256(PIN, key_salt, 200 000 iterations)   # 32 bytes
      key   = HKDF-SHA256(ikm=k_pin, salt=hsm_key, info="bankface template key v1|" + card_id)
      blob  = AES-256-GCM(key, nonce, template_512_bytes, aad="bankface/v1|card=<card_id>")

  So the face template is literally "saved with the PIN": without the right PIN
  it cannot be decrypted, and the AAD binds the ciphertext to its card, so a
  template copied onto another card's record is rejected.

``hsm_key`` stands for a secret that a real bank keeps inside a hardware
security module (HSM), separate from the customer database. A 4-6 digit PIN has
only 10^4-10^6 values, so anyone holding the database *and* knowing every other
input could simply try them all offline; the HSM key is what makes a stolen
database useless on its own. It is optional here (``hsm_key=None``) so the
weakness can be demonstrated, see ``tools/run_attack_evaluation.py``.

This is a teaching/portfolio simulation, not certified banking software.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from dataclasses import dataclass
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = 1
PBKDF2_ITERATIONS = 200_000
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1
SALT_BYTES = 16
NONCE_BYTES = 12
HSM_KEY_BYTES = 32

_PIN_RE = re.compile(r"^\d{4,6}$")

# Predictable PINs refused at enrolment (a small illustrative blocklist).
WEAK_PINS = frozenset(
    [d * n for d in "0123456789" for n in (4, 5, 6)]
    + ["1234", "12345", "123456", "4321", "54321", "654321", "2580", "0852",
       "1212", "1122", "1313", "2000", "2001", "1010", "6969", "0123", "9876",
       "1004", "7777", "0007", "2468", "1357", "1478", "3690"]
)


class PinError(ValueError):
    """PIN does not follow the PIN policy."""


class DecryptionError(Exception):
    """Wrong PIN, wrong HSM key, wrong card or tampered data (indistinguishable)."""


def check_pin_format(pin: str) -> str:
    if not isinstance(pin, str) or not _PIN_RE.match(pin):
        raise PinError("the PIN must be 4 to 6 digits")
    return pin


def check_pin_policy(pin: str) -> str:
    """Format check plus the weak-PIN blocklist (used when a PIN is set)."""
    check_pin_format(pin)
    if pin in WEAK_PINS or _is_run(pin):
        raise PinError("this PIN is too easy to guess; choose another one")
    return pin


def _is_run(pin: str) -> bool:
    steps = {int(b) - int(a) for a, b in zip(pin, pin[1:])}
    return len(steps) == 1 and steps.pop() in (1, -1)


def new_hsm_key() -> bytes:
    return os.urandom(HSM_KEY_BYTES)


def _peppered(pin: str, hsm_key: Optional[bytes]) -> bytes:
    p = pin.encode()
    if hsm_key is None:
        return p
    return hmac.new(hsm_key, b"bankface pin v1|" + p, hashlib.sha256).digest()


def hash_pin(pin: str, salt: bytes, hsm_key: Optional[bytes] = None) -> bytes:
    return hashlib.scrypt(_peppered(pin, hsm_key), salt=salt, n=SCRYPT_N, r=SCRYPT_R,
                          p=SCRYPT_P, dklen=32, maxmem=64 * 1024 * 1024)


def verify_pin(pin: str, salt: bytes, expected: bytes, hsm_key: Optional[bytes] = None) -> bool:
    try:
        check_pin_format(pin)
    except PinError:
        return False
    return hmac.compare_digest(hash_pin(pin, salt, hsm_key), expected)


def aad_for(card_id: str) -> bytes:
    return f"bankface/v{VERSION}|card={card_id}".encode()


def template_key(pin: str, key_salt: bytes, card_id: str, hsm_key: Optional[bytes] = None,
                 iterations: int = PBKDF2_ITERATIONS) -> bytes:
    k_pin = hashlib.pbkdf2_hmac("sha256", pin.encode(), key_salt, iterations, dklen=32)
    return HKDF(algorithm=hashes.SHA256(), length=32,
                salt=hsm_key if hsm_key is not None else b"",
                info=f"bankface template key v{VERSION}|{card_id}".encode()).derive(k_pin)


@dataclass
class SealedTemplate:
    key_salt: bytes
    nonce: bytes
    ciphertext: bytes  # 512 bytes of template + 16-byte GCM tag
    iterations: int = PBKDF2_ITERATIONS


def seal_template(template: bytes, pin: str, card_id: str, hsm_key: Optional[bytes] = None,
                  iterations: int = PBKDF2_ITERATIONS, key_salt: Optional[bytes] = None,
                  nonce: Optional[bytes] = None) -> SealedTemplate:
    """Encrypt a 512-byte template with a key derived from the PIN (+ HSM key).

    ``key_salt`` and ``nonce`` are random unless given (fixed values are only for
    test vectors; never reuse a nonce with the same key).
    """
    key_salt = key_salt if key_salt is not None else os.urandom(SALT_BYTES)
    nonce = nonce if nonce is not None else os.urandom(NONCE_BYTES)
    key = template_key(pin, key_salt, card_id, hsm_key, iterations)
    ct = AESGCM(key).encrypt(nonce, template, aad_for(card_id))
    return SealedTemplate(key_salt, nonce, ct, iterations)


def open_template(sealed: SealedTemplate, pin: str, card_id: str,
                  hsm_key: Optional[bytes] = None) -> bytes:
    """Decrypt; raises :class:`DecryptionError` for any wrong input or tampering."""
    key = template_key(pin, sealed.key_salt, card_id, hsm_key, sealed.iterations)
    try:
        return AESGCM(key).decrypt(sealed.nonce, sealed.ciphertext, aad_for(card_id))
    except InvalidTag:
        raise DecryptionError("template could not be decrypted") from None
