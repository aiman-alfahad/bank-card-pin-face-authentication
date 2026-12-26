"""End-to-end with the real dlib face model and the public portraits in examples/images.

Skipped when face_recognition / dlib is not installed.
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

IMG = Path(__file__).resolve().parents[1] / "examples" / "images"

try:
    import face_recognition  # noqa: F401
    HAVE_DLIB = True
except Exception:  # pragma: no cover
    HAVE_DLIB = False


@unittest.skipUnless(HAVE_DLIB, "dlib / face_recognition not installed")
class TestRealFaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from bankface.backends import DlibBackend
        from bankface.face import encode_face, load_rgb

        be = DlibBackend()
        cls.enc = {n: encode_face(be, load_rgb(IMG / f"{n}.jpg"))
                   for n in ("obama_2012", "obama_2009", "biden_2021")}

    def test_atm_with_real_faces(self):
        from bankface import ATM, Bank

        bank = Bank(iterations=1000)
        bank.enrol("4111111111111111", "5821", self.enc["obama_2012"], "Customer A")
        atm = ATM(bank, tolerance=0.5)
        s = atm.authenticate("4111111111111111", "5821", [self.enc["obama_2009"]])
        self.assertTrue(s.ok, s.message)
        self.assertAlmostEqual(s.details["distance"], 0.315, delta=0.02)
        atm.eject()
        s = atm.authenticate("4111111111111111", "5821", [self.enc["biden_2021"]] * 3)
        self.assertEqual(s.code, "card_blocked")

    def test_cli_with_photos(self):
        from bankface.cli import main

        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["enroll", "--bank", d, "--card", "4012888888881881",
                                       "--pin", "7395", "--face", str(IMG / "obama_2012.jpg")]), 0)
                self.assertEqual(main(["atm", "--bank", d, "--card", "4012888888881881",
                                       "--pin", "7395", "--face", str(IMG / "obama_2009.jpg")]), 0)
            self.assertIn("approved", out.getvalue())


if __name__ == "__main__":
    unittest.main()
