"""PIN + face two-factor authentication for bank cards (a simulation).

The customer's 128-d face template is stored encrypted with a key derived from
their PIN; at the ATM the PIN is checked first, and only then is the template
decrypted and compared with the live face.
"""

__version__ = "1.1.0"

from .atm import ATM, Step  # noqa: F401
from .bank import Bank  # noqa: F401
