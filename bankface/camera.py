"""Live webcam loop for the ATM (OpenCV + dlib): box on the face, status above it.

    cam = LiveCamera(backend, index=0)
    step = atm.verify_live(cam.observations(), on_frame=cam.show)
    cam.close()

Every frame: detect the largest face (on a half-size copy, so it stays fast),
get its 68 landmarks (eyes -> blink), and every ``encode_every``-th frame its
128-d descriptor. Nothing is saved to disk.
"""

from __future__ import annotations

import time
from typing import Iterator, Optional

import numpy as np

from .backends import largest_box
from .liveness import FaceObservation, LiveStatus

GREEN, RED, AMBER, WHITE = (55, 160, 46), (46, 34, 207), (0, 170, 230), (255, 255, 255)


class LiveCamera:
    def __init__(self, backend, index: int = 0, scale: float = 0.5, encode_every: int = 2,
                 window: Optional[str] = "ATM camera (q = cancel)", max_seconds: float = 120.0):
        import cv2  # optional dependency (opencv-python)

        self.cv2 = cv2
        self.backend = backend
        self.scale = float(scale)
        self.encode_every = max(1, int(encode_every))
        self.window = window
        self.max_seconds = max_seconds
        self.cap = cv2.VideoCapture(index)
        if not self.cap.isOpened():
            raise RuntimeError(f"cannot open camera {index}")
        self.frame = None
        self.cancelled = False

    def observations(self) -> Iterator[FaceObservation]:
        cv2, be = self.cv2, self.backend
        t0, n = time.monotonic(), 0
        while not self.cancelled and time.monotonic() - t0 < self.max_seconds:
            ok, frame = self.cap.read()
            if not ok:
                break
            self.frame = frame
            t = time.monotonic() - t0
            rgb = np.ascontiguousarray(frame[:, :, ::-1])
            small = cv2.resize(rgb, (0, 0), fx=self.scale, fy=self.scale) if self.scale != 1 else rgb
            box = largest_box(be.locate(small))
            if box is None:
                yield FaceObservation(t)
                continue
            box = tuple(int(round(v / self.scale)) for v in box)
            lm = be.face_landmarks(rgb, [box])
            lm = lm[0] if lm else {}
            enc = be.encode(rgb, [box])[0] if n % self.encode_every == 0 else None
            n += 1
            yield FaceObservation(t, enc, lm.get("left_eye"), lm.get("right_eye"), box)

    def show(self, obs: Optional[FaceObservation], status: LiveStatus) -> None:
        """Draw the face box and the live status label above it, then show the frame."""
        cv2, f = self.cv2, self.frame
        if f is None:
            return
        color = GREEN if status.state == "verified" else RED if status.state in ("mismatch", "no_blink", "timeout") \
            else AMBER if status.state == "blink" else WHITE
        if obs is not None and obs.box is not None:
            top, right, bottom, left = obs.box
            cv2.rectangle(f, (left, top), (right, bottom), color, 3)
            (tw, th), _ = cv2.getTextSize(_ascii(status.label), cv2.FONT_HERSHEY_DUPLEX, 0.7, 1)
            y = max(th + 10, top)
            cv2.rectangle(f, (left, y - th - 12), (left + tw + 12, y), color, cv2.FILLED)
            cv2.putText(f, _ascii(status.label), (left + 6, y - 6), cv2.FONT_HERSHEY_DUPLEX, 0.7,
                        (20, 20, 20), 1)
        else:
            cv2.putText(f, _ascii(status.label), (12, 64), cv2.FONT_HERSHEY_DUPLEX, 0.8, color, 2)
        # step indicator + countdown at the top of the frame
        top_text = status.step if status.final else f"{status.step}  ({status.remaining:.0f} s)"
        cv2.rectangle(f, (0, 0), (f.shape[1], 30), (20, 20, 20), cv2.FILLED)
        cv2.putText(f, _ascii(top_text), (10, 21), cv2.FONT_HERSHEY_DUPLEX, 0.6, (240, 240, 240), 1)
        if self.window:
            cv2.imshow(self.window, f)
            # keep the decided frame on screen for a moment, then the caller closes the camera
            if cv2.waitKey(1200 if status.final else 1) & 0xFF == ord("q"):
                self.cancelled = True

    def close(self) -> None:
        """Release the webcam right away (called as soon as the ATM has decided)."""
        self.cap.release()
        if self.window:
            try:
                self.cv2.destroyWindow(self.window)
            except Exception:
                pass


def _ascii(s: str) -> str:
    """OpenCV's Hershey fonts have no check/cross marks."""
    return s.replace("\u2713", "OK").replace("\u2717", "X").replace("\u2026", "...")
