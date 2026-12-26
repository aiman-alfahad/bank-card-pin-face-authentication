"""The 512-byte face template format.

A template is the 128-number face descriptor of dlib's ResNet face model, stored
as **128 little-endian float32 values, no header, 512 bytes**: the same format as
in [face-verification-biometric-template](https://github.com/aiman-alfahad/face-verification-biometric-template).
In this project the 512 bytes are never written to disk in clear: the bank
encrypts them with a key derived from the customer's PIN (see :mod:`bankface.crypto`).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

DIM = 128
DTYPE = np.dtype("<f4")
NBYTES = DIM * DTYPE.itemsize  # 512


class TemplateError(ValueError):
    """Malformed template."""


def to_bytes(encoding) -> bytes:
    v = np.asarray(encoding, dtype=np.float64).reshape(-1)
    if v.size != DIM:
        raise TemplateError(f"expected {DIM} values, got {v.size}")
    if not np.all(np.isfinite(v)):
        raise TemplateError("encoding contains NaN or infinite values")
    return v.astype(DTYPE).tobytes()


def from_bytes(data: bytes) -> np.ndarray:
    if len(data) != NBYTES:
        raise TemplateError(f"a template must be exactly {NBYTES} bytes, got {len(data)}")
    v = np.frombuffer(data, dtype=DTYPE).astype(np.float64)
    if not np.all(np.isfinite(v)):
        raise TemplateError("template contains NaN or infinite values")
    return v


def load(path) -> np.ndarray:
    """Read a plain ``.bin`` template (e.g. one exported by the sibling project)."""
    p = Path(path)
    if not p.is_file():
        raise TemplateError(f"template not found: {p}")
    return from_bytes(p.read_bytes())
