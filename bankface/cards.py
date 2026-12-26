"""Card numbers (PANs): Luhn check, masking and the public test cards used here.

Only **test** card numbers are used in this project. The three built-in ones are
the well-known test PANs that payment providers publish for integration testing;
they are not real accounts. The Luhn check is the same checksum that every
payment card number satisfies.
"""

from __future__ import annotations

import re

# Widely published test numbers (Visa / Mastercard test PANs), safe to show.
TEST_CARDS = {
    "4111111111111111": "Visa test card",
    "4012888888881881": "Visa test card",
    "5555555555554444": "Mastercard test card",
}

_DIGITS = re.compile(r"^\d{12,19}$")


class CardError(ValueError):
    """Malformed card number."""


def normalize(pan: str) -> str:
    """Remove spaces and dashes; check length, digits and the Luhn checksum."""
    if not isinstance(pan, str):
        raise CardError("card number must be a string")
    p = re.sub(r"[\s-]", "", pan)
    if not _DIGITS.match(p):
        raise CardError("card number must have 12-19 digits")
    if not luhn_valid(p):
        raise CardError("card number fails the Luhn checksum")
    return p


def luhn_valid(pan: str) -> bool:
    """Luhn (mod 10) checksum, as used by all payment card numbers."""
    if not pan.isdigit():
        return False
    total = 0
    for i, ch in enumerate(reversed(pan)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def luhn_check_digit(partial: str) -> str:
    """The digit that makes ``partial + digit`` Luhn-valid."""
    for d in "0123456789":
        if luhn_valid(partial + d):
            return d
    raise AssertionError("unreachable")


def make_test_pan(seq: int, prefix: str = "400000") -> str:
    """A synthetic 16-digit Luhn-valid number for tests and the evaluation.

    ``400000`` is a Visa-range test prefix; these numbers are not real cards.
    """
    body = f"{prefix}{seq:09d}"[:15]
    return body + luhn_check_digit(body)


def mask(pan: str) -> str:
    """``4111 **** **** 1111``: only the first 4 and last 4 digits are kept."""
    p = normalize(pan)
    return f"{p[:4]} **** **** {p[-4:]}"
