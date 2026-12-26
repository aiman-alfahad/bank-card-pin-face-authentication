"""Face detection + encoding backends (same design as face-verification-biometric-template).

The matching, template and evaluation code only needs an object with two
methods, so the encoder is pluggable:

* ``locate(rgb) -> list[(top, right, bottom, left)]``
* ``encode(rgb, boxes) -> list[np.ndarray of shape (128,)]``
* ``face_landmarks(rgb, boxes) -> list[dict]`` (only for the live ATM camera: eyes -> blink)

:class:`DlibBackend` is the real one (the same ``face_recognition`` / dlib
ResNet model the original 2021 code used). It is imported lazily, so the rest of the
package, the CLI help and the unit tests work without dlib installed.
"""

from __future__ import annotations

from typing import List, Optional, Protocol, Sequence, Tuple

import numpy as np

Box = Tuple[int, int, int, int]  # (top, right, bottom, left), face_recognition order


class Backend(Protocol):
    name: str

    def locate(self, rgb: np.ndarray) -> List[Box]: ...

    def encode(self, rgb: np.ndarray, boxes: Sequence[Box]) -> List[np.ndarray]: ...


class BackendUnavailable(RuntimeError):
    pass


class DlibBackend:
    """dlib HOG (or CNN) face detector + dlib ResNet 128-d face descriptor.

    Parameters
    ----------
    detector: ``"hog"`` (default, CPU-friendly, what the original 2021 code used) or ``"cnn"``.
    upsample: how many times to upsample the image when looking for faces.
        1 is the library default; more finds smaller faces but is slower.
    jitters: re-sample the face this many times when encoding (1 = default).
    landmarks: ``"small"`` (5-point alignment, the face_recognition default and
        what the original 2021 code used) or ``"large"`` (68 points).
    """

    name = "dlib"

    def __init__(self, detector: str = "hog", upsample: int = 1, jitters: int = 1,
                 landmarks: str = "small"):
        try:
            import face_recognition  # noqa: F401
        except Exception as e:  # ImportError, or a missing model package
            raise BackendUnavailable(
                "the dlib backend needs the 'face_recognition' package "
                "(pip install -r requirements-dlib.txt)"
            ) from e
        import face_recognition

        self._fr = face_recognition
        self.detector = detector
        self.upsample = int(upsample)
        self.jitters = int(jitters)
        self.landmarks = landmarks

    def locate(self, rgb: np.ndarray) -> List[Box]:
        rgb = np.ascontiguousarray(rgb, dtype=np.uint8)
        return [tuple(int(x) for x in b) for b in
                self._fr.face_locations(rgb, number_of_times_to_upsample=self.upsample,
                                        model=self.detector)]

    def encode(self, rgb: np.ndarray, boxes: Sequence[Box]) -> List[np.ndarray]:
        if not boxes:
            return []
        # dlib needs a C-contiguous uint8 array. The 2021 code passed the view
        # frame[:, :, ::-1], which newer dlib versions reject with a TypeError.
        rgb = np.ascontiguousarray(rgb, dtype=np.uint8)
        return [np.asarray(e, dtype=np.float64) for e in
                self._fr.face_encodings(rgb, known_face_locations=list(boxes),
                                        num_jitters=self.jitters, model=self.landmarks)]


    def face_landmarks(self, rgb: np.ndarray, boxes: Sequence[Box]) -> List[dict]:
        """68-point landmarks per box (dict with "left_eye", "right_eye", ... point lists)."""
        if not boxes:
            return []
        rgb = np.ascontiguousarray(rgb, dtype=np.uint8)
        return self._fr.face_landmarks(rgb, face_locations=list(boxes), model="large")


def get_backend(name: str = "dlib", **kwargs) -> Backend:
    if name == "dlib":
        return DlibBackend(**kwargs)
    raise ValueError(f"unknown backend '{name}'")


def largest_box(boxes: Sequence[Box]) -> Optional[Box]:
    """The face with the largest area (the person closest to the camera)."""
    if not boxes:
        return None
    return max(boxes, key=lambda b: (b[2] - b[0]) * (b[1] - b[3]))
