"""HTTP client for the SAM3 Magic Wand server, plus configuration and
server auto-start.  Standard library only (runs inside GIMP's Python)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zlib

DEFAULT_URL = "http://127.0.0.1:7865"

DEFAULT_CONFIG = {
    "server_url": DEFAULT_URL,
    "token": "",
    # command used to start the server when it is not running, e.g.
    # ["C:/sam3/venv/Scripts/python.exe", "-m", "sam3_wand_server", "--checkpoint", "C:/sam3/sam3.1_multiplex.pt"]
    "server_command": None,
    "server_cwd": None,
    "startup_timeout": 600,
    "request_timeout": 300,
    "preview_max_side": 1280,
    "compress_upload": True,
}


class ServerError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class ServerUnavailable(ServerError):
    pass


# ---------------------------------------------------------------------------
# configuration
# ---------------------------------------------------------------------------


def config_dir() -> str:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "sam3-magic-wand")


def config_path() -> str:
    return os.environ.get("SAM3_WAND_CONFIG") or os.path.join(config_dir(), "config.json")


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(config_path(), "r", encoding="utf-8") as f:
            user = json.load(f)
        if isinstance(user, dict):
            cfg.update(user)
    except (OSError, ValueError):
        pass
    if os.environ.get("SAM3_WAND_SERVER"):
        cfg["server_url"] = os.environ["SAM3_WAND_SERVER"]
    if os.environ.get("SAM3_WAND_TOKEN"):
        cfg["token"] = os.environ["SAM3_WAND_TOKEN"]
    return cfg


def save_config(cfg: dict) -> None:
    os.makedirs(os.path.dirname(config_path()), exist_ok=True)
    tmp = config_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, config_path())


def load_ui_state() -> dict:
    try:
        with open(os.path.join(config_dir(), "ui_state.json"), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_ui_state(state: dict) -> None:
    try:
        os.makedirs(config_dir(), exist_ok=True)
        with open(os.path.join(config_dir(), "ui_state.json"), "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# wire helpers
# ---------------------------------------------------------------------------


def image_id(width: int, height: int, channels: int, data: bytes) -> str:
    h = hashlib.sha1()
    h.update(f"{width}x{height}x{channels}:".encode("ascii"))
    h.update(data)
    return h.hexdigest()


def decode_plane(d: dict) -> bytes:
    """Return the raw (stride-padded) bytes of an encoded plane."""
    return zlib.decompress(base64.b64decode(d["data"]))


def unpad_plane(d: dict, raw: bytes | None = None) -> bytes:
    """Raw bytes without row padding (width bytes per row)."""
    raw = decode_plane(d) if raw is None else raw
    w, h, stride = d["width"], d["height"], d["stride"]
    if stride == w:
        return raw
    mv = memoryview(raw)
    return b"".join(mv[y * stride : y * stride + w] for y in range(h))


# ---------------------------------------------------------------------------
# client
# ---------------------------------------------------------------------------


class Sam3Client:
    def __init__(self, url: str = DEFAULT_URL, token: str = "", timeout: float = 300.0, compress_upload: bool = True):
        self.url = url.rstrip("/")
        self.token = token or ""
        self.timeout = timeout
        self.compress_upload = compress_upload
        self._images: dict[str, tuple[int, int, int, bytes]] = {}

    @classmethod
    def from_config(cls, cfg: dict | None = None) -> "Sam3Client":
        cfg = cfg or load_config()
        return cls(
            cfg.get("server_url") or DEFAULT_URL,
            cfg.get("token") or "",
            float(cfg.get("request_timeout") or 300),
            bool(cfg.get("compress_upload", True)),
        )

    # -- low level ------------------------------------------------------------

    def _request(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None, timeout: float | None = None):
        hdrs = {"Accept": "application/json"}
        if self.token:
            hdrs["X-Auth-Token"] = self.token
        hdrs.update(headers or {})
        req = urllib.request.Request(self.url + path, data=body, method=method, headers=hdrs)
        # never route localhost traffic through a system proxy
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout or self.timeout) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read() or b"{}")
            except ValueError:
                payload = {"error": str(exc)}
            return exc.code, payload
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ServerUnavailable(f"cannot reach SAM3 server at {self.url}: {reason}")

    def _json(self, path: str, obj: dict, timeout: float | None = None) -> dict:
        status, payload = self._request(
            "POST", path, json.dumps(obj).encode("utf-8"), {"Content-Type": "application/json"}, timeout
        )
        if status != 200:
            raise ServerError(payload.get("error") or f"HTTP {status}", status)
        return payload

    # -- API ------------------------------------------------------------------

    def health(self, timeout: float = 3.0) -> dict:
        status, payload = self._request("GET", "/v1/health", timeout=timeout)
        if status != 200:
            raise ServerError(payload.get("error") or f"HTTP {status}", status)
        return payload

    def ensure_image(self, width: int, height: int, channels: int, data: bytes) -> str:
        """Upload an image unless the server already has it; returns its id."""
        iid = image_id(width, height, channels, data)
        self._images[iid] = (width, height, channels, data)
        status, _ = self._request("GET", f"/v1/images/{iid}")
        if status == 200:
            return iid
        return self._upload(iid)

    def _upload(self, iid: str) -> str:
        width, height, channels, data = self._images[iid]
        body = zlib.compress(data, 1) if self.compress_upload else data
        headers = {
            "Content-Type": "application/octet-stream",
            "X-Image-Width": str(width),
            "X-Image-Height": str(height),
            "X-Image-Channels": str(channels),
        }
        if self.compress_upload:
            headers["Content-Encoding"] = "deflate"
        status, payload = self._request("POST", "/v1/images", body, headers)
        if status != 200:
            raise ServerError(payload.get("error") or f"upload failed (HTTP {status})", status)
        if payload.get("image_id") != iid:
            raise ServerError("server computed a different image id (corrupted upload?)")
        return iid

    def _with_reupload(self, path: str, req: dict) -> dict:
        try:
            return self._json(path, req)
        except ServerError as exc:
            # server restarted or evicted the image: upload again and retry once
            if exc.status == 404 and req.get("image_id") in self._images:
                self._upload(req["image_id"])
                return self._json(path, req)
            raise

    def compose(self, req: dict) -> dict:
        return self._with_reupload("/v1/compose", req)

    def hittest(self, req: dict) -> dict:
        return self._with_reupload("/v1/hittest", req)

    def release(self, iid: str) -> None:
        try:
            self._json("/v1/release", {"image_id": iid}, timeout=5)
        except ServerError:
            pass

    # -- server lifecycle -------------------------------------------------------

    def wait_until_ready(self, timeout: float, progress=None, cancelled=None) -> dict:
        """Poll /health until the model is loaded."""
        t0 = time.time()
        last_err = None
        while time.time() - t0 < timeout:
            if cancelled and cancelled():
                raise ServerUnavailable("cancelled")
            try:
                h = self.health()
                if h.get("status") == "ok":
                    return h
                if h.get("status") == "error":
                    raise ServerError("SAM3 server failed to load the model: " + str(h.get("error")))
                if progress:
                    progress(f"loading model… {h.get('loading_seconds', 0):.0f}s")
            except ServerUnavailable as exc:
                last_err = exc
                if progress:
                    progress("starting server…")
            time.sleep(0.5)
        raise ServerUnavailable(f"SAM3 server did not become ready in {timeout:.0f}s ({last_err})")

    def ensure_server(self, cfg: dict | None = None, progress=None, cancelled=None) -> dict:
        """Make sure a server is running and ready, starting it if configured."""
        cfg = cfg or load_config()
        try:
            h = self.health()
            if h.get("status") == "ok":
                return h
            if h.get("status") == "loading":
                return self.wait_until_ready(float(cfg.get("startup_timeout") or 600), progress, cancelled)
            raise ServerError("SAM3 server failed to load the model: " + str(h.get("error")))
        except ServerUnavailable:
            cmd = cfg.get("server_command")
            if not cmd:
                raise ServerUnavailable(
                    f"SAM3 server is not running at {self.url} and no 'server_command' is set in "
                    f"{config_path()}. Start it with: python -m sam3_wand_server --checkpoint sam3.1_multiplex.pt"
                )
            start_server_process(cmd, cfg.get("server_cwd"))
            return self.wait_until_ready(float(cfg.get("startup_timeout") or 600), progress, cancelled)


def start_server_process(cmd, cwd=None) -> subprocess.Popen:
    """Start the server detached from GIMP so it survives the plug-in."""
    if isinstance(cmd, str):
        cmd = shlex.split(cmd, posix=not sys.platform.startswith("win"))
    log_path = os.path.join(config_dir(), "server.log")
    os.makedirs(config_dir(), exist_ok=True)
    log = open(log_path, "ab")
    kwargs: dict = dict(stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=cwd or None)
    if sys.platform.startswith("win"):
        flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True
    # GIMP sets PYTHONPATH/PYTHONHOME for its own interpreter; do not leak them
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP")}
    kwargs["env"] = env
    return subprocess.Popen(cmd, **kwargs)
