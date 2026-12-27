"""Live face verification at the ATM: multi-frame decision + blink liveness.

At the ATM nobody uploads a photo or takes a snapshot. After a correct PIN the
camera opens and every video frame is analysed:

* the face **distance** to the decrypted template is computed on live frames and
  the decision is a **vote over a few consecutive frames** (2 of the last 3: one
  lucky frame is not enough, one bad frame does not deny the customer);
* every attempt is **time-boxed** (about 10 s) and always ends with a clear
  result: verified, not matching, no blink, or time is up;
* the customer must **blink**. The blink is found with the *eye aspect ratio*
  (EAR, Soukupova & Cech 2016) computed from the 6 landmarks of each eye in the
  68-point face model: the EAR drops when the eye closes and recovers when it
  opens again. A printed photo or a photo on a phone held up to the camera does
  not blink, so it is refused.

Honest limit: a blink challenge stops static photos and uploads, not a video
replay of the customer or a 3-D mask. Stronger presentation-attack detection is
the subject of https://github.com/aiman-alfahad/face-anti-spoofing.

The logic here is pure (no camera, no dlib) so it can be unit-tested; the same
rules are implemented in the browser demo (``docs/liveness.js``).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, Optional, Sequence, Tuple

import numpy as np

Point = Tuple[float, float]


def eye_aspect_ratio(eye: Sequence[Point]) -> float:
    """EAR of one eye given its 6 landmarks (p1..p6, 68-point model order).

    ``EAR = (|p2-p6| + |p3-p5|) / (2 |p1-p4|)``; about 0.25-0.35 for an open eye,
    close to 0 for a closed one.
    """
    p = np.asarray(eye, dtype=np.float64)
    if p.shape != (6, 2):
        raise ValueError("an eye needs 6 (x, y) landmarks")
    horiz = np.linalg.norm(p[0] - p[3])
    if horiz <= 1e-9:
        return 0.0
    return float((np.linalg.norm(p[1] - p[5]) + np.linalg.norm(p[2] - p[4])) / (2.0 * horiz))


def mean_ear(left_eye: Sequence[Point], right_eye: Sequence[Point]) -> float:
    return 0.5 * (eye_aspect_ratio(left_eye) + eye_aspect_ratio(right_eye))


class BlinkDetector:
    """Detects one blink: eyes open -> at least ONE low frame -> open again.

    "Low" is relative to the person's own open-eye EAR (median of recent open
    frames), so it works for different eye shapes and camera distances, and at
    low frame rates a single closed frame is enough. The eyes must reopen within
    ``max_closed_s`` seconds (longer means covered eyes, not a blink).
    """

    def __init__(self, dip_ratio: float = 0.78, reopen_ratio: float = 0.88,
                 abs_close: float = 0.16, min_open_frames: int = 2, max_closed_s: float = 2.5,
                 history: int = 12):
        self.dip_ratio = dip_ratio
        self.reopen_ratio = reopen_ratio
        self.abs_close = abs_close
        self.min_open_frames = min_open_frames
        self.max_closed_s = max_closed_s
        self._open: Deque[float] = deque(maxlen=history)
        self._closed_at: Optional[float] = None
        self._wait_open = False      # eyes stayed closed too long: wait until they open again
        self.blinks = 0
        self.phase = "open"          # "closed" while a dip is in progress

    @property
    def baseline(self) -> Optional[float]:
        if len(self._open) < self.min_open_frames:
            return None
        return float(np.median(self._open))

    def update(self, ear: Optional[float], t: float) -> bool:
        """Feed one frame's EAR (``None`` = no face). Returns True when a blink completes."""
        if ear is None:
            self._closed_at = None   # face lost: cancel a half blink
            self.phase = "open"
            return False
        base = self.baseline
        if self._wait_open:
            if base is not None and ear > base * self.reopen_ratio:
                self._wait_open = False
            return False
        if base is None:
            if ear > self.abs_close:
                self._open.append(ear)
            return False
        if self._closed_at is None:
            if ear < base * self.dip_ratio or ear < self.abs_close:
                self._closed_at = t
                self.phase = "closed"
            else:
                self._open.append(ear)
            return False
        if t - self._closed_at > self.max_closed_s:
            self._closed_at = None          # too long: not a blink (e.g. eyes covered)
            self._wait_open = True
            self.phase = "open"
            return False
        if ear > base * self.reopen_ratio:
            self._closed_at = None
            self.phase = "open"
            self.blinks += 1
            return True
        return False


class HoldEyesDetector(BlinkDetector):
    """Held challenge for slow computers (under ~3 analysed frames/s).

    A quick blink (~0.2 s) falls between two frames when the face model runs at
    0.3-2 frames/s, so the customer is asked to *close the eyes until the beep,
    then open them*. The closed state lasts long enough to be seen on at least one
    frame; then the eyes must be seen open again. A photo never closes its eyes.
    One open frame (from the match frames before the challenge) is enough as the
    baseline.
    """

    def __init__(self, dip_ratio: float = 0.75, reopen_ratio: float = 0.85, abs_close: float = 0.16,
                 min_open_frames: int = 1, max_closed_s: float = 60.0, history: int = 12):
        super().__init__(dip_ratio, reopen_ratio, abs_close, min_open_frames, max_closed_s, history)


def _iou(a, b) -> float:
    """Overlap of two boxes given as (top, right, bottom, left)."""
    if a is None or b is None:
        return 0.0
    t, r, btm, l = max(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3])
    inter = max(0, r - l) * max(0, btm - t)
    area = lambda x: max(0, x[1] - x[3]) * max(0, x[2] - x[0])
    u = area(a) + area(b) - inter
    return inter / u if u > 0 else 0.0


def options_for_fps(fps: float) -> dict:
    """Challenge and time box for a measured speed (analysed frames per second).

    The liveness step gets time for at least ~6 analysed frames (6 s minimum,
    20 s maximum) and the attempt for ~8 frames (10-25 s); below 3 frames/s the
    "hold" challenge (close the eyes until the beep, then open) replaces the blink.
    Same rule as ``optionsForFps`` in ``docs/liveness.js``.
    """
    f = fps if fps and fps > 0 else 1.0
    frame_s = 1.0 / f
    clamp = lambda x, a, b: max(a, min(b, x))
    blink_s = clamp(6 * frame_s, 6.0, 20.0)
    return {"mode": "hold" if f < 3 else "blink", "attempt_s": clamp(8 * frame_s, 10.0, 25.0),
            "blink_timeout_s": blink_s, "min_blink_s": min(blink_s, clamp(4 * frame_s, 3.0, 20.0)),
            "confirm_s": clamp(2.5 * frame_s, 2.0, 10.0)}


@dataclass
class LiveStatus:
    # "no_face" | "checking" | "blink" | "open_eyes" | "confirm" | "verified" | "mismatch" |
    # "no_blink" (LIVENESS failed: matched but no blink / eyes never closed) | "timeout"
    state: str
    label: str          # short text drawn above the face box
    distance: Optional[float] = None
    final: bool = False
    reason: str = ""
    step: str = ""      # text for the step indicator
    remaining: float = 0.0   # seconds left in this attempt

    @property
    def ok(self) -> bool:
        return self.state == "verified"


class LiveVerifier:
    """One live face attempt, time-boxed: vote over recent frames + blink challenge.

    Feed every video frame with :meth:`update`:

    * ``face`` - is a face in the frame;
    * ``distance`` - distance to the template if it was computed for this frame
      (``None`` when the descriptor was skipped);
    * ``ear`` - mean eye aspect ratio, if landmarks are available;
    * ``t`` - time in seconds.

    The attempt always ends, at the latest after ``attempt_s`` seconds (a little
    longer only if the face matched late, to leave ``min_blink_s`` for the blink):

    * ``verified`` - the vote says match **and** a blink was seen;
    * ``mismatch`` - the vote says another person;
    * ``no_blink`` - the face matched but did not blink within ``blink_timeout_s`` (a photo?);
    * ``timeout``  - no face, or no decision in time.
    """

    def __init__(self, tolerance: float, window: int = 3, need: int = 2,
                 attempt_s: float = 10.0, blink_timeout_s: float = 6.0, min_blink_s: float = 3.0,
                 blink: Optional[BlinkDetector] = None, mode: str = "blink", confirm: bool = True,
                 confirm_s: float = 2.0):
        if need > window:
            raise ValueError("need must be <= window")
        self.tolerance = float(tolerance)
        self.window, self.need = int(window), int(need)
        self.attempt_s, self.blink_timeout_s = float(attempt_s), float(blink_timeout_s)
        self.min_blink_s = float(min_blink_s)
        self.mode = "hold" if mode == "hold" else "blink"
        self.blink = blink or (HoldEyesDetector() if self.mode == "hold" else BlinkDetector())
        self.confirm = bool(confirm)   # after the liveness step: one more matching frame of the same face
        self.confirm_s = float(confirm_s)   # time allowed for that confirming frame
        self._live_at: Optional[float] = None
        self._d: Deque[float] = deque(maxlen=self.window)
        self._t0: Optional[float] = None
        self._match_since: Optional[float] = None
        self._box = None
        self.blinked = False
        self.last: Optional[LiveStatus] = None

    def _vote(self) -> Optional[bool]:
        if len(self._d) < self.window:
            return None
        hits = sum(1 for d in self._d if d <= self.tolerance)
        if hits >= self.need:
            return True
        if self.window - hits >= self.need:
            return False
        return None

    def want_descriptor(self) -> bool:
        """Does the next frame need the (expensive) face descriptor?

        Only until the match is decided, and once more after the liveness step to
        confirm it is still the same matching face; in between, landmarks suffice.
        """
        if self._match_since is None:
            return True
        return self.blinked and self.confirm

    def deadline(self) -> float:
        end = self._t0 + self.attempt_s
        if self._match_since is not None:
            end = min(self._match_since + self.blink_timeout_s,
                      max(end, self._match_since + self.min_blink_s))
        if self.blinked and self._live_at is not None:
            end = max(end, self._live_at + self.confirm_s)   # time for the confirming frame
        return end

    def median_distance(self) -> Optional[float]:
        return float(np.median(self._d)) if self._d else None

    def _reset(self, t: float) -> None:
        self._d.clear()
        self._match_since = None
        self.blinked = False
        self.blink.update(None, t)

    def update(self, face: bool, distance: Optional[float] = None, ear: Optional[float] = None,
               t: float = 0.0, box=None) -> LiveStatus:
        if self.last is not None and self.last.final:
            return self.last
        if self._t0 is None:
            self._t0 = t
        hold = self.mode == "hold"
        # the same face must stay in view: a jump to another place in the picture restarts the check
        if face and box is not None and self._box is not None and _iou(box, self._box) < 0.2:
            self._reset(t)
        self._box = (box if box is not None else self._box) if face else None
        tol = self.tolerance
        if not face:
            self._reset(t)
            st = LiveStatus("no_face", "Looking for your face", step="Step 1: looking for your face")
        elif self._match_since is not None and self.blinked and self.confirm and distance is not None:
            med2 = float(np.median(list(self._d) + [float(distance)]))
            if distance <= tol:
                st = LiveStatus("verified", f"VERIFIED \u2713 {med2:.2f}", med2, True, "", "Result")
            else:
                st = LiveStatus("mismatch", f"NOT MATCHING \u2717 {distance:.2f}", float(distance), True,
                                f"face mismatch after the liveness step: distance {distance:.3f} > {tol:.2f}", "Result")
        else:
            if self.blink.update(ear, t) and self._match_since is not None:
                self.blinked = True
                self._live_at = t
            if distance is not None and self._match_since is None:
                self._d.append(float(distance))
            vote = True if self._match_since is not None else self._vote()
            med = self.median_distance()
            m = "" if med is None else f" {med:.2f}"
            if vote is False:
                st = LiveStatus("mismatch", f"NOT MATCHING \u2717{m}", med, True,
                                f"face mismatch: distance {med:.3f} > {tol:.2f}", "Result")
            elif vote is True:
                if self._match_since is None:
                    self._match_since = t
                if self.blinked and not self.confirm:
                    st = LiveStatus("verified", f"VERIFIED \u2713{m}", med, True, "", "Result")
                elif self.blinked:
                    st = LiveStatus("confirm", "Live \u2713 confirming\u2026", med, step="Step 3: confirming it is still you")
                elif hold and self.blink.phase == "closed":
                    st = LiveStatus("open_eyes", "Eyes closed \u2713 now OPEN", med, step="Step 2: now open your eyes")
                elif hold:
                    st = LiveStatus("blink", f"Matched{m}: close your eyes", med,
                                    step="Step 2: close your eyes until the beep, then open them")
                else:
                    st = LiveStatus("blink", f"Matched{m}: now blink", med,
                                    step="Step 2: face matched, now blink")
            else:
                st = LiveStatus("checking", f"Checking\u2026{m}", med, step="Step 1: checking your face")
        if not st.final and t >= self.deadline():
            if st.state in ("blink", "open_eyes", "confirm"):
                d = "-" if st.distance is None else f"{st.distance:.3f}"
                how = "the eyes were not seen closed and open again" if hold else "no blink was seen"
                st = LiveStatus("no_blink", "LIVENESS FAILED: " + ("eyes not closed" if hold else "no blink"), st.distance, True,
                                f"liveness failed: the face matched (distance {d}) but {how} (a photo?)", "Result")
            else:
                st = LiveStatus("timeout", "Time is up", st.distance, True,
                                "no face found" if st.state == "no_face" else "could not verify in time", "Result")
        st.remaining = max(0.0, self.deadline() - t)
        self.last = st
        return st


@dataclass
class FaceObservation:
    """What the camera loop saw in one frame (``None`` is used for "no face")."""

    t: float
    encoding: Optional[np.ndarray] = None     # 128-d, or None if skipped this frame
    left_eye: Optional[Sequence[Point]] = None
    right_eye: Optional[Sequence[Point]] = None
    box: Optional[Tuple[int, int, int, int]] = None   # (top, right, bottom, left)

    @property
    def has_face(self) -> bool:
        return self.box is not None or self.encoding is not None or self.left_eye is not None

    @property
    def ear(self) -> Optional[float]:
        if self.left_eye is None or self.right_eye is None:
            return None
        return mean_ear(self.left_eye, self.right_eye)
