"""Image loading and single-face encoding (largest face wins)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .backends import Backend, largest_box


class NoFaceError(RuntimeError):
    pass


def load_rgb(path) -> np.ndarray:
    from PIL import Image, ImageOps

    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"image not found: {p}")
    with Image.open(p) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        return np.ascontiguousarray(np.asarray(im, dtype=np.uint8))


def encode_face(backend: Backend, rgb: np.ndarray) -> np.ndarray:
    """128-d encoding of the largest face; :class:`NoFaceError` if there is none."""
    box = largest_box(backend.locate(rgb))
    if box is None:
        raise NoFaceError("no face found in the image")
    enc = backend.encode(rgb, [box])
    if not enc:
        raise NoFaceError("the face could not be encoded")
    return np.asarray(enc[0], dtype=np.float64)


def encode_file(backend: Backend, path) -> np.ndarray:
    """Encode an image file, or read a 512-byte ``.bin`` template directly."""
    p = Path(path)
    if p.suffix.lower() == ".bin":
        from .template import load

        return load(p)
    return encode_face(backend, load_rgb(p))
