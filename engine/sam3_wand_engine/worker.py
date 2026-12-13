"""stdin/stdout worker: the engine side of the Krita plug-in.

Krita starts ``python -m sam3_wand_engine --stdio`` as a child process and
talks to it through the process's own stdin and stdout (see ``wire.py``).
No socket and no port is opened.  The worker exits when stdin is closed,
i.e. when Krita quits or kills it.

Methods (``params`` -> ``result``):

``health``       {} -> status of the model ("loading" / "ok" / "error")
``wait_ready``   {"timeout"?} -> same as health, after the model has loaded
``has_image``    {"image_id"} -> {"present": bool}
``add_image``    {"image_id", "width", "height", "channels", "order"?, "compressed"?,
                  "full_width"?, "full_height"?}
                 + payload = raw 8-bit pixels (RGBA/BGRA/RGB/grey) -> {"image_id"}
                 full_* = size of the real image when the pixels are a
                 down-scaled copy (prompts/results use real image pixels)
``prepare``      {"image_id"} -> compute the embedding before the first click
``object_mask``  see ``Service.object_mask``; payload = mask bytes
``release``      {"image_id"}
``shutdown``     {} -> the worker exits after replying
"""

from __future__ import annotations

import logging
import time
import os
import sys
import threading
import traceback
import zlib

import numpy as np

from . import __version__
from .protocol import decode_image_body
from .service import NotFound, RequestError, Service
from .wire import PROTOCOL_VERSION, ProtocolError, read_frame, write_frame

log = logging.getLogger(__name__)


def claim_stdio():
    """Return private binary streams for the protocol and point ``sys.stdout``
    (and file descriptor 1) at stderr, so that a stray ``print`` in a
    third-party library can never corrupt the frame stream."""
    out_fd = os.dup(sys.stdout.fileno())
    in_fd = os.dup(sys.stdin.fileno())
    if os.name == "nt":
        import msvcrt

        for fd in (out_fd, in_fd):
            msvcrt.setmode(fd, os.O_BINARY)
    sys.stdout.flush()
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    rfile = os.fdopen(in_fd, "rb", buffering=1 << 16)
    wfile = os.fdopen(out_fd, "wb", buffering=1 << 16)
    return rfile, wfile


class Worker:
    def __init__(self, service: Service, rfile, wfile):
        self.service = service
        self.rfile = rfile
        self.wfile = wfile
        self._write_lock = threading.Lock()
        self._running = True

    # -- loop -----------------------------------------------------------------

    def serve(self) -> int:
        log.info("SAM3 Magic Wand engine %s ready for requests on stdin", __version__)
        while self._running:
            try:
                frame = read_frame(self.rfile)
            except ProtocolError as exc:
                log.error("protocol error, exiting: %s", exc)
                return 2
            if frame is None:  # parent closed the pipe (Krita quit)
                log.info("stdin closed, exiting")
                return 0
            header, payload = frame
            self.handle(header, payload)
        return 0

    def send(self, header: dict, payload: bytes = b"") -> None:
        with self._write_lock:
            write_frame(self.wfile, header, payload)

    def handle(self, header: dict, payload: bytes) -> None:
        rid = header.get("id")
        method = header.get("method")
        params = header.get("params") or {}
        fn = getattr(self, "m_" + str(method), None)
        try:
            if fn is None:
                raise RequestError(f"unknown method {method!r}")
            out = fn(params, payload)
            result, data = out if isinstance(out, tuple) else (out, b"")
            self.send({"id": rid, "ok": True, "result": result}, data)
        except RequestError as exc:
            self.send({"id": rid, "ok": False, "code": 400, "error": str(exc)})
        except NotFound as exc:
            self.send({"id": rid, "ok": False, "code": 404, "error": f"unknown image {exc}"})
        except Exception as exc:
            log.error("%s failed:\n%s", method, traceback.format_exc())
            self.send({"id": rid, "ok": False, "code": 500, "error": f"{type(exc).__name__}: {exc}"})

    # -- methods ----------------------------------------------------------------

    def m_health(self, params, payload):
        d = self.service.health()
        d["protocol"] = PROTOCOL_VERSION
        d["pid"] = os.getpid()
        return d

    def m_wait_ready(self, params, payload):
        timeout = params.get("timeout")
        self.service.wait_ready(None if timeout is None else float(timeout))
        return self.m_health(params, payload)

    def m_has_image(self, params, payload):
        return {"present": self.service.has_image(str(params.get("image_id")))}

    def m_add_image(self, params, payload):
        try:
            w, h, c = int(params["width"]), int(params["height"]), int(params.get("channels", 4))
        except (KeyError, TypeError, ValueError):
            raise RequestError("add_image needs width, height and channels")
        if w <= 0 or h <= 0:
            raise RequestError("empty image")
        try:
            rgb, computed_id = decode_image_body(payload, w, h, c, bool(params.get("compressed")))
        except (ValueError, zlib.error) as exc:
            raise RequestError(str(exc))
        if params.get("order") == "bgra" and c >= 3:
            rgb = np.ascontiguousarray(rgb[..., ::-1])
        iid = str(params.get("image_id") or computed_id)
        full = None
        if params.get("full_width") and params.get("full_height"):
            full = (int(params["full_width"]), int(params["full_height"]))
        return self.service.add_image(iid, rgb, full)

    def m_prepare(self, params, payload):
        return self.service.prepare(str(params.get("image_id")))

    def m_object_mask(self, params, payload):
        t0 = time.perf_counter()
        try:
            result, data = self.service.object_mask(params, payload)
        except Exception as exc:
            log.warning("object_mask doc=%s failed: %s", params.get("doc"), exc)
            raise
        # one line per click (hover previews only at debug level)
        level = logging.DEBUG if params.get("doc") == "hover" else logging.INFO
        obj = params.get("object") or {}
        log.log(level, "object_mask doc=%s type=%s mode=%s empty=%s box=%s instances=%s %.0f ms",
                params.get("doc"), obj.get("type"), (params.get("output") or {}).get("mode"),
                result.get("empty"), [result.get(k) for k in ("x", "y", "width", "height")],
                len((result.get("info") or {}).get("instances") or []), (time.perf_counter() - t0) * 1000.0)
        return result, data

    def m_release(self, params, payload):
        return self.service.release(str(params.get("image_id")))

    def m_shutdown(self, params, payload):
        self._running = False
        return {"bye": True}


def run_stdio(engine_factory, max_images: int = 4) -> int:
    rfile, wfile = claim_stdio()
    service = Service(engine_factory, max_images=max_images)
    worker = Worker(service, rfile, wfile)
    try:
        return worker.serve()
    finally:
        service.shutdown()
