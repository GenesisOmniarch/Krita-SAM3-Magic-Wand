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
