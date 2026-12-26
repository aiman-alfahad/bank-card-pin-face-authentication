"""Unit tests: cards, PIN policy, template encryption, bank rules, ATM flow, evaluation, CLI.

No face model is needed: faces are synthetic 128-d vectors or .bin templates.
"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from bankface import cards, crypto, evaluation as E, template as tpl
from bankface.atm import ATM, SessionError
from bankface.bank import Bank, BankError, CardBlocked, UnknownCard
from bankface.cli import main as cli

PAN = "4111111111111111"
PAN2 = "4012888888881881"
PIN = "5821"
FAST = 1000  # PBKDF2 iterations in tests (production default: 200 000)


def face(seed, base=None, noise=0.0):
    r = np.random.default_rng(seed)
    v = r.normal(0, 0.09, 128) if base is None else base + r.normal(0, noise, 128)
    return v


ALICE = face(1)
ALICE_LIVE = face(2, ALICE, 0.02)      # distance ~0.23
BOB = face(3)                           # distance ~1.4 to Alice


class TestCards(unittest.TestCase):
    def test_luhn_and_test_cards(self):
        for pan in cards.TEST_CARDS:
            self.assertTrue(cards.luhn_valid(pan))
        self.assertFalse(cards.luhn_valid("4111111111111112"))
        self.assertEqual(cards.normalize("4111 1111-1111 1111"), PAN)
        self.assertEqual(cards.mask(PAN), "4111 **** **** 1111")
        for bad in ("1234", "4111111111111112", "41111111111111x1"):
            with self.assertRaises(cards.CardError):
                cards.normalize(bad)

    def test_make_test_pan(self):
        pans = {cards.make_test_pan(i) for i in range(50)}
        self.assertEqual(len(pans), 50)
        self.assertTrue(all(cards.luhn_valid(p) and len(p) == 16 for p in pans))


class TestPin(unittest.TestCase):
    def test_policy(self):
        crypto.check_pin_policy("5821")
        crypto.check_pin_policy("948316")
        for bad in ("123", "1234567", "12a4", "1234", "0000", "9876", "4567", "2580", "111111"):
            with self.assertRaises(crypto.PinError, msg=bad):
                crypto.check_pin_policy(bad)

    def test_hash_and_verify(self):
        salt = b"s" * 16
        h = crypto.hash_pin(PIN, salt)
        self.assertNotIn(PIN.encode(), h)
        self.assertTrue(crypto.verify_pin(PIN, salt, h))
        self.assertFalse(crypto.verify_pin("5822", salt, h))
        self.assertFalse(crypto.verify_pin("not a pin", salt, h))
        k = crypto.new_hsm_key()
        hk = crypto.hash_pin(PIN, salt, k)
        self.assertNotEqual(h, hk)
        self.assertTrue(crypto.verify_pin(PIN, salt, hk, k))
        self.assertFalse(crypto.verify_pin(PIN, salt, hk, None))


class TestTemplateCrypto(unittest.TestCase):
    def setUp(self):
        self.t = tpl.to_bytes(ALICE)
        self.k = crypto.new_hsm_key()
        self.s = crypto.seal_template(self.t, PIN, "card-A", self.k, FAST)

    def test_roundtrip(self):
        self.assertEqual(len(self.t), 512)
        self.assertEqual(len(self.s.ciphertext), 512 + 16)
        self.assertNotIn(self.t, self.s.ciphertext)
        self.assertEqual(crypto.open_template(self.s, PIN, "card-A", self.k), self.t)

    def test_wrong_pin_cannot_decrypt(self):
        for wrong in ("5820", "1357", "582100"):
            with self.assertRaises(crypto.DecryptionError):
                crypto.open_template(self.s, wrong, "card-A", self.k)

    def test_hsm_key_required(self):
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_template(self.s, PIN, "card-A", None)
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_template(self.s, PIN, "card-A", crypto.new_hsm_key())

    def test_bound_to_card(self):
        with self.assertRaises(crypto.DecryptionError):
            crypto.open_template(self.s, PIN, "card-B", self.k)

    def test_tampering_detected(self):
        for field in ("ciphertext", "nonce", "key_salt"):
            data = bytearray(getattr(self.s, field))
            data[3] ^= 0x01
            bad = crypto.SealedTemplate(**{**self.s.__dict__, field: bytes(data)})
            with self.assertRaises(crypto.DecryptionError, msg=field):
                crypto.open_template(bad, PIN, "card-A", self.k)

    def test_fresh_salt_and_nonce(self):
        s2 = crypto.seal_template(self.t, PIN, "card-A", self.k, FAST)
        self.assertNotEqual(s2.nonce, self.s.nonce)
        self.assertNotEqual(s2.ciphertext, self.s.ciphertext)


class TestVectors(unittest.TestCase):
    """tests/crypto_vectors.json is also reproduced by the browser code (tools/check_demo.js)."""

    def test_vectors(self):
        v = json.loads((Path(__file__).parent / "crypto_vectors.json").read_text())
        hsm = bytes.fromhex(v["hsm_key"])
        b = Bank(hsm_key=hsm)
        self.assertEqual(b.card_id(v["pan"]), v["card_id"])
        k = crypto.template_key(v["pin"], bytes.fromhex(v["key_salt"]), v["card_id"], hsm, v["iterations"])
        self.assertEqual(k.hex(), v["template_key"])
        s = crypto.seal_template(bytes.fromhex(v["template"]), v["pin"], v["card_id"], hsm, v["iterations"],
                                 bytes.fromhex(v["key_salt"]), bytes.fromhex(v["nonce"]))
        self.assertEqual(s.ciphertext.hex(), v["ciphertext"])


class TestBank(unittest.TestCase):
    def test_persistence_and_no_secrets_in_db(self):
        with tempfile.TemporaryDirectory() as d:
            b = Bank(d, iterations=FAST)
            b.enrol(PAN, PIN, ALICE, "Alice Test")
            raw = (Path(d) / "bank.json").read_text()
            self.assertNotIn(PAN, raw)
            self.assertNotIn(PIN, json.dumps(json.loads(raw)["cards"][0]["pin"]))
            self.assertNotIn(tpl.to_bytes(ALICE).hex(), raw)
            self.assertTrue((Path(d) / "hsm.key").exists())
            b2 = Bank(d)  # reload, same HSM key file
            rec = b2.get(PAN)
            self.assertEqual(rec.masked, "4111 **** **** 1111")
            np.testing.assert_allclose(b2.unseal_template(rec, PIN), ALICE.astype("<f4"))

    def test_db_alone_is_useless(self):
        with tempfile.TemporaryDirectory() as d:
            Bank(Path(d) / "a", iterations=FAST).enrol(PAN, PIN, ALICE, "A")
            (Path(d) / "b").mkdir()
            (Path(d) / "b" / "bank.json").write_bytes((Path(d) / "a" / "bank.json").read_bytes())
            thief = Bank(Path(d) / "b")  # creates a different HSM key
            with self.assertRaises(UnknownCard):  # card ids are keyed with the HSM key
                thief.get(PAN)
            rec = next(iter(thief.records.values()))
            with self.assertRaises(crypto.DecryptionError):
                thief.unseal_template(rec, PIN)

    def test_hsm_setting_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            Bank(d, use_hsm=False, iterations=FAST).enrol(PAN, PIN, ALICE, "A")
            with self.assertRaises(BankError):
                Bank(d, use_hsm=True)

    def test_duplicate_and_policy(self):
        b = Bank(iterations=FAST)
        b.enrol(PAN, PIN, ALICE, "A")
        with self.assertRaises(BankError):
            b.enrol(PAN, PIN, ALICE, "A")
        b.enrol(PAN, "7395", BOB, "B", overwrite=True)
        with self.assertRaises(crypto.PinError):
            b.enrol(PAN2, "1234", ALICE, "A")

    def test_three_wrong_pins_block(self):
        b = Bank(iterations=FAST)
        rec = b.enrol(PAN, PIN, ALICE, "A")
        self.assertFalse(b.check_pin(rec, "0001"))
        self.assertTrue(b.check_pin(rec, PIN))          # success resets the counter
        for _ in range(3):
            self.assertFalse(b.check_pin(rec, "0001"))
        self.assertEqual(rec.status, "blocked")
        with self.assertRaises(CardBlocked):
            b.check_pin(rec, PIN)
        b.unblock(PAN)
        self.assertTrue(b.check_pin(rec, PIN))


class TestATM(unittest.TestCase):
    def setUp(self):
        self.bank = Bank(iterations=FAST)
        self.bank.enrol(PAN, PIN, ALICE, "Alice")
        self.atm = ATM(self.bank, tolerance=0.5)

    def test_genuine_customer(self):
        self.assertTrue(self.atm.insert_card(PAN).ok)
        self.assertTrue(self.atm.enter_pin(PIN).ok)
        s = self.atm.present_face(ALICE_LIVE)
        self.assertTrue(s.ok)
        self.assertLess(s.details["distance"], 0.5)
        self.assertEqual(self.atm.withdraw(200).code, "approved")
        self.atm.eject()
        events = [e["event"] for e in self.bank.audit.events]
        self.assertEqual(events[-5:], ["card_inserted", "pin_ok", "face_match",
                                       "transaction_approved", "card_ejected"])

    def test_thief_with_card_and_pin_is_blocked(self):
        s = self.atm.authenticate(PAN, PIN, [BOB, BOB, BOB])
        self.assertFalse(s.ok)
        self.assertEqual(s.code, "card_blocked")
        self.assertEqual(self.bank.get(PAN).status, "blocked")
        self.assertFalse(self.atm.insert_card(PAN).ok)  # stays blocked for the real owner too

    def test_owner_retries_face(self):
        self.atm.insert_card(PAN)
        self.atm.enter_pin(PIN)
        s = self.atm.present_face(None)            # no face in frame
        self.assertEqual(s.code, "face_mismatch")
        self.assertEqual(s.details["face_attempts_left"], 2)
        self.assertTrue(self.atm.present_face(ALICE_LIVE).ok)
        self.assertEqual(self.bank.get(PAN).status, "active")

    def test_wrong_pins(self):
        self.atm.insert_card(PAN)
        self.assertEqual(self.atm.enter_pin("1111").details["tries_left"], 2)
        self.assertEqual(self.atm.enter_pin("2222").details["tries_left"], 1)
        self.assertEqual(self.atm.enter_pin("3333").code, "card_blocked")

    def test_order_enforced(self):
        with self.assertRaises(SessionError):
            self.atm.enter_pin(PIN)
        self.atm.insert_card(PAN)
        with self.assertRaises(SessionError):
            self.atm.present_face(ALICE_LIVE)     # no face check before the PIN
        with self.assertRaises(SessionError):
            self.atm.withdraw(10)
        self.atm.enter_pin(PIN)
        with self.assertRaises(SessionError):
            self.atm.withdraw(10)                 # PIN alone is not enough
        self.assertIsNotNone(self.atm._template)
        self.atm.eject()
        self.assertIsNone(self.atm._template)     # decrypted template wiped

    def test_unknown_card(self):
        self.assertEqual(self.atm.insert_card(PAN2).code, "card_unknown")

    def test_corrupted_record_never_falls_back_to_pin_only(self):
        rec = self.bank.get(PAN)
        ct = bytearray(rec.sealed.ciphertext)
        ct[0] ^= 0xFF
        rec.sealed = crypto.SealedTemplate(rec.sealed.key_salt, rec.sealed.nonce, bytes(ct),
                                           rec.sealed.iterations)
        self.atm.insert_card(PAN)
        s = self.atm.enter_pin(PIN)
        self.assertEqual(s.code, "template_error")
        self.assertEqual(rec.status, "blocked")


class TestEvaluation(unittest.TestCase):
    def setUp(self):
        r = np.random.default_rng(0)
        centers = r.normal(0, 0.09, (60, 128))
        self.enc = {}
        for i, c in enumerate(centers):
            for j in range(1 + i % 5):
                self.enc[(f"p{i}", j + 1)] = (c + r.normal(0, 0.02, 128), None, True, None)
        self.enc[("p0", 99)] = (centers[0], None, False, None)  # not detected: dropped

    def test_scenarios(self):
        g = E.group_by_identity(self.enc)
        self.assertEqual(len(g["p0"]), 1)
        rng = np.random.default_rng(1)
        gen1, gen3 = E.genuine_trials(g, rng)
        th1, th3 = E.thief_trials(g, rng, per_victim=5)
        look = E.lookalike_trials(g, rng, pool=10)
        self.assertEqual(E.macro_acceptance(gen1, [0.5])[0], 1.0)
        self.assertEqual(E.acceptance(gen3, [0.5])[0], 1.0)
        self.assertEqual(E.acceptance(th1, [0.5])[0], 0.0)
        self.assertTrue(np.all(th3 <= th1))           # best of 3 is never worse
        self.assertEqual(len(look), sum(1 for v in g.values() if len(v) >= 2))

    def test_pin_probability_and_ci(self):
        p = E.pin_guess_probability(3, 4)
        self.assertGreater(p, 3e-4)
        self.assertLess(p, 3.2e-4)
        self.assertAlmostEqual(E.pin_guess_probability(3, 4, exclude_weak=False), 3e-4)
        lo, hi = E.wilson(5, 1000)
        self.assertLess(lo, 0.005)
        self.assertGreater(hi, 0.005)


class TestCLI(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli(list(args))
        return code, out.getvalue() + err.getvalue()

    def test_full_flow(self):
        with tempfile.TemporaryDirectory() as d:
            for name, v in (("alice", ALICE), ("alice_live", ALICE_LIVE), ("bob", BOB)):
                (Path(d) / f"{name}.bin").write_bytes(tpl.to_bytes(v))
            bank = str(Path(d) / "bank")
            f = lambda n: str(Path(d) / f"{n}.bin")  # noqa: E731
            code, out = self.run_cli("enroll", "--bank", bank, "--card", PAN, "--pin", PIN,
                                     "--name", "Alice", "--face", f("alice"))
            self.assertEqual(code, 0, out)
            self.assertIn("encrypted", out)
            code, out = self.run_cli("atm", "--bank", bank, "--card", PAN, "--pin", PIN,
                                     "--image", f("alice_live"), "--amount", "50")
            self.assertIn("offline test mode", out)
            self.assertEqual(code, 0, out)
            self.assertIn("approved", out)
            code, out = self.run_cli("atm", "--bank", bank, "--card", PAN, "--pin", "9183",
                                     "--image", f("alice_live"))
            self.assertEqual(code, 1)
            self.assertIn("Wrong PIN", out)
            code, out = self.run_cli("atm", "--bank", bank, "--card", PAN, "--pin", PIN,
                                     "--image", f("bob"), "--image", f("bob"), "--image", f("bob"))
            self.assertEqual(code, 1)
            self.assertIn("blocked", out)
            code, out = self.run_cli("status", "--bank", bank)
            self.assertIn("blocked", out)
            code, out = self.run_cli("show", "--bank", bank, "--card", PAN)
            self.assertIn("AES-256-GCM", out)
            self.assertNotIn(PIN + '"', out)
            self.assertEqual(self.run_cli("unblock", "--bank", bank, "--card", PAN)[0], 0)
            code, out = self.run_cli("audit", "--bank", bank, "-n", "50")
            self.assertIn("face_mismatch", out)
            self.assertIn("card_unblocked", out)

    def test_errors(self):
        with tempfile.TemporaryDirectory() as d:
            code, out = self.run_cli("enroll", "--bank", d, "--card", "4111111111111112",
                                     "--pin", PIN, "--face", "x.bin")
            self.assertEqual(code, 2)
            self.assertIn("Luhn", out)
            (Path(d) / "a.bin").write_bytes(tpl.to_bytes(ALICE))
            code, out = self.run_cli("enroll", "--bank", d, "--card", PAN, "--pin", "1234",
                                     "--face", str(Path(d) / "a.bin"))
            self.assertEqual(code, 2)
            self.assertIn("too easy", out)
            code, out = self.run_cli("test-cards")
            self.assertIn("4111 **** **** 1111", out)


if __name__ == "__main__":
    unittest.main()
