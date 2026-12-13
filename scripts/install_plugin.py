#!/usr/bin/env python3
"""Install the GIMP plug-in and write its configuration.

    python scripts/install_plugin.py                       # copy plug-in only
    python scripts/install_plugin.py --server-python .venv/bin/python \
        --checkpoint models/sam3.1_multiplex.pt           # + auto-start config

Options:
    --gimp-dir DIR      GIMP profile directory (default: newest GIMP 3.x found)
    --link              symlink instead of copying (for development)
    --server-url URL    server address written to the config
    --uninstall         remove the plug-in
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import stat
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_SRC = os.path.join(ROOT, "plugin", "sam3-magic-wand")
PLUGIN_NAME = "sam3-magic-wand"


def gimp_profile_candidates() -> list[str]:
    home = os.path.expanduser("~")
    bases = []
    if sys.platform.startswith("win"):
        bases.append(os.path.join(os.environ.get("APPDATA", home), "GIMP"))
    elif sys.platform == "darwin":
        bases.append(os.path.join(home, "Library", "Application Support", "GIMP"))
    else:
        bases.append(os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config")), "GIMP"))
        bases.append(os.path.join(home, ".var", "app", "org.gimp.GIMP", "config", "GIMP"))  # Flatpak
        bases.append(os.path.join(home, "snap", "gimp", "current", ".config", "GIMP"))
    found = []
    for b in bases:
        for d in glob.glob(os.path.join(b, "3.*")):
            if os.path.isdir(d) and re.search(r"3\.\d+$", d):
                found.append(d)
    found.sort(key=lambda d: [int(x) for x in re.findall(r"\d+", os.path.basename(d))], reverse=True)
    return found


def default_profile() -> str:
    found = gimp_profile_candidates()
    if found:
        return found[0]
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        return os.path.join(os.environ.get("APPDATA", home), "GIMP", "3.0")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support", "GIMP", "3.0")
    return os.path.join(home, ".config", "GIMP", "3.0")


def config_path() -> str:
    sys.path.insert(0, PLUGIN_SRC)
    from sam3wand.client import config_path as cp  # noqa: E402

    return cp()


def install(args) -> None:
    profile = args.gimp_dir or default_profile()
    dest_root = os.path.join(profile, "plug-ins")
    dest = os.path.join(dest_root, PLUGIN_NAME)
    os.makedirs(dest_root, exist_ok=True)
    if os.path.islink(dest) or os.path.isfile(dest):
        os.unlink(dest)
    elif os.path.isdir(dest):
        shutil.rmtree(dest)
    if args.uninstall:
        print(f"removed {dest}")
        return
    if args.link:
        os.symlink(PLUGIN_SRC, dest, target_is_directory=True)
    else:
        shutil.copytree(PLUGIN_SRC, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    script = os.path.join(dest, PLUGIN_NAME + ".py")
    os.chmod(script, os.stat(script).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"plug-in installed: {dest}")

    path = config_path()
    cfg = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    changed = False
    if args.server_url:
        cfg["server_url"] = args.server_url
        changed = True
    if args.server_python:
        py = os.path.abspath(args.server_python)
        cmd = [py, "-m", "sam3_wand_server"]
        if args.checkpoint:
            cmd += ["--checkpoint", os.path.abspath(args.checkpoint)]
        if args.server_url:
            m = re.search(r":(\d+)", args.server_url.split("//", 1)[-1])
            if m:
                cmd += ["--port", m.group(1)]
        cfg["server_command"] = cmd
        cfg["server_cwd"] = os.path.join(ROOT, "server")
        changed = True
    if changed or not os.path.isfile(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
        print(f"config written: {path}")
    if "org.gimp.GIMP" in profile and cfg.get("server_command"):
        print(
            "note: Flatpak GIMP cannot start programs outside its sandbox; start the server "
            "yourself (scripts/start_server.sh) before using the plug-in."
        )
    print("restart GIMP, then use Select ▸ SAM3 ▸ SAM3 Magic Wand…")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gimp-dir")
    ap.add_argument("--link", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--server-python", help="python of the server environment (enables auto-start)")
    ap.add_argument("--checkpoint", help="path to sam3.1_multiplex.pt")
    ap.add_argument("--server-url")
    ap.add_argument("--list", action="store_true", help="list detected GIMP profiles")
    args = ap.parse_args()
    if args.list:
        for d in gimp_profile_candidates():
            print(d)
        return 0
    install(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
