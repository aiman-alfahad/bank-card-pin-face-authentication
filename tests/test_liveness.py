"""Live ATM verification: blink liveness (EAR), multi-frame vote, ATM.verify_live, live CLI path.

No camera and no face model: eyes are synthetic landmarks, faces synthetic 128-d vectors.
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from bankface import template as tpl
from bankface.atm import ATM, SessionError
from bankface.bank import Bank
from bankface.cli import main as cli
from bankface.liveness import BlinkDetector, FaceObservation, LiveVerifier, eye_aspect_ratio, mean_ear

PAN, PIN, FAST = "4111111111111111", "5821", 1000
FPS = 10.0


def face(seed, base=None, noise=0.0):
    r = np.random.default_rng(seed)
    return r.normal(0, 0.09, 128) if base is None else base + r.normal(0, noise, 128)


ALICE = face(1)
BOB = face(3)


def eye(h, x0=0.0):
    """6 landmarks of an eye of half-height h: EAR = 2h/3."""
    return [(x0, 0), (x0 + 1, -h), (x0 + 2, -h), (x0 + 3, 0), (x0 + 2, h), (x0 + 1, h)]


OPEN, CLOSED = 0.45, 0.05          # EAR 0.30 and 0.033


def frames(person, eyes, seed=10, noise=0.02, encode_every=1, t0=0.0):
    """Live observations: ``eyes`` is a list of eye heights (None = no face in the frame)."""
    out = []
    for i, h in enumerate(eyes):
        t = t0 + i / FPS
        if h is None:
            out.append(FaceObservation(t))
            continue
        enc = face(seed + i, person, noise) if i % encode_every == 0 else None
        out.append(FaceObservation(t, enc, eye(h), eye(h, 5), (10, 110, 110, 10)))
    return out


BLINK = [OPEN] * 8 + [CLOSED] * 2 + [OPEN] * 4          # open, a blink, open again
STATIC = [OPEN] * 120                                    # a photo: never blinks (12 s)


class TestEAR(unittest.TestCase):
    def test_values(self):
        self.assertAlmostEqual(eye_aspect_ratio(eye(OPEN)), 0.30, places=6)
        self.assertAlmostEqual(eye_aspect_ratio(eye(CLOSED)), 2 * CLOSED / 3, places=6)
        self.assertAlmostEqual(mean_ear(eye(OPEN), eye(CLOSED, 5)), (0.30 + 2 * CLOSED / 3) / 2, places=6)
        with self.assertRaises(ValueError):
            eye_aspect_ratio([(0, 0), (1, 1)])


class TestBlink(unittest.TestCase):
    def feed(self, heights, det=None):
        det = det or BlinkDetector()
        hits = [det.update(None if h is None else 2 * h / 3, i / FPS) for i, h in enumerate(heights)]
        return det, hits

    def test_one_blink(self):
        det, hits = self.feed(BLINK)
        self.assertEqual(sum(hits), 1)
        self.assertEqual(det.blinks, 1)
        self.assertAlmostEqual(det.baseline, 0.30, places=6)

    def test_static_eyes_never_blink(self):
        self.assertEqual(sum(self.feed(STATIC)[1]), 0)

    def test_eyes_closed_too_long_is_not_a_blink(self):
        self.assertEqual(sum(self.feed([OPEN] * 5 + [CLOSED] * 20 + [OPEN] * 5)[1]), 0)

    def test_losing_the_face_cancels_a_half_blink(self):
        self.assertEqual(sum(self.feed([OPEN] * 5 + [CLOSED] + [None] + [OPEN] * 5)[1]), 0)

    def test_needs_open_eyes_first(self):
        # closed eyes from the start give no baseline, so no blink can be counted
        self.assertEqual(sum(self.feed([CLOSED] * 10 + [OPEN] * 3)[1]), 0)


class TestLiveVerifier(unittest.TestCase):
    def run_frames(self, obs, template=ALICE, tol=0.5, **kw):
        v = LiveVerifier(tol, **kw)
        sts = []
        for o in obs:
            d = None if o.encoding is None else float(np.linalg.norm(template - o.encoding))
            sts.append(v.update(o.has_face, d, o.ear, o.t))
            if sts[-1].final:
                break
        return v, sts

    def test_genuine_with_blink_is_verified(self):
        _, sts = self.run_frames(frames(ALICE, BLINK))
        self.assertEqual(sts[-1].state, "verified")
        self.assertTrue(sts[-1].ok)
        self.assertIn("Verified", sts[-1].label)
        self.assertIn("blink", [s.state for s in sts])          # it asked for the blink first
        self.assertLess(sts[-1].distance, 0.5)

    def test_photo_without_blink_is_refused(self):
        _, sts = self.run_frames(frames(ALICE, STATIC))
        self.assertEqual(sts[-1].state, "timeout")
        self.assertFalse(sts[-1].ok)
        self.assertIn("blink", sts[-1].reason)
        self.assertLessEqual(sts[-1].distance, 0.5)            # the face matched: only liveness failed

    def test_impostor_is_denied_quickly(self):
        _, sts = self.run_frames(frames(BOB, BLINK))
        self.assertEqual(sts[-1].state, "mismatch")
        self.assertEqual(len(sts), 5)                           # decided after the 5-frame window
        self.assertIn("Not matching", sts[-1].label)

    def test_impostor_who_blinks_is_still_denied(self):
        _, sts = self.run_frames(frames(BOB, [CLOSED, OPEN] * 10))
        self.assertEqual(sts[-1].state, "mismatch")

    def test_one_bad_frame_does_not_deny(self):
        obs = frames(ALICE, BLINK)
        obs[3].encoding = BOB.copy()                            # 4 of 5 still match
        _, sts = self.run_frames(obs)
        self.assertEqual(sts[-1].state, "verified")

    def test_no_face_times_out(self):
        _, sts = self.run_frames(frames(ALICE, [None] * 200))
        self.assertEqual(sts[-1].state, "timeout")
        self.assertEqual(sts[-1].reason, "no face found")
        self.assertAlmostEqual(sts[-1].label, "Time is up")

    def test_skipped_descriptors(self):
        # descriptor only every 3rd frame (to keep the video smooth): still verified
        _, sts = self.run_frames(frames(ALICE, [OPEN] * 16 + [CLOSED] * 2 + [OPEN] * 10, encode_every=3))
        self.assertEqual(sts[-1].state, "verified")

    def test_parameters(self):
        with self.assertRaises(ValueError):
            LiveVerifier(0.5, window=3, need=4)


class TestATMLive(unittest.TestCase):
    def setUp(self):
        self.bank = Bank(iterations=FAST)
        self.bank.enrol(PAN, PIN, ALICE, "Alice")
        self.atm = ATM(self.bank, tolerance=0.5)

    def to_face_step(self):
        self.assertTrue(self.atm.insert_card(PAN).ok)
        self.assertTrue(self.atm.enter_pin(PIN).ok)

    def test_genuine_live(self):
        self.to_face_step()
        seen = []
        s = self.atm.verify_live(iter(frames(ALICE, BLINK)), on_frame=lambda o, st: seen.append(st.label))
        self.assertTrue(s.ok, s.message)
        self.assertIn("live", s.message)
        self.assertTrue(any(l.startswith("Blink") for l in seen))
        self.assertEqual(self.atm.withdraw(100).code, "approved")
        self.assertIsNone(self.atm._template)

    def test_photo_held_up_three_times_blocks_card(self):
        self.to_face_step()
        obs = frames(ALICE, STATIC * 3)
        s = self.atm.verify_live(iter(obs))
        self.assertEqual(s.code, "card_blocked")
        self.assertEqual(self.bank.get(PAN).status, "blocked")
        events = [e["event"] for e in self.bank.audit.events]
        self.assertEqual(events.count("liveness_failed"), 3)

    def test_thief_live_three_attempts_blocks_card(self):
        self.to_face_step()
        s = self.atm.verify_live(iter(frames(BOB, BLINK * 3)))
        self.assertEqual(s.code, "card_blocked")
        self.assertEqual(self.atm.face_attempts, 3)

    def test_failed_attempt_then_success(self):
        self.to_face_step()
        obs = frames(BOB, [OPEN] * 5) + frames(ALICE, BLINK, t0=0.5)
        s = self.atm.verify_live(iter(obs))
        self.assertTrue(s.ok)
        self.assertEqual(self.atm.face_attempts, 2)

    def test_camera_closed(self):
        self.to_face_step()
        s = self.atm.verify_live(iter(frames(ALICE, [OPEN] * 3)))
        self.assertEqual(s.code, "camera_closed")
        self.assertEqual(self.atm.state, "face")

    def test_no_live_check_before_pin(self):
        self.atm.insert_card(PAN)
        with self.assertRaises(SessionError):
            self.atm.verify_live(iter(frames(ALICE, BLINK)))


class FakeCamera:
    """Stands in for bankface.camera.LiveCamera (no OpenCV, no webcam)."""

    script = []

    def __init__(self, backend, index=0, window=None, **kw):
        self.shown = []

    def observations(self):
        return iter(self.script)

    def show(self, obs, status):
        self.shown.append(status.label)

    def close(self):
        pass


class TestLiveCLI(unittest.TestCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli(list(args))
        return code, out.getvalue()

    def test_atm_uses_the_live_camera_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "alice.bin").write_bytes(tpl.to_bytes(ALICE))
            bank = str(Path(d) / "bank")
            self.assertEqual(self.run_cli("enroll", "--bank", bank, "--card", PAN, "--pin", PIN,
                                          "--face", str(Path(d) / "alice.bin"))[0], 0)
            with mock.patch("bankface.camera.LiveCamera", FakeCamera), \
                    mock.patch("bankface.cli._encoder", lambda: None):
                FakeCamera.script = frames(ALICE, BLINK)
                code, out = self.run_cli("atm", "--bank", bank, "--card", PAN, "--pin", PIN, "--headless")
                self.assertEqual(code, 0, out)
                self.assertIn("Blink to confirm", out)
                self.assertIn("Face verified live", out)
                self.assertNotIn("offline test mode", out)
                FakeCamera.script = frames(ALICE, STATIC * 3)       # a photo held up to the camera
                code, out = self.run_cli("atm", "--bank", bank, "--card", PAN, "--pin", PIN, "--headless")
                self.assertEqual(code, 1, out)
                self.assertIn("no blink", out)
                self.assertIn("blocked", out)


if __name__ == "__main__":
    unittest.main()
