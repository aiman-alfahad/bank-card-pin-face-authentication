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
        # 3 s with closed eyes (> max_closed_s = 2.5 s): covered eyes, not a blink
        self.assertEqual(sum(self.feed([OPEN] * 5 + [CLOSED] * 30 + [OPEN] * 5)[1]), 0)

    def test_losing_the_face_cancels_a_half_blink(self):
        self.assertEqual(sum(self.feed([OPEN] * 5 + [CLOSED] + [None] + [OPEN] * 5)[1]), 0)

    def test_single_low_frame_at_low_frame_rate(self):
        # 2 frames per second (slow computer): one closed frame between open ones is a blink
        det = BlinkDetector()
        hits = [det.update(2 * h / 3, i * 0.5) for i, h in enumerate([OPEN, OPEN, OPEN, CLOSED, OPEN, OPEN])]
        self.assertEqual(sum(hits), 1)

    def test_partial_blink_relative_to_baseline(self):
        # a webcam rarely sees fully closed eyes: a 30 % dip below the person's own open level counts
        det = BlinkDetector()
        hits = [det.update(e, i / FPS) for i, e in enumerate([0.30, 0.31, 0.29, 0.30, 0.21, 0.30, 0.30])]
        self.assertEqual(sum(hits), 1)

    def test_landmark_noise_is_not_a_blink(self):
        r = np.random.default_rng(0)
        det = BlinkDetector()
        hits = [det.update(0.30 + r.uniform(-0.02, 0.02), i / FPS) for i in range(200)]
        self.assertEqual(sum(hits), 0)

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
        self.assertIn("VERIFIED", sts[-1].label)
        self.assertEqual(sts[-1].step, "Result")
        self.assertIn("blink", [s.state for s in sts])          # it asked for the blink first
        self.assertLess(sts[-1].distance, 0.5)

    def test_photo_without_blink_is_refused(self):
        _, sts = self.run_frames(frames(ALICE, STATIC))
        self.assertEqual(sts[-1].state, "no_blink")
        self.assertFalse(sts[-1].ok)
        self.assertIn("blink", sts[-1].reason)
        self.assertEqual(sts[-1].label, "LIVENESS FAILED: no blink")
        self.assertLessEqual(sts[-1].distance, 0.5)            # the face matched: only liveness failed

    def test_impostor_is_denied_quickly(self):
        _, sts = self.run_frames(frames(BOB, BLINK))
        self.assertEqual(sts[-1].state, "mismatch")
        self.assertEqual(len(sts), 3)                           # decided after the 3-frame window
        self.assertIn("NOT MATCHING", sts[-1].label)

    def test_impostor_who_blinks_is_still_denied(self):
        _, sts = self.run_frames(frames(BOB, [CLOSED, OPEN] * 10))
        self.assertEqual(sts[-1].state, "mismatch")

    def test_one_bad_frame_does_not_deny(self):
        obs = frames(ALICE, BLINK)
        obs[3].encoding = BOB.copy()                            # 2 of the last 3 still match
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

    def test_every_attempt_ends_in_time(self):
        # whatever happens, the attempt is decided within attempt_s (+ min_blink_s if the face matched late)
        for eyes, person in [([None] * 300, ALICE), (STATIC * 3, ALICE), ([OPEN] * 300, ALICE)]:
            v, sts = self.run_frames(frames(person, eyes), attempt_s=8)
            self.assertTrue(sts[-1].final)
            self.assertLessEqual(len(sts) / FPS, 8 + 3 + 0.2)

    def test_countdown(self):
        _, sts = self.run_frames(frames(ALICE, [None] * 50 + STATIC))
        rem = [s.remaining for s in sts]
        self.assertAlmostEqual(rem[0], 10.0, places=6)
        self.assertTrue(all(a >= b for a, b in zip(rem, rem[1:])))
        self.assertEqual(rem[-1], 0.0)
        self.assertIn("Step 1", sts[0].step)
        self.assertIn("Step 2", [s.step for s in sts if s.state == "blink"][0])

    def test_late_match_still_gets_time_to_blink(self):
        # face appears after 9 s of a 10 s attempt: it still gets min_blink_s = 3 s for the blink
        obs = frames(ALICE, [None] * 90 + [OPEN] * 20 + [CLOSED] + [OPEN] * 3)
        _, sts = self.run_frames(obs)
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
        self.assertTrue(any("now blink" in l for l in seen))
        self.assertEqual(s.details["liveness"], "blink OK")
        self.assertEqual(s.details["attempt"], 1)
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
        obs = frames(BOB, [OPEN] * 3) + frames(ALICE, BLINK, t0=0.3)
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
                self.assertIn("now blink", out)
                self.assertIn("Face verified live", out)
                self.assertIn("VERIFIED - access granted", out)
                self.assertIn("liveness   blink OK", out)
                self.assertIn("Camera off.", out)
                self.assertLess(out.index("Camera off."), out.index("VERIFIED - access granted"))
                self.assertNotIn("offline test mode", out)
                FakeCamera.script = frames(ALICE, STATIC * 3)       # a photo held up to the camera
                code, out = self.run_cli("atm", "--bank", bank, "--card", PAN, "--pin", PIN, "--headless")
                self.assertEqual(code, 1, out)
                self.assertIn("no blink", out)
                self.assertIn("blocked", out)
                self.assertIn("REJECTED - card blocked", out)
                self.assertIn("attempt 3 of 3", out)


if __name__ == "__main__":
    unittest.main()


class TestSlowComputerLiveness(unittest.TestCase):
    """v1.3.0: 0.3 analysed frames/s (CPU engine): held close-eyes challenge, longer time box,
    confirming frame, distinct liveness vs mismatch results."""

    def drive(self, dists, eyes, fps, tol=0.5, boxes=None, **kw):
        from bankface.liveness import options_for_fps
        opts = options_for_fps(fps)
        opts.update(kw)
        v = LiveVerifier(tol, **opts)
        sts = []
        for i, (d, h) in enumerate(zip(dists, eyes)):
            box = boxes[i] if boxes else None
            ear = None if h is None else 2 * h / 3
            sts.append(v.update(h is not None, d, ear, i / fps, box))
            if sts[-1].final:
                break
        return v, sts

    def test_options_for_fps(self):
        from bankface.liveness import options_for_fps
        slow, fast = options_for_fps(0.3), options_for_fps(10)
        self.assertEqual(slow["mode"], "hold")
        self.assertEqual(slow["attempt_s"], 25.0)
        self.assertEqual(slow["blink_timeout_s"], 20.0)
        self.assertEqual(fast["mode"], "blink")
        self.assertEqual(fast["attempt_s"], 10.0)

    def test_genuine_at_03_fps_is_verified_with_hold_challenge(self):
        _, sts = self.drive([0.41] * 6, [OPEN, OPEN, OPEN, CLOSED, OPEN, OPEN], 0.3)
        states = [s.state for s in sts]
        self.assertEqual(states[-1], "verified", states)
        self.assertIn("open_eyes", states)
        self.assertIn("confirm", states)

    def test_static_photo_at_03_fps_fails_liveness(self):
        _, sts = self.drive([0.41] * 30, [OPEN] * 30, 0.3)
        self.assertEqual(sts[-1].state, "no_blink")
        self.assertTrue(sts[-1].label.startswith("LIVENESS FAILED"))
        self.assertIn("liveness failed", sts[-1].reason)
        self.assertLessEqual(len(sts), 12)

    def test_mismatch_is_distinct_and_gives_distance(self):
        _, sts = self.drive([0.57] * 6, [OPEN] * 6, 10)
        self.assertEqual(sts[-1].state, "mismatch")
        self.assertIn("distance 0.570 > 0.50", sts[-1].reason)
        self.assertNotIn("liveness", sts[-1].reason)

    def test_descriptor_only_until_match_then_once_to_confirm(self):
        v = LiveVerifier(0.5)
        for i in range(3):
            v.update(True, 0.39, 0.30, i * 0.1)
        self.assertFalse(v.want_descriptor())
        for i, h in enumerate([OPEN, CLOSED, OPEN]):
            v.update(True, None, 2 * h / 3, 0.3 + i * 0.1)
        self.assertTrue(v.want_descriptor())
        self.assertEqual(v.update(True, 0.83, 0.30, 0.7).state, "mismatch")   # another face at confirmation

    def test_face_jump_resets_match(self):
        a, b = (100, 250, 250, 100), (100, 550, 250, 400)
        v = LiveVerifier(0.5)
        for i in range(3):
            v.update(True, 0.39, 0.30, i * 0.1, a)
        self.assertFalse(v.want_descriptor())
        v.update(True, None, 0.30, 0.3, b)
        self.assertTrue(v.want_descriptor())
