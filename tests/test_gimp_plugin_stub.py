"""Load the real GIMP plug-in script against a stubbed ``gi.repository``.

GIMP itself is not available in CI, so ``Gimp``/``Gegl``/``GLib`` are faked
just enough to register the procedures and run the non-interactive ones
end-to-end against a mock-engine server.  This exercises argument
registration, coordinate conversion between image and layer space, pixel
reading and mask writing (including layers that stick out of the canvas).
"""

import importlib.util
import json
import os
import sys
import threading
import types

import numpy as np
import pytest

from sam3_wand_server.app import serve
from sam3_wand_server.engines.mock import MockEngine
from sam3_wand_server.service import Service

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "plugin", "sam3-magic-wand", "sam3-magic-wand.py")


# ---------------------------------------------------------------- fakes


class Enum:
    def __init__(self, *names):
        for i, n in enumerate(names):
            setattr(self, n, 1 << i)


class Rect:
    def __init__(self, x, y, w, h):
        self.x, self.y, self.w, self.h = x, y, w, h


class FakeBuffer:
    def __init__(self, arr):
        self.arr = arr  # (h, w, c) uint8

    def get(self, r, scale, fmt, abyss):
        assert fmt == "R'G'B'A u8" and scale == 1.0
        return self.arr[r.y : r.y + r.h, r.x : r.x + r.w].tobytes()

    def set(self, r, fmt, data):
        assert fmt == "Y u8"
        assert 0 <= r.x and 0 <= r.y and r.x + r.w <= self.arr.shape[1] and r.y + r.h <= self.arr.shape[0]
        self.arr[r.y : r.y + r.h, r.x : r.x + r.w, 0] = np.frombuffer(data, np.uint8).reshape(r.h, r.w)

    def flush(self):
        pass


class FakeLayer:
    def __init__(self, rgba, ox=0, oy=0):
        self.rgba, self.ox, self.oy = rgba, ox, oy
        self.deleted = False

    def get_width(self):
        return self.rgba.shape[1]

    def get_height(self):
        return self.rgba.shape[0]

    def get_buffer(self):
        return FakeBuffer(self.rgba)

    def get_offsets(self):
        return (True, self.ox, self.oy)

    def delete(self):
        self.deleted = True


class FakeChannel:
    def __init__(self, image, name, w, h, opacity, color):
        self.arr = np.full((h, w, 1), 77, np.uint8)  # garbage: must be cleared
        self.visible = True

    def get_buffer(self):
        return FakeBuffer(self.arr)

    def update(self, *a):
        pass

    def set_visible(self, v):
        self.visible = v


class FakePath:
    def __init__(self, strokes):
        self.strokes = strokes

    def get_strokes(self):
        return list(range(len(self.strokes)))

    def stroke_get_points(self, sid):
        ctrl = []
        for x, y in self.strokes[sid]:
            ctrl += [x - 3, y - 3, x, y, x + 3, y + 3]
        return ("BEZIER", ctrl, False)


class FakeImage:
    def __init__(self, composite, layer, selection=None, paths=()):
        self.composite = composite
        self.layer = layer
        self.sel_bounds = selection
        self.paths = list(paths)
        self.channels = []
        self.selected = None
        self.undo_depth = 0

    def get_width(self):
        return self.composite.shape[1]

    def get_height(self):
        return self.composite.shape[0]

    def get_name(self):
        return "scene.xcf"

    def get_selected_drawables(self):
        return [self.layer]

    def get_selected_paths(self):
        return self.paths

    def insert_channel(self, ch, parent, pos):
        self.channels.append(ch)

    def remove_channel(self, ch):
        self.channels.remove(ch)

    def select_item(self, op, ch):
        self.selected = (op, ch.arr[..., 0].copy())

    def undo_group_start(self):
        self.undo_depth += 1

    def undo_group_end(self):
        self.undo_depth -= 1


class Procedure:
    def __init__(self, plugin, name, kind, run, data):
        self.name, self.run = name, run
        self.args, self.menu = {}, []

    def __getattr__(self, attr):
        if attr.startswith("add_") and attr.endswith("_argument"):
            def add(name, *rest):
                self.args[name] = rest
            return add
        if attr == "add_menu_path":
            return self.menu.append
        return lambda *a, **k: None

    def new_return_values(self, status, err):
        return status, getattr(err, "message", None)


class Config:
    def __init__(self, **kw):
        self.kw = kw

    def get_property(self, k):
        return self.kw[k]


class GError(Exception):
    def __init__(self, message=None):
        self.message = message

    @staticmethod
    def new_literal(quark, msg, code):
        return GError(msg)


def make_fake_gi(image_holder):
    Gimp = types.SimpleNamespace()

    class PlugIn:
        __gtype__ = None

    Gimp.PlugIn = PlugIn
    Gimp.main = lambda *a: None
    Gimp.ProcedureSensitivityMask = Enum("DRAWABLE", "DRAWABLES", "NO_DRAWABLES")
    Gimp.PDBProcType = Enum("PLUGIN")
    Gimp.PDBStatusType = types.SimpleNamespace(SUCCESS="SUCCESS", CANCEL="CANCEL", EXECUTION_ERROR="EXECUTION_ERROR", CALLING_ERROR="CALLING_ERROR")
    Gimp.RunMode = types.SimpleNamespace(INTERACTIVE="I", NONINTERACTIVE="N")
    Gimp.ImageProcedure = types.SimpleNamespace(new=Procedure)
    Gimp.ChannelOps = types.SimpleNamespace(REPLACE="REPLACE", ADD="ADD", SUBTRACT="SUBTRACT", INTERSECT="INTERSECT")

    class Choice:
        def __init__(self):
            self.items = []

        @staticmethod
        def new():
            return Choice()

        def add(self, nick, i, label, help_):
            self.items.append(nick)

    Gimp.Choice = Choice
    for fn in ("progress_init", "progress_set_text", "progress_pulse", "progress_update", "progress_end", "displays_flush"):
        setattr(Gimp, fn, lambda *a: None)
    Gimp.Selection = types.SimpleNamespace(
        bounds=lambda img: (True,) + ((True,) + tuple(img.sel_bounds) if img.sel_bounds else (False, 0, 0, 0, 0))
    )
    Gimp.Layer = types.SimpleNamespace(new_from_visible=lambda img, dst, name: FakeLayer(img.composite.copy()))
    Gimp.Channel = types.SimpleNamespace(new=FakeChannel)

    Gegl = types.SimpleNamespace(
        Rectangle=types.SimpleNamespace(new=Rect),
        AbyssPolicy=types.SimpleNamespace(CLAMP=0),
        Color=types.SimpleNamespace(new=lambda name: name),
    )
    GLib = types.SimpleNamespace(Error=GError, quark_from_string=lambda s: 1)
    GObject = types.SimpleNamespace(ParamFlags=types.SimpleNamespace(READWRITE=3))
    repo = types.ModuleType("gi.repository")
    repo.Gimp, repo.Gegl, repo.GLib, repo.GObject = Gimp, Gegl, GLib, GObject
    repo.GimpUi = types.SimpleNamespace()
    repo.Gtk = types.SimpleNamespace()
    gi = types.ModuleType("gi")
    gi.require_version = lambda *a: None
    gi.require_foreign = lambda *a: None
    gi.repository = repo
    return gi, repo


# ---------------------------------------------------------------- fixtures


def scene():
    img = np.zeros((120, 200, 4), np.uint8)
    img[..., :3] = 128
    img[..., 3] = 255
    img[20:80, 20:80, :3] = (220, 40, 40)  # red square
    img[20:80, 120:180, :3] = (40, 70, 220)  # blue square
    img[95:110, 95:110, :3] = (220, 40, 40)  # small red square
    return img


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    svc = Service(lambda: MockEngine())
    httpd = serve(svc, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"server_url": f"http://127.0.0.1:{httpd.server_address[1]}"}))
    monkeypatch.setenv("SAM3_WAND_CONFIG", str(cfg))
    monkeypatch.delenv("SAM3_WAND_SERVER", raising=False)

    gi, repo = make_fake_gi(None)
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repo)
    for m in [m for m in sys.modules if m.startswith("sam3wand.gimp_host")]:
        monkeypatch.delitem(sys.modules, m)
    spec = importlib.util.spec_from_file_location("sam3_magic_wand_plugin", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    yield mod, mod.Sam3MagicWand()
    httpd.shutdown()
    httpd.server_close()
    svc.shutdown()


# ---------------------------------------------------------------- tests


def test_registration(plugin):
    mod, p = plugin
    names = p.do_query_procedures()
    assert len(names) == 4
    procs = {n: p.do_create_procedure(n) for n in names}
    assert all(pr.menu == ["<Image>/Select/SAM3"] for pr in procs.values())
    assert set(procs[mod.PROC_TEXT].args) == {"text", "min-score", "operation", "sample-merged"}
    assert set(procs[mod.PROC_REFINE].args) == {"operation", "sample-merged"}
    assert p.do_create_procedure("nope") is None


def test_refine_selection_with_offset_layer(plugin):
    mod, p = plugin
    comp = scene()
    # the active layer is shifted left/down and sticks out of the canvas
    layer = FakeLayer(comp[0:110, 0:190].copy(), ox=-10, oy=10)
    img = FakeImage(comp, layer, selection=(10, 25, 50, 85))  # image coords
    proc = p.do_create_procedure(mod.PROC_REFINE)
    status, err = proc.run(proc, "N", img, [layer], Config(**{"operation": "replace", "sample-merged": False}), None)
    assert status == "SUCCESS", err
    op, sel = img.selected
    assert op == "REPLACE" and sel.shape == (120, 200)
    # red square of the *layer* (layer px 20..80) lands at image x 10..70, y 30..90,
    # clipped to the box (box centre is inside the red square)
    assert sel[50, 30] == 255 and sel[50, 5] == 0
    assert sel[95, 30] == 0  # below the box
    assert (sel[:, 70:] == 0).all() and (sel[:10] == 0).all()  # outside layer region cleared
    assert img.channels == [] and img.undo_depth == 0


def test_select_by_description_sample_merged_and_save(plugin):
    mod, p = plugin
    comp = scene()
    img = FakeImage(comp, FakeLayer(comp.copy()))
    proc = p.do_create_procedure(mod.PROC_TEXT)
    cfg = Config(**{"text": "red", "min-score": 0.0, "operation": "add", "sample-merged": True})
    status, err = proc.run(proc, "N", img, [img.layer], cfg, None)
    assert status == "SUCCESS", err
    op, sel = img.selected
    assert op == "ADD"
    assert sel[50, 50] == 255 and sel[100, 100] == 255 and sel[50, 150] == 0
    status, err = proc.run(proc, "N", img, [img.layer], Config(**{"text": " ", "min-score": 0.5, "operation": "add", "sample-merged": True}), None)
    assert status == "EXECUTION_ERROR"


def test_path_points_and_errors(plugin):
    mod, p = plugin
    comp = scene()
    path = FakePath([[(50, 50), (150, 50)], [(150, 50)]])  # 2nd stroke excludes blue
    img = FakeImage(comp, FakeLayer(comp.copy()), paths=[path])
    proc = p.do_create_procedure(mod.PROC_PATH)
    cfg = Config(**{"operation": "replace", "sample-merged": True})
    status, err = proc.run(proc, "N", img, [img.layer], cfg, None)
    assert status == "SUCCESS", err
    sel = img.selected[1]
    assert sel[50, 50] == 255 and sel[50, 150] == 0

    img2 = FakeImage(comp, FakeLayer(comp.copy()))
    status, err = proc.run(proc, "N", img2, [img2.layer], cfg, None)
    assert status == "EXECUTION_ERROR" and err

    proc = p.do_create_procedure(mod.PROC_REFINE)
    status, err = proc.run(proc, "N", img2, [img2.layer], cfg, None)
    assert status == "EXECUTION_ERROR"


def test_wand_requires_interactive(plugin):
    mod, p = plugin
    proc = p.do_create_procedure(mod.PROC_WAND)
    comp = scene()
    img = FakeImage(comp, FakeLayer(comp))
    status, _ = proc.run(proc, "N", img, [], Config(), None)
    assert status == "EXECUTION_ERROR"
