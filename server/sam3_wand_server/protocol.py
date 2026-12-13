"""Wire format shared with the GIMP plug-in (see docs/protocol.md).

Binary arrays travel inside JSON as ``base64(zlib(raw bytes))``.  Images are
uploaded as a raw request body (optionally zlib-compressed) with their size
in headers, and are addressed afterwards by a content hash so that the
plug-in can skip re-uploading an image the server already has.
"""

from __future__ import annotations

import base64
import hashlib
import zlib

import numpy as np

API_VERSION = 1


def image_id(width: int, height: int, channels: int, data: bytes) -> str:
    """Content hash used as image id (the plug-in computes the same value)."""
    h = hashlib.sha1()
    h.update(f"{width}x{height}x{channels}:".encode("ascii"))
    h.update(data)
    return h.hexdigest()


def encode_plane(a: np.ndarray, stride_align: int = 1) -> dict:
    """uint8 2-D array -> JSON-able dict.  Rows are padded to ``stride_align``
    bytes (use 4 for cairo A8 surfaces)."""
    a = np.ascontiguousarray(a, dtype=np.uint8)
    h, w = a.shape
    stride = w
    if stride_align > 1 and w % stride_align:
        stride = w + (stride_align - w % stride_align)
        padded = np.zeros((h, stride), np.uint8)
        padded[:, :w] = a
        a = padded
    return {
        "width": w,
        "height": h,
        "stride": stride,
        "encoding": "zlib+base64",
        "data": base64.b64encode(zlib.compress(a.tobytes(), 3)).decode("ascii"),
    }


def decode_plane(d: dict) -> np.ndarray:
    raw = zlib.decompress(base64.b64decode(d["data"]))
    a = np.frombuffer(raw, np.uint8).reshape(d["height"], d["stride"])
    return a[:, : d["width"]]


def decode_image_body(body: bytes, width: int, height: int, channels: int, compressed: bool) -> tuple[np.ndarray, str]:
    raw = zlib.decompress(body) if compressed else body
    expected = width * height * channels
    if len(raw) != expected:
        raise ValueError(f"image body has {len(raw)} bytes, expected {expected}")
    iid = image_id(width, height, channels, raw)
    arr = np.frombuffer(raw, np.uint8).reshape(height, width, channels)
    if channels == 4:
        # composite transparent areas over neutral grey: colour values of fully
        # transparent pixels are arbitrary and would confuse the model
        a = arr[..., 3:4].astype(np.float32) / 255.0
        rgb = arr[..., :3].astype(np.float32) * a + 128.0 * (1.0 - a)
        arr = np.round(rgb).astype(np.uint8)
    elif channels == 1:
        arr = np.repeat(arr, 3, axis=2)
    elif channels == 2:  # grey + alpha
        a = arr[..., 1:2].astype(np.float32) / 255.0
        g = arr[..., 0:1].astype(np.float32) * a + 128.0 * (1.0 - a)
        arr = np.repeat(np.round(g).astype(np.uint8), 3, axis=2)
    elif channels != 3:
        raise ValueError(f"unsupported channel count {channels}")
    return np.ascontiguousarray(arr), iid
