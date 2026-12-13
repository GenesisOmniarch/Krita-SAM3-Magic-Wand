"""Talks to the SAM 3.1 engine child process through its stdin/stdout.

The engine runs in the Python environment that has PyTorch/CUDA (Krita's
bundled Python cannot load them).  It is started on first use, stays loaded
until Krita quits (it exits by itself when its stdin closes) and never opens
a network port.

Requests are queued and sent one at a time.  A request may carry a *slot*:
a newer request for the same slot replaces an older one that has not been
sent yet (hover previews, repeated clicks on one object), so the engine
never works on stale input.
"""

from __future__ import annotations

import itertools
import logging
import os
import queue
import shlex
import subprocess
import threading
import time

from . import config as cfg
from .qt_compat import QObject, QTimer, pyqtSignal
from .wire import ProtocolError, read_frame, write_frame

log = logging.getLogger(__name__)

STOPPED, STARTING, LOADING, READY, ERROR = "stopped", "starting", "loading", "ready", "error"

# priorities (lower is sent first)
P_SYSTEM, P_IMAGE, P_MASK, P_HOVER = 0, 1, 2, 3


class _Request:
    __slots__ = ("id", "method", "params", "payload", "callback", "slot", "priority", "seq", "t_sent")

    def __init__(self, rid, method, params, payload, callback, slot, priority, seq):
        self.id = rid
        self.method = method
        self.params = params
        self.payload = payload
        self.callback = callback
        self.slot = slot
        self.priority = priority
        self.seq = seq
        self.t_sent = 0.0


class EngineClient(QObject):
    """Owns the engine process.  All public methods run on the GUI thread;
    callbacks ``callback(ok, result, payload, error)`` are called there too."""

    stateChanged = pyqtSignal(str, str)  # state, detail
    busyChanged = pyqtSignal(bool)
    _frameArrived = pyqtSignal(object)
    _processEnded = pyqtSignal(str)

    def __init__(self, config: cfg.Config, parent=None):
        super().__init__(parent)
        self.config = config
        self.state = STOPPED
        self.detail = ""
        self.health: dict = {}
        self._proc = None
        self._log_file = None
        self._writer_q: "queue.Queue" = queue.Queue()
        self._ids = itertools.count(1)
        self._seq = itertools.count()
        self._pending: list[_Request] = []
        self._inflight: _Request | None = None
        self._generation = 0
        self._load_started = 0.0
        self._frameArrived.connect(self._on_frame)
        self._processEnded.connect(self._on_process_end)

    # -- lifecycle ------------------------------------------------------------

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def ensure_started(self) -> bool:
        if self.is_running():
            return True
        return self.start()

    def command(self) -> list[str] | None:
        py = cfg.find_python(self.config.get("python"))
        if not py:
            return None
        cmd = [py, "-u", "-m", "sam3_wand_engine", "--stdio", "--engine", self.config.get("engine")]
        ckpt = self.config.get("checkpoint")
        if ckpt:
            cmd += ["--checkpoint", ckpt]
        extra = self.config.get("extra_args")
        if extra:
            cmd += shlex.split(extra, posix=os.name != "nt")
        return cmd

    def start(self) -> bool:
        self.stop()
        cmd = self.command()
        if cmd is None:
            from .i18n import _

            self._set_state(
                ERROR,
                _("Python for the engine not found. Run scripts/setup_windows.ps1 or set the path under Engine."),
            )
            return False
        os.makedirs(cfg.data_dir(), exist_ok=True)
        try:
            self._log_file = open(cfg.log_path(), "wb")
        except OSError:
            self._log_file = subprocess.DEVNULL
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW: no console window
        ckpt = self.config.get("checkpoint")
        cwd = os.path.dirname(ckpt) if ckpt and os.path.isdir(os.path.dirname(ckpt)) else cfg.data_dir()
        log.info("starting engine: %s", cmd)
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._log_file,
                env=cfg.clean_environment(self.config.get("engine_path")),
                cwd=cwd,
                bufsize=0,
                **kwargs,
            )
        except OSError as exc:
            self._proc = None
            self._set_state(ERROR, f"{cmd[0]}: {exc}")
            return False
        self._generation += 1
        gen = self._generation
        self._writer_q = queue.Queue()
        threading.Thread(target=self._reader, args=(self._proc, gen), name="sam3-reader", daemon=True).start()
        threading.Thread(target=self._writer, args=(self._proc, self._writer_q), name="sam3-writer", daemon=True).start()
        self._load_started = time.time()
        self._set_state(STARTING, "")
        self.submit("wait_ready", {}, callback=self._on_ready, priority=P_SYSTEM, slot="wait_ready")
        return True

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        self._generation += 1
        self._fail_all("engine stopped")
        if proc is not None:
            self._writer_q.put(None)
            try:
                proc.stdin.close()  # the engine exits on EOF
            except Exception:
                pass
            try:
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._log_file not in (None, subprocess.DEVNULL):
            try:
                self._log_file.close()
            except Exception:
                pass
        self._log_file = None
        if self.state != ERROR:
            self._set_state(STOPPED, "")

    def loading_seconds(self) -> float:
        return time.time() - self._load_started if self.state in (STARTING, LOADING) else 0.0

    def _on_ready(self, ok, result, payload, error):
        if not ok:
            self._set_state(ERROR, error or "engine failed")
            return
        self.health = result or {}
        if self.health.get("status") == "ok":
            dev = self.health.get("device", "")
            self._set_state(READY, f"{self.health.get('engine', '')} · {dev}".strip(" ·"))
        else:
            self._set_state(ERROR, str(self.health.get("error") or self.health.get("status")))

    def _set_state(self, state: str, detail: str) -> None:
        self.state, self.detail = state, detail
        self.stateChanged.emit(state, detail)

    # -- requests -------------------------------------------------------------

    def submit(self, method, params=None, payload=b"", callback=None, slot=None, priority=P_MASK) -> int:
        """Queue a request; returns its id.  A queued request with the same
        ``slot`` is replaced (its callback is never called)."""
        r = _Request(next(self._ids), method, params or {}, payload, callback, slot, priority, next(self._seq))
        if not self.is_running() and not self.ensure_started():
            self._call(r, False, {"code": 503}, b"", self.detail or "engine not running")
            return r.id
        if slot is not None:
            self._pending = [q for q in self._pending if q.slot != slot]
        self._pending.append(r)
        self._pump()
        return r.id

    def cancel(self, slot) -> None:
        self._pending = [r for r in self._pending if r.slot != slot]

    def has_pending(self, slot=None, prefix=None) -> bool:
        reqs = self._pending + ([self._inflight] if self._inflight else [])
        for r in reqs:
            if slot is not None and r.slot == slot:
                return True
            if prefix is not None and isinstance(r.slot, tuple) and r.slot[0] == prefix:
                return True
        return False

    def inflight_seconds(self) -> float:
        r = self._inflight
        return time.perf_counter() - r.t_sent if r is not None and r.t_sent else 0.0

    def busy(self) -> bool:
        return self._inflight is not None and self._inflight.priority < P_HOVER

    def _pump(self) -> None:
        if self._inflight is not None or not self._pending or not self.is_running():
            return
        self._pending.sort(key=lambda r: (r.priority, r.seq))
        r = self._pending.pop(0)
        self._inflight = r
        r.t_sent = time.perf_counter()
        if r.method == "wait_ready" and self.state == STARTING:
            self._set_state(LOADING, "")
        self._writer_q.put(({"id": r.id, "method": r.method, "params": r.params}, r.payload))
        self.busyChanged.emit(self.busy())

    def _fail_all(self, error: str) -> None:
        reqs = ([self._inflight] if self._inflight else []) + self._pending
        self._inflight = None
        self._pending = []
        for r in reqs:
            self._call(r, False, None, b"", error)
        self.busyChanged.emit(False)

    @staticmethod
    def _call(r: _Request, ok, result, payload, error) -> None:
        if r.callback is None:
            return
        try:
            r.callback(ok, result, payload, error)
        except Exception:
            log.exception("callback for %s failed", r.method)

    # -- threads --------------------------------------------------------------

    def _writer(self, proc, q) -> None:
        while True:
            item = q.get()
            if item is None:
                return
            header, payload = item
            try:
                write_frame(proc.stdin, header, payload)
            except (OSError, ValueError) as exc:
                log.debug("write to engine failed: %s", exc)
                return

    def _reader(self, proc, gen) -> None:
        reason = ""
        try:
            while True:
                frame = read_frame(proc.stdout)
                if frame is None:
                    break
                self._frameArrived.emit((gen, frame[0], frame[1]))
        except (ProtocolError, OSError, ValueError) as exc:
            reason = str(exc)
        try:
            code = proc.wait(timeout=5)
        except Exception:
            code = None
        if gen == self._generation:
            self._processEnded.emit(reason or f"engine exited (code {code})")

    def _on_frame(self, item) -> None:
        gen, header, payload = item
        if gen != self._generation:
            return
        r = self._inflight
        if r is None or header.get("id") != r.id:
            log.warning("unexpected response %s", header.get("id"))
            return
        self._inflight = None
        ok = bool(header.get("ok"))
        result = header.get("result")
        if isinstance(result, dict):
            result["_elapsed_ms"] = round((time.perf_counter() - r.t_sent) * 1000.0, 1)
        err = None if ok else str(header.get("error") or "error")
        if not ok:
            result = {"code": header.get("code", 500)}
        self._call(r, ok, result, payload, err)
        # the callback may have queued more work
        QTimer.singleShot(0, self._pump)
        self.busyChanged.emit(self.busy())

    def _on_process_end(self, reason: str) -> None:
        self._proc = None
        self._generation += 1
        tail = self.log_tail()
        self._fail_all("engine stopped")
        self._set_state(ERROR, (reason + ("\n" + tail if tail else "")).strip())

    def log_tail(self, n: int = 1200) -> str:
        try:
            with open(cfg.log_path(), "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - n))
                text = f.read().decode("utf-8", "replace")
        except OSError:
            return ""
        lines = [ln for ln in text.splitlines() if ln.strip()]
        # the last error line is the most useful one
        for ln in reversed(lines):
            if "Error" in ln or "error" in ln or "Exception" in ln:
                return ln.strip()[-400:]
        return lines[-1].strip()[-400:] if lines else ""

    def shutdown(self) -> None:
        if self.is_running():
            try:
                self._writer_q.put(({"id": 0, "method": "shutdown", "params": {}}, b""))
            except Exception:
                pass
        self.stop()
