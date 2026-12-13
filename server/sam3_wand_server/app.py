"""Tiny HTTP front-end (stdlib only) for :class:`Service`.

Endpoints (JSON unless noted)::

    GET  /v1/health
    GET  /v1/images/<id>          200 if cached, 404 otherwise
    POST /v1/images               raw pixels; headers X-Image-Width/-Height/-Channels,
                                  Content-Encoding: deflate (optional)
    POST /v1/compose              selection document -> mask
    POST /v1/hittest              which concept instance is under (x, y)
    POST /v1/release              {"image_id": ...}
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .protocol import decode_image_body
from .service import NotFound, RequestError, Service

log = logging.getLogger(__name__)

MAX_BODY = 1 << 31  # 2 GiB
_IMAGE_RE = re.compile(r"^/v1/images/([0-9a-f]{40})$")


def make_handler(service: Service, token: str | None = None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SAM3MagicWand/1"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # route through logging
            log.debug("%s - %s", self.address_string(), fmt % args)

        # -- helpers -------------------------------------------------------
        def _send_json(self, code: int, obj) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorised(self) -> bool:
            if not token:
                return True
            got = self.headers.get("X-Auth-Token", "")
            if hmac.compare_digest(got, token):
                return True
            self._send_json(401, {"error": "unauthorised"})
            return False

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > MAX_BODY:
                raise RequestError("bad Content-Length")
            data = bytearray()
            while len(data) < n:
                chunk = self.rfile.read(min(n - len(data), 1 << 22))
                if not chunk:
                    break
                data += chunk
            return bytes(data)

        def _json_body(self) -> dict:
            try:
                obj = json.loads(self._body() or b"{}")
            except json.JSONDecodeError as exc:
                raise RequestError(f"invalid JSON: {exc}")
            if not isinstance(obj, dict):
                raise RequestError("JSON body must be an object")
            return obj

        def _guard(self, fn):
            try:
                fn()
            except NotFound as exc:
                self._send_json(404, {"error": "image not found", "image_id": str(exc)})
            except RequestError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                log.error("request failed:\n%s", traceback.format_exc())
                self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

        # -- routes --------------------------------------------------------
        def do_GET(self):
            if not self._authorised():
                return
            path = self.path.split("?", 1)[0]
            if path in ("/", "/v1/health"):
                return self._send_json(200, service.health())
            m = _IMAGE_RE.match(path)
            if m:
                ok = service.has_image(m.group(1))
                return self._send_json(200 if ok else 404, {"image_id": m.group(1), "cached": ok})
            self._send_json(404, {"error": "not found"})

        def do_POST(self):
            if not self._authorised():
                return
            path = self.path.split("?", 1)[0]
            if path == "/v1/images":
                return self._guard(self._post_image)
            if path == "/v1/compose":
                return self._guard(lambda: self._send_json(200, service.compose(self._json_body())))
            if path == "/v1/hittest":
                return self._guard(lambda: self._send_json(200, service.hittest(self._json_body())))
            if path == "/v1/release":
                return self._guard(
                    lambda: self._send_json(200, service.release(str(self._json_body().get("image_id"))))
                )
            self._send_json(404, {"error": "not found"})

        def _post_image(self):
            try:
                w = int(self.headers["X-Image-Width"])
                h = int(self.headers["X-Image-Height"])
                c = int(self.headers.get("X-Image-Channels", "3"))
            except (KeyError, TypeError, ValueError):
                raise RequestError("X-Image-Width / X-Image-Height headers are required")
            if w <= 0 or h <= 0 or w * h > 400_000_000:
                raise RequestError("unsupported image size")
            compressed = self.headers.get("Content-Encoding", "").lower() in ("deflate", "zlib")
            try:
                rgb, iid = decode_image_body(self._body(), w, h, c, compressed)
            except ValueError as exc:
                raise RequestError(str(exc))
            self._send_json(200, service.add_image(iid, rgb))

    return Handler


def serve(service: Service, host: str = "127.0.0.1", port: int = 7865, token: str | None = None) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), make_handler(service, token))
    httpd.daemon_threads = True
    return httpd
