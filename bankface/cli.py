"""Command line: enrol customers at the "branch" and run ATM sessions.

    bankface test-cards
    bankface enroll --card 4111111111111111 --name "Test Customer" --face photo.jpg      # asks for the PIN
    bankface atm    --card 4111111111111111 --face live.jpg [--face live2.jpg] --amount 200
    bankface atm    --card 4111111111111111 --camera 0
    bankface status | show --card ... | unblock --card ... | audit

Faces can be photos (encoded with dlib) or 512-byte ``.bin`` templates.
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


def _camera_faces(index: int, attempts: int):
    """Yield one encoding (or None) per attempt from the webcam."""
    import cv2  # optional dependency

    from .backends import largest_box

    cap = cv2.VideoCapture(index)
    if not cap.isOpened():
        raise RuntimeError(f"cannot open camera {index}")
    try:
        be = _encoder()
        for _ in range(attempts):
            ok, frame = cap.read()
            if not ok:
                yield None
                continue
            import numpy as np

            rgb = np.ascontiguousarray(frame[:, :, ::-1])
            box = largest_box(be.locate(rgb))
            yield be.encode(rgb, [box])[0] if box else None
    finally:
        cap.release()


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
    if a.camera is not None:
        faces = _camera_faces(a.camera, atm.max_face_attempts)
    else:
        if not a.face:
            print("give --face IMAGE (repeatable) or --camera N", file=sys.stderr)
            atm.eject()
            return 2

        def gen():
            for f in a.face:
                try:
                    yield _encode(f)
                except NoFaceError:
                    yield None
        faces = gen()
    for enc in faces:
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
    p.add_argument("--face", action="append", help="live face photo or .bin (repeat for more attempts)")
    p.add_argument("--camera", type=int, help="use this webcam instead of --face")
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
