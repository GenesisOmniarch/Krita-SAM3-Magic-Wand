"""The stdio worker, run as a real child process with the mock engine."""

import filecmp
import io
import os
import subprocess
import sys

import numpy as np
import pytest

from sam3_wand_engine import wire

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_wire_copies_are_identical():
    a = os.path.join(ROOT, "engine", "sam3_wand_engine", "wire.py")
    b = os.path.join(ROOT, "krita", "sam3_magic_wand", "wire.py")
    assert filecmp.cmp(a, b, shallow=False), "krita/sam3_magic_wand/wire.py must be a copy of the engine's"


def test_frame_roundtrip_and_errors():
    buf = io.BytesIO()
    wire.write_frame(buf, {"id": 1, "method": "x", "params": {"t": "日本語"}}, b"\x00\x01\x02")
    wire.write_frame(buf, {"id": 2}, b"")
    buf.seek(0)
    assert wire.read_frame(buf) == ({"id": 1, "method": "x", "params": {"t": "日本語"}}, b"\x00\x01\x02")
    assert wire.read_frame(buf) == ({"id": 2}, b"")
    assert wire.read_frame(buf) is None
    assert wire.encode_frame({"id": 2}) == buf.getvalue()[-len(wire.encode_frame({"id": 2})):]
    with pytest.raises(wire.ProtocolError):
        wire.read_frame(io.BytesIO(buf.getvalue()[:7]))


def scene_rgba():
    img = np.full((120, 200, 4), 255, np.uint8)
    img[..., :3] = 128
    img[20:80, 20:80, :3] = (220, 40, 40)
    img[20:80, 120:180, :3] = (40, 70, 220)
    return img


class Proc:
    def __init__(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = os.path.join(ROOT, "engine")
        self.p = subprocess.Popen(
            [sys.executable, "-m", "sam3_wand_engine", "--stdio", "--engine", "mock", "--log-level", "WARNING"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        self.n = 0

    def call(self, method, params=None, payload=b""):
        self.n += 1
        wire.write_frame(self.p.stdin, {"id": self.n, "method": method, "params": params or {}}, payload)
        header, data = wire.read_frame(self.p.stdout)
        assert header["id"] == self.n
        return header, data


@pytest.fixture
def proc():
    pr = Proc()
    yield pr
    if pr.p.poll() is None:
        pr.p.kill()
    pr.p.wait(5)
    for f in (pr.p.stdin, pr.p.stdout, pr.p.stderr):
        f.close()


def test_worker_end_to_end(proc):
    h, _ = proc.call("wait_ready", {"timeout": 10})
    assert h["ok"] and h["result"]["status"] == "ok" and h["result"]["protocol"] == wire.PROTOCOL_VERSION
    img = scene_rgba()
    h, _ = proc.call("has_image", {"image_id": "img1"})
    assert h["result"]["present"] is False
    h, _ = proc.call("add_image", {"image_id": "img1", "width": 200, "height": 120, "channels": 4}, img.tobytes())
    assert h["ok"], h
    assert proc.call("has_image", {"image_id": "img1"})[0]["result"]["present"] is True
    assert proc.call("prepare", {"image_id": "img1"})[0]["ok"]

    req = {
        "image_id": "img1",
        "doc": "session",
        "object": {"id": 1, "type": "points", "points": [[50, 50, 1]]},
        "post": {"antialias": False},
        "output": {"mode": "full"},
    }
    h, data = proc.call("object_mask", req)
    r = h["result"]
    assert h["ok"] and not r["empty"]
    assert (r["x"], r["y"], r["width"], r["height"]) == (20, 20, 60, 60)
    m = np.frombuffer(data, np.uint8).reshape(r["height"], r["width"])
    assert (m == 255).all() and r["area"] == 3600 and r["bbox"] == [20, 20, 80, 80]

    # preview with edge plane
    req["output"] = {"mode": "preview", "max_side": 100, "edge": True}
    h, data = proc.call("object_mask", req)
    r = h["result"]
    assert r["scale"] == 0.5 and r["edge"] and len(data) == 2 * r["width"] * r["height"]

    # unknown image -> 404, bad request -> 400, unknown method -> 400
    assert proc.call("object_mask", dict(req, image_id="nope"))[0]["code"] == 404
    assert proc.call("object_mask", {"image_id": "img1"})[0]["code"] == 400
    assert proc.call("frobnicate")[0]["code"] == 400
    assert proc.call("add_image", {"width": 2, "height": 2, "channels": 4}, b"123")[0]["code"] == 400

    assert proc.call("shutdown")[0]["result"] == {"bye": True}
    assert proc.p.wait(10) == 0


def test_bgra_order_and_eof_exit(proc):
    img = scene_rgba()
    bgra = img[..., [2, 1, 0, 3]].copy()
    h, _ = proc.call("add_image", {"image_id": "b", "width": 200, "height": 120, "channels": 4, "order": "bgra"}, bgra.tobytes())
    assert h["ok"]
    # "red" (in RGB) must be found by the mock's colour names after the swap
    req = {"image_id": "b", "object": {"id": 1, "type": "concept", "text": "red", "min_score": 0.0}, "post": {"antialias": False}}
    h, _ = proc.call("object_mask", req)
    assert h["ok"] and h["result"]["bbox"] == [20, 20, 80, 80]
    proc.p.stdin.close()  # Krita quits -> worker exits by itself
    assert proc.p.wait(10) == 0
    assert proc.p.stdout.read() == b""  # nothing but frames on stdout
