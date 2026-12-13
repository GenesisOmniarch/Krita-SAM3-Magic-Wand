"""End-to-end: plug-in client <-> HTTP server <-> service (mock engine)."""

import os
import sys
import threading

import numpy as np
import pytest


from sam3wand import client as wclient  # noqa: E402
from sam3wand.document import SelectionDocument  # noqa: E402

from sam3_wand_server.app import serve  # noqa: E402
from sam3_wand_server.engines.mock import MockEngine  # noqa: E402
from sam3_wand_server.service import Service  # noqa: E402


@pytest.fixture
def server():
    engine = MockEngine()
    svc = Service(lambda: engine)
    httpd = serve(svc, "127.0.0.1", 0, token="secret")
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield url, svc, engine
    httpd.shutdown()
    httpd.server_close()
    svc.shutdown()


def rgba_scene(w=160, h=100):
    img = np.zeros((h, w, 4), np.uint8)
    img[..., :3] = 128
    img[..., 3] = 255
    img[20:60, 20:60, :3] = (220, 40, 40)
    img[20:60, 100:140, :3] = (40, 70, 220)
    img[80:, :, 3] = 0  # transparent strip
    return img


def test_auth_required(server):
    url, _, _ = server
    c = wclient.Sam3Client(url, token="wrong")
    with pytest.raises(wclient.ServerError) as ei:
        c.health()
    assert ei.value.status == 401


def test_roundtrip_upload_compose_reupload(server):
    url, svc, engine = server
    c = wclient.Sam3Client(url, token="secret")
    assert c.health()["status"] == "ok"
    img = rgba_scene()
    data = img.tobytes()
    iid = c.ensure_image(160, 100, 4, data)
    assert iid == wclient.image_id(160, 100, 4, data)
    assert svc.has_image(iid)
    assert c.ensure_image(160, 100, 4, data) == iid  # cached: no second upload

    doc = SelectionDocument()
    doc.add_point(40, 40)
    doc.new_points_object("add", (120, 40))
    doc.add_point(120, 40, 0)  # exclude the blue square again
    res = c.compose({"image_id": iid, "objects": doc.to_objects(), "output": {"mode": "full"}, "post": {"antialias": False}})
    mask = wclient.unpad_plane(res["selection"])
    assert len(mask) == 160 * 100
    m = np.frombuffer(mask, np.uint8).reshape(100, 160)
    assert m[40, 40] == 255 and m[40, 120] == 0

    # server forgets the image (restart / LRU): client re-uploads transparently
    svc.release(iid)
    assert not svc.has_image(iid)
    res = c.compose({"image_id": iid, "objects": doc.to_objects(), "output": {"mode": "preview", "max_side": 80}})
    assert res["width"] == 80 and res["selection"]["stride"] % 4 == 0
    # the model session is opened lazily: once for the first compose, once after re-upload
    assert len([x for x in engine.calls if x[0] == "open"]) == 2

    # transparent pixels are composited over grey before segmentation
    rgb = svc._images[iid].rgb
    assert tuple(rgb[90, 5]) == (128, 128, 128)


def test_bad_requests(server):
    url, _, _ = server
    c = wclient.Sam3Client(url, token="secret")
    with pytest.raises(wclient.ServerError) as ei:
        c.compose({"image_id": "f" * 40, "objects": []})
    assert ei.value.status == 404
    status, payload = c._request("POST", "/v1/images", b"123", {"X-Image-Width": "2", "X-Image-Height": "2"})
    assert status == 400 and "bytes" in payload["error"]


def test_unreachable_server_message(tmp_path, monkeypatch):
    monkeypatch.setenv("SAM3_WAND_CONFIG", str(tmp_path / "cfg.json"))
    c = wclient.Sam3Client("http://127.0.0.1:9", timeout=2)
    with pytest.raises(wclient.ServerUnavailable) as ei:
        c.ensure_server({"server_command": None})
    assert "server_command" in str(ei.value)


def test_autostart_server(tmp_path, monkeypatch):
    """The client starts the configured server command and waits for it."""
    import socket

    monkeypatch.setenv("SAM3_WAND_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "server"))
    cfg = {
        "server_command": [sys.executable, "-m", "sam3_wand_server", "--engine", "mock", "--port", str(port)],
        "server_cwd": server_dir,
        "startup_timeout": 30,
    }
    c = wclient.Sam3Client(f"http://127.0.0.1:{port}")
    try:
        h = c.ensure_server(cfg)
        assert h["status"] == "ok"
    finally:
        import signal
        import subprocess

        subprocess.run(["pkill", "-f", f"--port {port}"], check=False)
        del signal


def test_config_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("SAM3_WAND_CONFIG", str(tmp_path / "c" / "config.json"))
    monkeypatch.delenv("SAM3_WAND_SERVER", raising=False)
    cfg = wclient.load_config()
    assert cfg["server_url"] == wclient.DEFAULT_URL
    cfg["server_url"] = "http://10.0.0.2:7865"
    wclient.save_config(cfg)
    assert wclient.load_config()["server_url"] == "http://10.0.0.2:7865"
    monkeypatch.setenv("SAM3_WAND_SERVER", "http://x:1")
    assert wclient.load_config()["server_url"] == "http://x:1"
