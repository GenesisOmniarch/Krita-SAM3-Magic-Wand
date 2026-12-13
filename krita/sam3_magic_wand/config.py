"""Plug-in settings, stored with Krita's own settings (kritarc)."""

from __future__ import annotations

import glob
import os
import sys

GROUP = "sam3_magic_wand"
# KisSelectionTags.h enum values differ from the visual button order.
ACTIONS = ("replace", "add", "subtract", "intersect", "xor")

DEFAULTS = {
    # engine
    "python": "",  # empty = auto-detect the venv made by scripts/setup_windows.ps1
    "engine_path": "",  # extra PYTHONPATH (to run the engine from a source checkout)
    "checkpoint": "",  # empty = engine default ($SAM3_CHECKPOINT, models/, ~/.cache/...)
    "engine": "sam3.1",  # or "mock"
    "extra_args": "",
    "max_side": 4096,  # larger images are down-scaled before they are sent to the model
    # interaction
    "mode": "object",  # object, similar, color or boundary
    "operation": "replace",
    "limit_selection": False,
    "tolerance": 20,
    "gap": 0,
    "dark_stop": 0,
    "spread": 100,
    "contiguous": True,
    "boundary": "#000000",
    "hover_delay": 30,
    "hover_opacity": 28,
    "smooth": 0.0,
    "hole_limit": 0.0,
    "sensitivity": 0.0,  # -1 .. +1, default for new objects
    "hover": True,
    "sample": "merged",  # "merged" | "layer" | "labels"
    "labels": "",
    "min_score": 0.5,
    # refinement (pixels of the real image)
    "antialias": True,
    "grow": 0.0,
    "feather": 0.0,
    "fill_holes": False,
    "min_island": 0.0,
    "edge_refine": 0.0,
}


class _MemoryStore:
    def __init__(self):
        self.d = {}

    def read(self, key, default):
        return self.d.get(key, default)

    def write(self, key, value):
        self.d[key] = value


class _KritaStore:
    def __init__(self, krita):
        self.k = krita

    def read(self, key, default):
        if key == "operation":
            index = self.k.readSetting("KisToolSelectBase", "selectionAction", "")
            if index in ("0", "1", "2", "3", "4"):
                return ACTIONS[int(index)]
        return self.k.readSetting(GROUP, key, default)

    def write(self, key, value):
        if key == "operation" and value in ACTIONS:
            self.k.writeSetting("KisToolSelectBase", "selectionAction", str(ACTIONS.index(value)))
            return
        self.k.writeSetting(GROUP, key, value)


def _convert(value: str, default):
    if isinstance(default, bool):
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default
    if isinstance(default, float):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
    return str(value)


class Config:
    def __init__(self, store=None):
        if store is None:
            try:
                from krita import Krita

                store = _KritaStore(Krita.instance())
            except Exception:
                store = _MemoryStore()
        self._store = store
        self._cache: dict = {}

    def get(self, key: str):
        if key not in self._cache:
            default = DEFAULTS[key]
            raw = self._store.read(key, "\x00")
            self._cache[key] = default if raw in ("\x00", None) else _convert(raw, default)
        return self._cache[key]

    def set(self, key: str, value) -> None:
        default = DEFAULTS[key]
        value = _convert(value, default) if not isinstance(value, type(default)) else value
        self._cache[key] = value
        self._store.write(key, str(value).lower() if isinstance(value, bool) else str(value))

    def __getitem__(self, key):
        return self.get(key)

    def reload_action(self):
        self._cache.pop("operation", None)

    def post_params(self) -> dict:
        return {
            "antialias": bool(self.get("antialias")),
            "grow": float(self.get("grow")),
            "feather": float(self.get("feather")),
            "dark_stop": self.get("dark_stop"),
            "smooth": float(self.get("smooth")),
            "fill_holes": (self.get("hole_limit") or -1.0) if self.get("fill_holes") else 0.0,
            "min_island": float(self.get("min_island")),
            "edge_refine": float(self.get("edge_refine")),
        }


def data_dir() -> str:
    """Per-user folder of the plug-in (venv, logs)."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        return os.path.join(base, "SAM3MagicWand")
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "sam3-magic-wand")


def log_path() -> str:
    return os.path.join(data_dir(), "engine.log")


def python_candidates() -> list[str]:
    d = data_dir()
    if os.name == "nt":
        c = [os.path.join(d, "venv", "Scripts", "python.exe")]
        c += sorted(glob.glob(os.path.join(d, "venv*", "Scripts", "python.exe")))
    else:
        c = [os.path.join(d, "venv", "bin", "python3"), os.path.join(d, "venv", "bin", "python")]
    return c


def find_python(configured: str = "") -> str | None:
    """The engine's interpreter: the configured one, else the setup venv.

    Krita's own ``sys.executable`` is never used: it is krita.exe, and
    Krita's bundled Python has neither PyTorch nor CUDA."""
    if configured:
        return configured if os.path.isfile(configured) else None
    for c in python_candidates():
        if os.path.isfile(c):
            return c
    env = os.environ.get("SAM3_WAND_PYTHON")
    if env and os.path.isfile(env):
        return env
    return None


def clean_environment(engine_path: str = "") -> dict:
    """Environment for the engine process: Krita's Python settings removed
    (they would break another interpreter) and Krita's own folders dropped
    from PATH (its DLLs must not shadow PyTorch's)."""
    env = dict(os.environ)
    for k in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONEXECUTABLE", "PYTHONUSERBASE",
              "QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "PYQT_PLUGIN_PATH"):
        env.pop(k, None)
    krita_dirs = set()
    for p in (sys.executable, getattr(sys, "_base_executable", "")):
        if p:
            krita_dirs.add(os.path.normcase(os.path.dirname(os.path.dirname(os.path.abspath(p)))))
    try:
        from .qt_compat import QtCore

        app_dir = QtCore.QCoreApplication.applicationDirPath()
        if app_dir:
            krita_dirs.add(os.path.normcase(os.path.dirname(os.path.abspath(app_dir))))
    except Exception:
        pass
    if os.name == "nt":
        parts = env.get("PATH", "").split(os.pathsep)
        keep = [p for p in parts if p and not any(os.path.normcase(os.path.abspath(p)).startswith(k + os.sep) for k in krita_dirs if len(k) > 3)]
        env["PATH"] = os.pathsep.join(keep)
    # The importable ZIP carries its matching code. Only the worker process
    # sees this path, ahead of the old package in the existing virtualenv.
    # A developer checkout can still override it explicitly.
    if not engine_path:
        bundled = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_engine")
        if os.path.isfile(os.path.join(bundled, "sam3_wand_engine", "__main__.py")):
            engine_path = bundled
    if engine_path:
        env["PYTHONPATH"] = engine_path
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env
