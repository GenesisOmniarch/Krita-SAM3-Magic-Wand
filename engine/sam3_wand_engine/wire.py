"""Framing for the stdin/stdout pipe between the Krita plug-in and the engine.

This file is shared verbatim by the engine (``engine/sam3_wand_engine/wire.py``)
and the Krita plug-in (``krita/sam3_magic_wand/wire.py``); a test checks that
both copies are identical.  It must stay pure Python (no numpy, no Qt) because
Krita's bundled Python has neither numpy nor the engine's dependencies.

One frame::

    uint32 LE  header length
    bytes      header, UTF-8 JSON object
    uint32 LE  payload length
    bytes      payload (raw binary data, may be empty)

Requests carry ``{"id": n, "method": "...", "params": {...}}``; responses carry
``{"id": n, "ok": true, "result": {...}}`` or
``{"id": n, "ok": false, "error": "...", "code": 400|404|500}``.
No network socket is involved anywhere: the engine is a child process of
Krita and talks only through its own stdin and stdout.
"""

from __future__ import annotations

import json
import struct

PROTOCOL_VERSION = 2
MAX_HEADER = 64 * 1024 * 1024
MAX_PAYLOAD = 4 * 1024 * 1024 * 1024 - 1

_U32 = struct.Struct("<I")


class ProtocolError(IOError):
    """The byte stream is not a valid frame sequence."""


def encode_frame(header: dict, payload: bytes = b"") -> bytes:
    h = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    payload = bytes(payload or b"")
    if len(h) > MAX_HEADER or len(payload) > MAX_PAYLOAD:
        raise ProtocolError("frame too large")
    return b"".join((_U32.pack(len(h)), h, _U32.pack(len(payload)), payload))


def write_frame(stream, header: dict, payload: bytes = b"") -> None:
    """Write one frame and flush.  ``stream`` is a binary file object."""
    h = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(h) > MAX_HEADER:
        raise ProtocolError("header too large")
    stream.write(_U32.pack(len(h)))
    stream.write(h)
    n = len(payload) if payload else 0
    stream.write(_U32.pack(n))
    if n:
        # large payloads are written through a memoryview to avoid a copy
        stream.write(memoryview(payload))
    stream.flush()


def _read_exact(stream, n: int) -> bytes | None:
    """Read exactly ``n`` bytes; ``None`` on a clean EOF before the first byte."""
    if n == 0:
        return b""
    chunks = []
    got = 0
    while got < n:
        b = stream.read(n - got)
        if not b:
            if got == 0:
                return None
            raise ProtocolError(f"stream ended inside a frame ({got}/{n} bytes)")
        chunks.append(b)
        got += len(b)
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


def read_frame(stream):
    """Read one frame -> ``(header: dict, payload: bytes)``; ``None`` on EOF."""
    raw = _read_exact(stream, 4)
    if raw is None:
        return None
    (hlen,) = _U32.unpack(raw)
    if hlen > MAX_HEADER:
        raise ProtocolError(f"header length {hlen} too large")
    h = _read_exact(stream, hlen)
    if h is None:
        raise ProtocolError("stream ended inside a frame")
    try:
        header = json.loads(h.decode("utf-8"))
    except ValueError as exc:
        raise ProtocolError(f"bad frame header: {exc}") from None
    if not isinstance(header, dict):
        raise ProtocolError("frame header is not a JSON object")
    raw = _read_exact(stream, 4)
    if raw is None:
        raise ProtocolError("stream ended inside a frame")
    (plen,) = _U32.unpack(raw)
    payload = _read_exact(stream, plen)
    if payload is None:
        raise ProtocolError("stream ended inside a frame")
    return header, payload
