#!/usr/bin/env python3
"""Build the release archives into ``dist/``.

* ``SAM3MagicWand-<version>-krita-plugin.zip`` - plug-in and matching worker code in
  the layout Krita's *Tools > Scripts > Import Python Plugin from File...*
  expects (``sam3_magic_wand.desktop`` + ``sam3_magic_wand/``, with explicit
  directory entries, which the importer looks for).
* ``SAM3MagicWand-<version>.zip`` - everything needed to install: plug-in,
  engine, setup scripts, docs (no tests), in one top-level folder.
* ``SHA256SUMS.txt``

The archives are reproducible (fixed timestamps, sorted entries).

    python scripts/build_release.py [--out dist]
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = "sam3_magic_wand"
EPOCH = (2026, 1, 1, 0, 0, 0)
SKIP_DIRS = {"__pycache__", ".pytest_cache", "build", "dist", ".venv"}
SKIP_SUFFIXES = (".pyc", ".pyo", ".pt", ".egg-info")


def read_version(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        m = re.search(r'^__version__\s*=\s*"([^"]+)"', f.read(), re.M)
    if not m:
        raise SystemExit(f"no __version__ in {path}")
    return m.group(1)


def version() -> str:
    plugin = read_version(os.path.join(ROOT, "krita", PLUGIN, "__init__.py"))
    engine = read_version(os.path.join(ROOT, "engine", "sam3_wand_engine", "__init__.py"))
    with open(os.path.join(ROOT, "engine", "pyproject.toml"), encoding="utf-8") as f:
        m = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.M)
    project = m.group(1) if m else None
    if not (plugin == engine == project):
        raise SystemExit(f"version mismatch: plug-in {plugin}, engine {engine}, pyproject {project}")
    return plugin


def walk(top: str):
    """Files under ``top`` (relative paths with '/'), sorted, without caches."""
    out = []
    for d, dirs, files in os.walk(top):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.endswith(".egg-info"))
        for name in sorted(files):
            if name.endswith(SKIP_SUFFIXES):
                continue
            out.append(os.path.relpath(os.path.join(d, name), top).replace(os.sep, "/"))
    return out


class Zip:
    def __init__(self, path: str):
        self.z = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9)
        self.dirs: set = set()

    def _dir(self, arc_dir: str) -> None:
        parts = arc_dir.strip("/").split("/")
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i]) + "/"
            if d not in self.dirs:
                self.dirs.add(d)
                info = zipfile.ZipInfo(d, EPOCH)
                info.external_attr = (0o40755 << 16) | 0x10
                self.z.writestr(info, b"")

    def add(self, src: str, arc: str) -> None:
        if "/" in arc:
            self._dir(arc.rsplit("/", 1)[0])
        info = zipfile.ZipInfo(arc, EPOCH)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = (0o100755 if arc.endswith((".sh", ".py")) and "/scripts/" in "/" + arc else 0o100644) << 16
        with open(src, "rb") as f:
            self.z.writestr(info, f.read())

    def add_tree(self, src_dir: str, arc_dir: str) -> None:
        self._dir(arc_dir)
        for rel in walk(src_dir):
            self.add(os.path.join(src_dir, rel), f"{arc_dir}/{rel}")

    def close(self) -> None:
        self.z.close()


def build_plugin(out: str, ver: str) -> str:
    path = os.path.join(out, f"SAM3MagicWand-{ver}-krita-plugin.zip")
    z = Zip(path)
    z.add(os.path.join(ROOT, "krita", f"{PLUGIN}.desktop"), f"{PLUGIN}.desktop")
    z.add_tree(os.path.join(ROOT, "krita", PLUGIN), PLUGIN)
    # Krita imports only files below the desktop entry's module directory.
    # Ship the worker there, without copying Python, dependencies or weights.
    z.add_tree(os.path.join(ROOT, "engine", "sam3_wand_engine"), f"{PLUGIN}/_engine/sam3_wand_engine")
    z.close()
    return path


def build_bundle(out: str, ver: str) -> str:
    top = f"SAM3MagicWand-{ver}"
    path = os.path.join(out, f"{top}.zip")
    z = Zip(path)
    for name in ("README.md", "LICENSE"):
        z.add(os.path.join(ROOT, name), f"{top}/{name}")
    z.add(os.path.join(ROOT, "scripts", "install_windows.bat"), f"{top}/install_windows.bat")
    for d in ("krita", "engine", "scripts", "docs"):
        z.add_tree(os.path.join(ROOT, d), f"{top}/{d}")
    z.close()
    return path


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    args = ap.parse_args(argv)
    ver = version()
    os.makedirs(args.out, exist_ok=True)
    paths = [build_plugin(args.out, ver), build_bundle(args.out, ver)]
    sums = os.path.join(args.out, "SHA256SUMS.txt")
    with open(sums, "w", encoding="ascii", newline="\n") as f:
        for p in paths:
            f.write(f"{sha256(p)}  {os.path.basename(p)}\n")
    for p in paths + [sums]:
        print(f"{os.path.getsize(p):>9}  {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
