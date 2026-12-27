"""Command line: enrol customers at the "branch" and run ATM sessions.

    bankface test-cards
    bankface enroll --card 4111111111111111 --name "Test Customer" --face photo.jpg      # asks for the PIN
    bankface atm    --card 4111111111111111 [--camera 0] --amount 200     # live camera + blink
    bankface atm    --card ... --image test.jpg     # OFFLINE TESTS ONLY, never at a real ATM
    bankface status | show --card ... | unblock --card ... | audit

At the ATM the face is checked live: after a correct PIN the camera opens, a box
follows the face with the result written above it, the decision is a vote over
several frames and the customer must blink (a held-up photo does not blink).
``--image`` exists only for tests and offline evaluation: anyone can hold up or
upload a photo, so it must never be used at a real ATM.
Enrolment faces can be photos (encoded with dlib) or 512-byte ``.bin`` templates.
Exit codes: 0 approved / ok, 1 denied, 2 input error.
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from typing import List, Optional

from . import __version__, cards, crypto
from .atm import ATM, DEFAULT_TOLERANCE
from .bank import Bank, BankError, CardBlocked, UnknownCard
from .face import NoFaceError, encode_file

DEFAULT_BANK = "bank_data"


def _bank(a) -> Bank:
    return Bank(a.bank, use_hsm=not a.no_hsm)


def _pin(a, prompt="PIN: ") -> str:
    return a.pin if a.pin is not None else getpass.getpass(prompt)


_backend = None


def _encoder():
    global _backend
    if _backend is None:
        from .backends import DlibBackend

        _backend = DlibBackend()
    return _backend


def _encode(path):
    if str(path).lower().endswith(".bin"):
        return encode_file(None, path)
    return encode_file(_encoder(), path)


def cmd_test_cards(a) -> int:
    for pan, what in cards.TEST_CARDS.items():
        print(f"{pan}  {cards.mask(pan)}  {what}")
    print("(public test numbers, not real cards)")
    return 0


def cmd_enroll(a) -> int:
    cards.normalize(a.card)
    bank = _bank(a)
    pin = _pin(a, "New PIN (4-6 digits): ")
    crypto.check_pin_policy(pin)
    if a.pin is None and getpass.getpass("Repeat PIN: ") != pin:
        print("PINs do not match", file=sys.stderr)
        return 2
    enc = _encode(a.face)
    rec = bank.enrol(a.card, pin, enc, a.name, overwrite=a.overwrite)
    print(f"enrolled {rec.masked} for {rec.customer}: PIN stored as scrypt hash, "
          f"face template stored encrypted (AES-256-GCM, key from PIN"
          f"{' + HSM key' if bank.hsm_key else ''})")
    return 0


def _live_camera(atm, a):
    """PIN accepted -> open the camera -> live box + status -> time-boxed attempts -> final result.

    The camera is released as soon as the ATM has decided (verified, or card blocked).
    """
    try:
        from .camera import LiveCamera

        cam = LiveCamera(_encoder(), index=a.camera, window=None if a.headless else "ATM camera (q = cancel)")
    except Exception as e:  # no OpenCV, no camera, no dlib
        print(f"camera not available: {e}", file=sys.stderr)
        return None
    print("Camera on. Look at it; blink when asked.")
    last = {"state": None}

    def on_frame(obs, status):
        cam.show(obs, status)
        if status.state != last["state"]:
            last["state"] = status.state
            if not status.final:
                print(f"  {status.step}: {status.label}  ({status.remaining:.0f} s left)")
        if status.final:
            last["state"] = None
            n = atm.face_attempts + 1
            if status.ok:
                print(f"  attempt {n} of {atm.max_face_attempts}: {status.label}")
            else:
                print(f"  attempt {n} of {atm.max_face_attempts}: {status.label} - {status.reason}")

    try:
        return atm.verify_live(cam.observations(), on_frame=on_frame)
    finally:
        cam.close()
        print("Camera off.")


def _result_block(atm, step, card) -> str:
    """The final, printable result of the live check (like an ATM receipt)."""
    import datetime

    d = step.details or {}
    if step.ok:
        title = "VERIFIED - access granted"
    elif step.code == "card_blocked":
        title = "REJECTED - card blocked"
    else:
        title = "REJECTED"
    lines = ["=" * 44, f"  {title}", "-" * 44,
             f"  card       {cards.mask(card)}",
             f"  time       {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"]
    if d.get("distance") is not None:
        lines.append(f"  distance   {d['distance']:.3f} (tolerance {atm.tolerance:.2f})")
    if step.ok:
        lines.append(f"  liveness   {d.get('liveness', 'blink OK')}")
    elif d.get("reason"):
        lines.append(f"  reason     {d['reason']}")
    if d.get("attempt"):
        lines.append(f"  attempt    {d['attempt']} of {atm.max_face_attempts}")
    lines.append("=" * 44)
    return "\n".join(lines)


def cmd_atm(a) -> int:
    bank = _bank(a)
    atm = ATM(bank, tolerance=a.tolerance)
    s = atm.insert_card(a.card)
    print(s)
    if not s.ok:
        return 1
    tries = 0
    while True:
        pin = _pin(a)
        s = atm.enter_pin(pin)
        print(s)
        tries += 1
        if s.ok:
            break
        if s.code == "card_blocked" or a.pin is not None:
            atm.eject()
            return 1
    if not a.image:
        s = _live_camera(atm, a)
        if s is None:
            atm.eject()
            return 2
        print(s)
        print(_result_block(atm, s, a.card))
    else:
        print("[offline test mode: still images, no liveness check - not for ATM use]")
        for f in a.image:
            try:
                enc = _encode(f)
            except NoFaceError:
                enc = None
            s = atm.present_face(enc)
            print(s)
            if s.ok or s.code == "card_blocked":
                break
    if atm.state != "authenticated":
        if atm.state == "face":
            print("Not enough face images; session cancelled.")
        atm.eject()
        return 1
    print(atm.withdraw(a.amount))
    atm.eject()
    return 0


def cmd_status(a) -> int:
    bank = _bank(a)
    if not bank.records:
        print("no cards enrolled")
    for r in bank.records.values():
        extra = f" ({r.block_reason})" if r.block_reason else ""
        print(f"{r.masked}  {r.customer:<20} {r.status}{extra}  wrong PINs: {r.pin_failures}")
    return 0


def cmd_show(a) -> int:
    print(json.dumps(_bank(a).get(a.card).to_json(), indent=2))
    return 0


def cmd_unblock(a) -> int:
    r = _bank(a).unblock(a.card)
    print(f"{r.masked} unblocked")
    return 0


def cmd_audit(a) -> int:
    bank = _bank(a)
    p = bank.audit.path
    if not p or not p.exists():
        print("audit log is empty")
        return 0
    for line in p.read_text(encoding="utf-8").splitlines()[-a.n:]:
        print(line)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="bankface", description="Bank card PIN + face authentication (simulation)")
    ap.add_argument("--version", action="version", version=f"bankface {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, card=True):
        p.add_argument("--bank", default=DEFAULT_BANK, help="bank data folder (default: %(default)s)")
        p.add_argument("--no-hsm", action="store_true",
                       help="demo only: no separate HSM key (shows why it is needed)")
        if card:
            p.add_argument("--card", required=True, help="card number (test numbers only)")

    p = sub.add_parser("test-cards", help="list the built-in public test card numbers")
    p.set_defaults(fn=cmd_test_cards)

    p = sub.add_parser("enroll", help="branch enrolment: PIN + face template")
    common(p)
    p.add_argument("--name", default="customer")
    p.add_argument("--face", required=True, help="photo or 512-byte .bin template")
    p.add_argument("--pin", help="PIN (otherwise asked without echo)")
    p.add_argument("--overwrite", action="store_true")
    p.set_defaults(fn=cmd_enroll)

    p = sub.add_parser("atm", help="ATM session: card, PIN, face, withdrawal")
    common(p)
    p.add_argument("--pin", help="PIN (otherwise asked without echo, up to 3 times)")
    p.add_argument("--camera", type=int, default=0, help="webcam index for the live check (default 0)")
    p.add_argument("--headless", action="store_true", help="no video window; print the live status instead")
    p.add_argument("--image", "--face", dest="image", action="append",
                   help="OFFLINE TESTS ONLY (no liveness): still photo or .bin per attempt; "
                        "never use at a real ATM, anyone can show a photo")
    p.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    p.add_argument("--amount", type=float, default=100)
    p.set_defaults(fn=cmd_atm)

    p = sub.add_parser("status", help="list enrolled cards")
    common(p, card=False)
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("show", help="print what the bank stores for a card (no PIN, face encrypted)")
    common(p)
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("unblock", help="branch: unblock a card")
    common(p)
    p.set_defaults(fn=cmd_unblock)

    p = sub.add_parser("audit", help="show the last audit events")
    common(p, card=False)
    p.add_argument("-n", type=int, default=20)
    p.set_defaults(fn=cmd_audit)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except (cards.CardError, crypto.PinError, BankError, NoFaceError, FileNotFoundError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1 if isinstance(e, (UnknownCard, CardBlocked)) else 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
