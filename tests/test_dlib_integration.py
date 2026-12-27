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
                                       "--pin", "7395", "--image", str(IMG / "obama_2009.jpg")]), 0)
            self.assertIn("approved", out.getvalue())

    def test_photo_held_up_to_the_live_camera_is_refused(self):
        """A real portrait shown to the camera, frame after frame: the face matches,
        the box and the label are drawn, but it never blinks, so the ATM refuses it."""
        try:
            import cv2
        except Exception:
            self.skipTest("OpenCV not installed")
        from unittest import mock

        import numpy as np

        from bankface import ATM, Bank
        from bankface.backends import DlibBackend
        from bankface.camera import LiveCamera
        from bankface.liveness import LiveVerifier

        bgr = cv2.imread(str(IMG / "obama_2009.jpg"))

        class PhotoCapture:            # a "camera" that always sees the same photo
            def __init__(self, *a):
                self.n = 0

            def isOpened(self):
                return True

            def read(self):
                self.n += 1
                return self.n <= 60, bgr.copy()

            def release(self):
                pass

        bank = Bank(iterations=1000)
        bank.enrol("4111111111111111", "5821", self.enc["obama_2012"], "Customer A")
        atm = ATM(bank, tolerance=0.5)
        atm.insert_card("4111111111111111")
        self.assertTrue(atm.enter_pin("5821").ok)
        with mock.patch.object(cv2, "VideoCapture", PhotoCapture):
            cam = LiveCamera(DlibBackend(), window=None)
        labels, ears = [], []

        def on_frame(obs, st):
            cam.show(obs, st)
            labels.append(st.label)
            if obs is not None and obs.ear is not None:
                ears.append(obs.ear)

        # 1.5 s blink window on a fake clock of 10 frames/s so the test stays short
        clock = iter(np.arange(0, 100, 0.1))
        with mock.patch("bankface.camera.time.monotonic", lambda: next(clock)):
            s = atm.verify_live(cam.observations(), on_frame=on_frame,
                                verifier_factory=lambda: LiveVerifier(0.5, blink_timeout_s=1.5))
        self.assertTrue(any(l.startswith("Matched") and l.endswith("now blink") for l in labels), labels[:12])
        self.assertTrue(0.15 < float(np.median(ears)) < 0.45, ears[:5])   # real open-eye EAR
        self.assertEqual(s.code, "card_blocked", s.message)
        self.assertEqual([e["event"] for e in bank.audit.events].count("liveness_failed"), 3)


if __name__ == "__main__":
    unittest.main()
