"""The release archives: layout Krita's plug-in importer accepts, versions."""

import configparser
import os
import runpy
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build(tmp_path):
    mod = runpy.run_path(os.path.join(ROOT, "scripts", "build_release.py"))
    assert mod["main"](["--out", str(tmp_path)]) == 0
    return mod["version"]()


def test_plugin_zip_matches_krita_importer(tmp_path):
    ver = build(tmp_path)
    with zipfile.ZipFile(tmp_path / f"SAM3MagicWand-{ver}-krita-plugin.zip") as z:
        names = z.namelist()
        # Krita's importer: a *.desktop whose X-KDE-Library names a directory
        # entry "<name>/" that contains "<name>/__init__.py"
        desktops = [n for n in names if n.endswith(".desktop")]
        assert desktops == ["sam3_magic_wand.desktop"]
        cfg = configparser.ConfigParser()
        cfg.read_string(z.read(desktops[0]).decode("utf-8"))
        lib = cfg["Desktop Entry"]["X-KDE-Library"]
        assert cfg["Desktop Entry"]["Name"]
        assert f"{lib}/" in names and f"{lib}/__init__.py" in names
        assert f"{lib}/Manual.html" in names and f"{lib}/wire.py" in names
        assert not [n for n in names if "__pycache__" in n or n.endswith(".pyc")]
        assert all(n == desktops[0] or n.startswith(f"{lib}/") for n in names)
        assert z.testzip() is None


def test_bundle_contains_everything_to_install(tmp_path):
    ver = build(tmp_path)
    top = f"SAM3MagicWand-{ver}"
    with zipfile.ZipFile(tmp_path / f"{top}.zip") as z:
        names = set(z.namelist())
    for need in ("README.md", "LICENSE", "install_windows.bat", "scripts/setup_windows.ps1", "scripts/setup_linux.sh",
                 "scripts/sam3-constraints.txt",
                 "engine/pyproject.toml", "engine/sam3_wand_engine/__main__.py", "krita/sam3_magic_wand.desktop",
                 "krita/sam3_magic_wand/__init__.py", "docs/protocol.md"):
        assert f"{top}/{need}" in names, need
    assert not [n for n in names if "/tests/" in n or "__pycache__" in n]
    sums = (tmp_path / "SHA256SUMS.txt").read_text().split()
    assert f"{top}.zip" in sums and f"{top}-krita-plugin.zip" in sums


def test_build_is_reproducible(tmp_path):
    build(tmp_path / "a")
    build(tmp_path / "b")
    assert (tmp_path / "a" / "SHA256SUMS.txt").read_text() == (tmp_path / "b" / "SHA256SUMS.txt").read_text()


def test_bat_uses_crlf():
    with open(os.path.join(ROOT, "scripts", "install_windows.bat"), "rb") as f:
        data = f.read()
    assert b"\r\n" in data and data.count(b"\n") == data.count(b"\r\n") and data.isascii()


def test_imported_plugin_runs_new_worker_in_existing_environment(tmp_path):
    """Exercise the ZIP's default worker path without installing a wheel."""
    import importlib.util
    import io
    import subprocess
    import sys
    import venv
    from pathlib import Path

    from sam3_magic_wand import wire

    version = build(tmp_path)
    root = tmp_path / "既存の Krita" / "pykrita"
    with zipfile.ZipFile(tmp_path / f"SAM3MagicWand-{version}-krita-plugin.zip") as z:
        assert not any(n.endswith((".bat", ".pt", ".ps1", ".whl")) for n in z.namelist())
        z.extractall(root)
    plugin = root / "sam3_magic_wand"
    spec = importlib.util.spec_from_file_location("imported_config", plugin / "config.py")
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    assert config.clean_environment("custom")["PYTHONPATH"] == "custom"
    assert (plugin / "_engine/sam3_wand_engine/engines/sam31.py").is_file()

    # A stale site-packages installation must neither run nor be overwritten.
    envdir = tmp_path / "venv"
    venv.EnvBuilder(system_site_packages=True, with_pip=False).create(envdir)
    python = envdir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    site = subprocess.check_output([str(python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                                   text=True).strip()
    old = Path(site) / "sam3_wand_engine" / "__init__.py"
    old.parent.mkdir(parents=True)
    marker = 'raise RuntimeError("old engine")'
    old.write_text(marker)
    requests = [
        ("wait_ready", {}, b""),
        ("add_image", {"image_id": "img", "width": 8, "height": 8, "channels": 4}, b"\xff" * 256),
        ("object_mask", {"image_id": "img", "object": {"id": 1, "type": "color", "points": [[2, 2, 1]]},
                         "post": {"antialias": False}}, b""),
        ("shutdown", {}, b""),
    ]
    frames = b"".join(wire.encode_frame({"id": i, "method": m, "params": p}, data)
                      for i, (m, p, data) in enumerate(requests, 1))
    result = subprocess.run([str(python), "-u", "-m", "sam3_wand_engine", "--stdio", "--engine", "mock"],
                            env=config.clean_environment(), cwd=tmp_path, input=frames,
                            capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    stream = io.BytesIO(result.stdout)
    replies = [wire.read_frame(stream) for _ in requests]
    assert all(h["ok"] for h, _ in replies), replies
    assert replies[0][0]["result"]["version"] == version
    assert replies[2][1] == b"\xff" * 64
    assert old.read_text() == marker
