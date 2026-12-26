"""Live face verification at the ATM: multi-frame decision + blink liveness.

At the ATM nobody uploads a photo or takes a snapshot. After a correct PIN the
camera opens and every video frame is analysed:

* the face **distance** to the decrypted template is computed on live frames and
  the decision is a **vote over several consecutive frames** (one lucky frame is
  not enough, one bad frame does not deny the customer);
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
    """Detects one blink: eyes open -> closed -> open again.

    The thresholds are relative to the person's own open-eye EAR (a running
    median), so they work for different eye shapes and camera distances.
    A blink must close and reopen within ``max_closed_s`` seconds.
    """

    def __init__(self, close_ratio: float = 0.72, open_ratio: float = 0.88,
                 abs_close: float = 0.20, min_open_frames: int = 3, max_closed_s: float = 1.5):
        self.close_ratio = close_ratio
        self.open_ratio = open_ratio
        self.abs_close = abs_close
        self.min_open_frames = min_open_frames
        self.max_closed_s = max_closed_s
        self._open: Deque[float] = deque(maxlen=15)
        self._closed_at: Optional[float] = None
        self._wait_open = False      # eyes stayed closed too long: wait until they open again
        self.blinks = 0

    @property
    def baseline(self) -> Optional[float]:
        if len(self._open) < self.min_open_frames:
            return None
        return float(np.median(self._open))

    def update(self, ear: Optional[float], t: float) -> bool:
        """Feed one frame's EAR (``None`` = no face). Returns True when a blink completes."""
        if ear is None:
            self._closed_at = None
            return False
        base = self.baseline
        if self._wait_open:
            if base is not None and ear > base * self.open_ratio:
                self._wait_open = False
            return False
        if base is None:
            if ear > self.abs_close:
                self._open.append(ear)
            return False
        if self._closed_at is None:
            if ear < base * self.close_ratio:
                self._closed_at = t
            else:
                self._open.append(ear)
            return False
        # eyes were closed
        if t - self._closed_at > self.max_closed_s:
            self._closed_at = None          # too long: not a blink (e.g. eyes covered)
            self._wait_open = True
            return False
        if ear > base * self.open_ratio:
            self._closed_at = None
            self.blinks += 1
            return True
        return False


@dataclass
class LiveStatus:
    state: str          # "no_face" | "checking" | "blink" | "verified" | "mismatch" | "timeout"
    label: str          # short text drawn above the face box
    distance: Optional[float] = None
    final: bool = False
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.state == "verified"


class LiveVerifier:
    """One live face attempt: vote over recent frames + blink challenge.

    Feed every video frame with :meth:`update`:

    * ``face`` - is a face in the frame;
    * ``distance`` - distance to the template if it was computed for this frame
      (``None`` when the descriptor was skipped to keep the video smooth);
    * ``ear`` - mean eye aspect ratio, if landmarks are available;
    * ``t`` - time in seconds.

    The attempt ends with ``verified`` (vote says match **and** a blink was seen),
    ``mismatch`` (vote says another person) or ``timeout`` (no face, or a
    matching face that never blinked: a photo).
    """

    def __init__(self, tolerance: float, window: int = 5, need: int = 4,
                 timeout_s: float = 15.0, blink_timeout_s: float = 8.0,
                 blink: Optional[BlinkDetector] = None):
        if need > window:
            raise ValueError("need must be <= window")
        self.tolerance = float(tolerance)
        self.window, self.need = int(window), int(need)
        self.timeout_s, self.blink_timeout_s = float(timeout_s), float(blink_timeout_s)
        self.blink = blink or BlinkDetector()
        self._d: Deque[float] = deque(maxlen=self.window)
        self._t0: Optional[float] = None
        self._match_since: Optional[float] = None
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

    def median_distance(self) -> Optional[float]:
        return float(np.median(self._d)) if self._d else None

    def update(self, face: bool, distance: Optional[float] = None, ear: Optional[float] = None,
               t: float = 0.0) -> LiveStatus:
        if self.last is not None and self.last.final:
            return self.last
        if self._t0 is None:
            self._t0 = t
        if not face:
            self._d.clear()
            self._match_since = None
            self.blink.update(None, t)
            st = LiveStatus("no_face", "Look at the camera")
        else:
            if self.blink.update(ear, t):
                self.blinked = True
            if distance is not None:
                self._d.append(float(distance))
            vote, med = self._vote(), self.median_distance()
            if vote is False:
                st = LiveStatus("mismatch", f"Not matching \u2717 {med:.2f}", med, True,
                                "face does not match")
            elif vote is True:
                if self._match_since is None:
                    self._match_since = t
                if self.blinked:
                    st = LiveStatus("verified", f"Verified \u2713 {med:.2f}", med, True)
                elif t - self._match_since > self.blink_timeout_s:
                    st = LiveStatus("timeout", "No blink: photo?", med, True,
                                    "matching face but no blink (static photo?)")
                else:
                    st = LiveStatus("blink", f"Blink to confirm ({med:.2f})", med)
            else:
                st = LiveStatus("checking", "Checking\u2026", med)
        if not st.final and t - self._t0 > self.timeout_s:
            st = LiveStatus("timeout", "Time is up", st.distance, True,
                            "no face found" if st.state == "no_face" else "could not verify in time")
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
