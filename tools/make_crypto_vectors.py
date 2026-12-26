"""Write tests/crypto_vectors.json: fixed inputs -> card ID, template key and ciphertext.

The Python tests and the browser-code check (tools/check_demo.js) both reproduce
these values, which proves the demo page encrypts exactly like the package.
"""

import hashlib
import hmac
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bankface import crypto, template as tpl  # noqa: E402

hsm = bytes(range(32))
pan, pin = "4111111111111111", "5821"
card_id = hmac.new(hsm, b"bankface card v1|" + pan.encode(), hashlib.sha256).hexdigest()[:32]
enc = np.linspace(-0.25, 0.25, 128)
key_salt, nonce = bytes(range(100, 116)), bytes(range(200, 212))
it = 1000
key = crypto.template_key(pin, key_salt, card_id, hsm, it)
s = crypto.seal_template(tpl.to_bytes(enc), pin, card_id, hsm, it, key_salt, nonce)
out = {"hsm_key": hsm.hex(), "pan": pan, "pin": pin, "card_id": card_id, "iterations": it,
       "template": tpl.to_bytes(enc).hex(), "key_salt": key_salt.hex(), "nonce": nonce.hex(),
       "template_key": key.hex(), "ciphertext": s.ciphertext.hex()}
(ROOT / "tests" / "crypto_vectors.json").write_text(json.dumps(out, indent=1) + "\n")
print(json.dumps(out, indent=1)[:400])
