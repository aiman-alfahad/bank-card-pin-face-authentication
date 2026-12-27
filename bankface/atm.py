"""The ATM session: card -> PIN -> face -> transaction.

::

    atm = ATM(bank, tolerance=0.6)
    atm.insert_card("4111 1111 1111 1111")
    atm.enter_pin("5821")            # 3 wrong in a row -> card blocked
    atm.verify_live(camera_frames)   # only after a correct PIN: live frames + blink; 3 misses -> blocked
    # (atm.present_face(encoding) does the same for one still encoding: tests/offline only)
    atm.withdraw(200)                # only after PIN *and* face
    atm.eject()

The decrypted face template exists only in memory, only between a correct PIN
and the end of the session.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from . import bank as bk
from .crypto import DecryptionError

DEFAULT_TOLERANCE = 0.5  # stricter than the library default 0.6, see README results


@dataclass
class Step:
    ok: bool
    code: str            # e.g. "card_accepted", "pin_wrong", "face_match", "approved"
    message: str
    details: dict = field(default_factory=dict)

    def __str__(self):
        return self.message


class SessionError(RuntimeError):
    """An action was attempted in the wrong order (e.g. face before PIN)."""


def face_distance(a, b) -> float:
    return float(np.linalg.norm(np.asarray(a, dtype=np.float64) - np.asarray(b, dtype=np.float64)))


class ATM:
    def __init__(self, bank: bk.Bank, tolerance: float = DEFAULT_TOLERANCE,
                 max_face_attempts: int = bk.MAX_FACE_ATTEMPTS):
        if not 0 < tolerance < 2:
            raise ValueError("tolerance must be between 0 and 2")
        self.bank = bank
        self.tolerance = float(tolerance)
        self.max_face_attempts = int(max_face_attempts)
        self._reset()

    def _reset(self):
        self.rec: Optional[bk.CardRecord] = None
        self.state = "idle"           # idle | card | face | authenticated | done
        self._template: Optional[np.ndarray] = None
        self.face_attempts = 0

    # ----- steps -----
    def insert_card(self, pan: str) -> Step:
        if self.state != "idle":
            raise SessionError("a card is already inserted")
        try:
            rec = self.bank.get(pan)
        except bk.UnknownCard:
            self.bank.audit.log("card_unknown")
            return Step(False, "card_unknown", "Card not recognised.")
        if rec.status == "blocked":
            self.bank.audit.log("blocked_card_inserted", rec.masked)
            return Step(False, "card_blocked", f"Card blocked ({rec.block_reason}). Please visit your branch.")
        self.rec, self.state = rec, "card"
        self.bank.audit.log("card_inserted", rec.masked)
        return Step(True, "card_accepted", f"Card {rec.masked} accepted. Enter your PIN.")

    def enter_pin(self, pin: str) -> Step:
        if self.state != "card":
            raise SessionError("insert a card first" if self.state == "idle" else "PIN already accepted")
        rec = self.rec
        if self.bank.check_pin(rec, pin):
            try:
                self._template = self.bank.unseal_template(rec, pin)
            except DecryptionError:  # corrupted record: never fall back to PIN-only
                self.bank.block(rec, "face template could not be decrypted")
                self._finish()
                return Step(False, "template_error", "Security error. Card retained, please contact the bank.")
            self.state = "face"
            return Step(True, "pin_ok", "PIN correct. Look at the camera for face verification.",
                        {"face_attempts_left": self.max_face_attempts})
        if rec.status == "blocked":
            self._finish()
            return Step(False, "card_blocked", "Wrong PIN 3 times. Card blocked.")
        left = bk.MAX_PIN_TRIES - rec.pin_failures
        return Step(False, "pin_wrong", f"Wrong PIN. {left} tr{'y' if left == 1 else 'ies'} left.",
                    {"tries_left": left})

    def present_face(self, encoding) -> Step:
        """Compare one 128-d face encoding (``None`` = no face found) with the template.

        Used for tests and offline evaluation. A real ATM uses :meth:`verify_live`,
        which needs several live video frames and a blink, so a photo is not enough.
        """
        if self.state != "face":
            raise SessionError("enter the correct PIN first")
        dist = None if encoding is None else face_distance(self._template, encoding)
        return self._face_result(dist, dist is not None and dist <= self.tolerance)

    def verify_live(self, observations, on_frame=None, verifier_factory=None) -> Step:
        """Live verification from the camera (the ATM path).

        ``observations`` yields one :class:`~bankface.liveness.FaceObservation` per
        video frame (``box=None`` / ``None`` for a frame without a face). Each attempt is a
        :class:`~bankface.liveness.LiveVerifier` (vote over frames + blink); a
        mismatch or a timeout counts as a failed face attempt, and after
        ``max_face_attempts`` failures the card is blocked. ``on_frame(obs, status)``
        is called for every frame (to draw the box and the label above it).
        Returns the final step, or a ``camera_closed`` step if the frames run out.
        """
        from .liveness import LiveVerifier

        if self.state != "face":
            raise SessionError("enter the correct PIN first")
        make = verifier_factory or (lambda: LiveVerifier(self.tolerance))
        v = make()
        last, t = None, 0.0
        for obs in observations:
            if obs is not None:
                t = obs.t
            if obs is None or not obs.has_face:  # a frame without a face
                status = v.update(False, None, None, t)
            else:
                dist = None if obs.encoding is None else face_distance(self._template, obs.encoding)
                status = v.update(True, dist, obs.ear, t, obs.box)
            if on_frame:
                on_frame(obs, status)
            if not status.final:
                continue
            if status.ok:
                return self._face_result(status.distance, True, live=True)
            last = self._face_result(status.distance, False, live=True, reason=status.reason)
            if self.state != "face":           # card blocked
                return last
            v = make()                          # next attempt
        if self.state == "face":
            return last or Step(False, "camera_closed", "Camera closed before the face was verified.")
        return last

    def _face_result(self, dist, ok: bool, live: bool = False, reason: str = "") -> Step:
        rec = self.rec
        self.face_attempts += 1
        left = self.max_face_attempts - self.face_attempts
        extra = {"live": live}
        if dist is not None:
            extra["distance"] = round(dist, 4)
        if ok:
            self.state = "authenticated"
            self._template = None
            self.bank.audit.log("face_match", rec.masked, attempt=self.face_attempts, **extra)
            return Step(True, "face_match",
                        f"Face verified{' live' if live else ''} (distance {dist:.3f}). Choose a transaction.",
                        {"distance": dist, "attempt": self.face_attempts,
                         "liveness": "blink OK" if live else "not checked (offline test)"})
        if dist is None and reason in ("", "no face found"):
            self.bank.audit.log("face_not_found", rec.masked, attempt=self.face_attempts, **extra)
        elif reason and "liveness" in reason:
            self.bank.audit.log("liveness_failed", rec.masked, attempt=self.face_attempts, reason=reason, **extra)
        else:
            self.bank.audit.log("face_mismatch", rec.masked, attempt=self.face_attempts,
                                **({"reason": reason} if reason else {}), **extra)
        if left <= 0:
            self.bank.block(rec, "PIN correct but face did not match: suspected stolen card and PIN")
            self._finish()
            return Step(False, "card_blocked",
                        "Face not verified. Card blocked for your protection; the bank has been alerted.",
                        {"distance": dist, "attempt": self.face_attempts, "reason": reason})
        if reason:
            what = reason[0].upper() + reason[1:]
        else:
            what = "No face found" if dist is None else f"Face does not match (distance {dist:.3f})"
        return Step(False, "face_mismatch", f"{what}. {left} attempt{'s' if left > 1 else ''} left.",
                    {"distance": dist, "face_attempts_left": left, "attempt": self.face_attempts, "reason": reason})

    def withdraw(self, amount: float) -> Step:
        if self.state != "authenticated":
            raise SessionError("PIN and face verification are both required")
        if not amount or amount <= 0:
            return Step(False, "bad_amount", "Invalid amount.")
        self.bank.audit.log("transaction_approved", self.rec.masked, amount=amount)
        self.state = "done"
        return Step(True, "approved", f"Transaction approved: withdraw {amount:g}.", {"amount": amount})

    def eject(self) -> Step:
        masked = self.rec.masked if self.rec else ""
        if self.rec:
            self.bank.audit.log("card_ejected", masked)
        self._reset()
        return Step(True, "ejected", "Card ejected.")

    def _finish(self):
        self._template = None
        self.state = "done"

    # ----- one-call convenience -----
    def authenticate(self, pan: str, pin: str, encodings) -> Step:
        """Run card -> PIN -> faces (iterable of encodings, up to the attempt limit)."""
        s = self.insert_card(pan)
        if not s.ok:
            self.eject()
            return s
        s = self.enter_pin(pin)
        if not s.ok:
            self.eject()
            return s
        for enc in encodings:
            s = self.present_face(enc)
            if s.ok or s.code == "card_blocked":
                break
        else:
            if self.state == "face":
                s = Step(False, "face_mismatch", "No more face images supplied.")
        if self.state != "authenticated":
            self.eject()
        return s
