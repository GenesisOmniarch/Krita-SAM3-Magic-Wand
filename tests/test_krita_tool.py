"""End-to-end test of the Krita plug-in with real Qt events.

Krita itself is replaced by ``fake_krita`` (same API names as libkis); the
engine is the real ``python -m sam3_wand_engine --stdio`` child process with
the colour-based mock model.  Events go through ``QApplication.notify`` just
like Krita's, so the application-wide event filter is exercised for real.
"""

import logging
import os
import sys
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PyQt5.QtWidgets")
from PyQt5 import QtCore, QtGui  # noqa: E402

import fake_krita  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
Qt = QtCore.Qt


def scene():
    img = np.zeros((120, 200, 4), np.uint8)
    img[..., :3] = 128
    img[..., 3] = 255
    img[20:80, 20:80, :3] = (220, 40, 40)  # red square
    img[20:80, 120:180, :3] = (40, 70, 220)  # blue square
    img[95:110, 95:110, :3] = (220, 40, 40)  # small red square
    return img


@pytest.fixture(scope="module")
def app():
    a = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])
    yield a


def wait(cond, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.003)
    raise AssertionError("timed out")


class Rig:
    def __init__(self, app, tmp_path, **cfg):
        os.environ["XDG_DATA_HOME"] = str(tmp_path)
        fake_krita.install()
        fake_krita.Krita._inst = None
        self.krita = fake_krita.Krita.instance()
        self.doc = fake_krita.Document(scene())
        self.view = fake_krita.View(self.doc)
        self.window = fake_krita.Window(self.view)
        self.krita.window = self.window
        self.canvas = self.window.canvas
        app.processEvents()

        from sam3_magic_wand.backend import EngineClient
        from sam3_magic_wand.config import Config, _MemoryStore
        from sam3_magic_wand.tool import MagicWandTool

        self.config = Config(_MemoryStore())
        self.config.set("python", sys.executable)
        self.config.set("engine_path", os.path.join(ROOT, "engine"))
        self.config.set("engine", "mock")
        for k, v in cfg.items():
            self.config.set(k, v)
        self.tool = MagicWandTool(self.config, EngineClient(self.config), krita=self.krita)

    # widget position of image pixel (x, y): image * 2 + (10, 20) in fake_krita.View
    @staticmethod
    def wpos(x, y):
        return QtCore.QPointF(x * 2 + 10, y * 2 + 20)

    def mouse(self, etype, x, y, button=Qt.LeftButton, buttons=None, mods=Qt.NoModifier):
        if buttons is None:
            buttons = button if etype != QtCore.QEvent.MouseButtonRelease else Qt.NoButton
        ev = QtGui.QMouseEvent(etype, self.wpos(x, y), button, buttons, mods)
        QtWidgets.QApplication.sendEvent(self.canvas, ev)
        return ev

    def click(self, x, y, button=Qt.LeftButton, mods=Qt.NoModifier):
        self.mouse(QtCore.QEvent.MouseButtonPress, x, y, button, mods=mods)
        self.mouse(QtCore.QEvent.MouseButtonRelease, x, y, button, mods=mods)
        self.settle()

    def drag(self, x0, y0, x1, y1, mods=Qt.NoModifier):
        self.mouse(QtCore.QEvent.MouseButtonPress, x0, y0, mods=mods)
        for i in range(1, 6):
            t = i / 5.0
            self.mouse(QtCore.QEvent.MouseMove, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, Qt.NoButton, Qt.LeftButton, mods)
        self.mouse(QtCore.QEvent.MouseButtonRelease, x1, y1, mods=mods)
        self.settle()

    def key(self, key, mods=Qt.NoModifier):
        ov = QtGui.QKeyEvent(QtCore.QEvent.ShortcutOverride, key, mods)
        QtWidgets.QApplication.sendEvent(self.canvas, ov)
        accepted = ov.isAccepted()
        QtWidgets.QApplication.sendEvent(self.canvas, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, key, mods))
        QtWidgets.QApplication.sendEvent(self.canvas, QtGui.QKeyEvent(QtCore.QEvent.KeyRelease, key, mods))
        self.settle()
        return accepted

    def settle(self):
        c = self.tool.client

        def idle():
            s = self.tool.session
            return c._inflight is None and not c._pending and (s is None or not s.requested)

        wait(idle)
        for _ in range(5):
            QtWidgets.QApplication.processEvents()

    def sel(self):
        s = self.doc.selection()
        return None if s is None else s.a >= 128

    def close(self):
        self.tool.shutdown()
        self.window.main.close()


@pytest.fixture
def rig(app, tmp_path):
    r = Rig(app, tmp_path)
    yield r
    r.close()


def start(rig):
    rig.tool.set_active(True)
    wait(lambda: rig.tool.client.state == "ready")
    rig.settle()


def test_click_modifiers_refine_undo_cancel(rig):
    start(rig)
    assert rig.tool.active
    assert "KisToolSelectContiguous" not in rig.krita.triggered
    assert rig.tool.overlay is not None and rig.tool.overlay.parentWidget() is rig.canvas

    rig.click(50, 50)  # plain click: the red square
    m = rig.sel()
    assert m is not None and m[50, 50] and m[20, 20] and m[79, 79] and not m[50, 150] and not m[5, 5]
    assert QtCore.QEvent.MouseButtonPress not in rig.canvas.received  # Krita's tool never saw it

    rig.click(150, 50, mods=Qt.ShiftModifier)  # add the blue square
    m = rig.sel()
    assert m[50, 50] and m[50, 150]
    assert len(rig.tool.session.doc.objects) == 2

    rig.click(150, 50, button=Qt.RightButton)  # exclude: refines the blue object
    m = rig.sel()
    assert m[50, 50] and not m[50, 150]
    assert len(rig.tool.session.doc.objects) == 2

    assert rig.key(Qt.Key_Z, Qt.ControlModifier)  # undo inside the session (Krita's Ctrl+Z is held back)
    assert rig.sel()[50, 150]
    assert rig.key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)  # redo
    assert not rig.sel()[50, 150]

    rig.key(Qt.Key_BracketRight)  # sensitivity of the current object
    assert rig.tool.session.doc.active["sensitivity"] == pytest.approx(0.1)

    assert rig.key(Qt.Key_Escape)  # back to the selection before the session (none)
    assert rig.tool.session is None and rig.doc.selection() is None
    # no session: Escape belongs to Krita again
    assert not rig.key(Qt.Key_Escape)


def test_plain_click_replaces_and_alt_subtracts(rig):
    start(rig)
    rig.click(50, 50)
    rig.key(Qt.Key_Return)  # finish
    assert rig.tool.session is None and rig.sel()[50, 50]
    rig.click(150, 50)  # plain click = new selection (replace)
    m = rig.sel()
    assert m[50, 150] and not m[50, 50]
    rig.key(Qt.Key_Return)
    rig.click(150, 50, mods=Qt.ShiftModifier)  # no session: add to the existing selection
    rig.click(50, 50, mods=Qt.ShiftModifier)
    m = rig.sel()
    assert m[50, 150] and m[50, 50]
    rig.key(Qt.Key_Return)
    rig.click(50, 50, mods=Qt.AltModifier)  # subtract from the existing selection
    m = rig.sel()
    assert m[50, 150] and not m[50, 50]
    rig.click(150, 50, mods=Qt.AltModifier)  # subtract everything
    # (only faint antialiasing residue may remain, as with Krita's own tools)
    assert rig.doc.selection() is None or not rig.sel().any()


def test_box_drag_and_navigation_passthrough(rig):
    start(rig)
    rig.drag(10, 10, 60, 90)  # box over the left part of the red square
    m = rig.sel()
    assert m[50, 30] and not m[50, 70] and not m[50, 150]
    # middle button (pan) and wheel are left to Krita
    rig.canvas.received.clear()
    rig.mouse(QtCore.QEvent.MouseButtonPress, 100, 60, Qt.MiddleButton)
    rig.mouse(QtCore.QEvent.MouseButtonRelease, 100, 60, Qt.MiddleButton)
    assert QtCore.QEvent.MouseButtonPress in rig.canvas.received
    # Space held = Krita's pan: the click is not taken
    rig.canvas.received.clear()
    QtWidgets.QApplication.sendEvent(rig.canvas, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier))
    rig.mouse(QtCore.QEvent.MouseButtonPress, 100, 60)
    rig.mouse(QtCore.QEvent.MouseButtonRelease, 100, 60)
    QtWidgets.QApplication.sendEvent(rig.canvas, QtGui.QKeyEvent(QtCore.QEvent.KeyRelease, Qt.Key_Space, Qt.NoModifier))
    assert QtCore.QEvent.MouseButtonPress in rig.canvas.received
    # another Krita shortcut with Ctrl (e.g. deselect) ends the session
    assert rig.tool.session is not None
    assert not rig.key(Qt.Key_A, Qt.ControlModifier | Qt.ShiftModifier)
    assert rig.tool.session is None


def test_hover_preview_and_overlay_paint(rig):
    start(rig)
    rig.mouse(QtCore.QEvent.MouseMove, 150, 50, Qt.NoButton, Qt.NoButton)
    wait(lambda: rig.tool._hover is not None)
    h = rig.tool.hover_view()
    # the blue square (120..180): the preview has the selection's smoothed edge
    assert h is not None and h["x"] == pytest.approx(119, abs=2) and h["w"] == pytest.approx(62, abs=3)
    rig.click(50, 50)
    rig.mouse(QtCore.QEvent.MouseMove, 150, 50, Qt.NoButton, Qt.NoButton, Qt.ShiftModifier)
    rig.tool._flash("hello", "info")
    img = rig.tool.overlay.grab()  # runs paintEvent with hover, markers and bubble
    assert not img.isNull()
    rig.mouse(QtCore.QEvent.MouseButtonPress, 10, 10)
    rig.mouse(QtCore.QEvent.MouseMove, 40, 40, Qt.NoButton, Qt.LeftButton)
    assert rig.tool.drag_view() is not None
    assert not rig.tool.overlay.grab().isNull()
    rig.mouse(QtCore.QEvent.MouseButtonRelease, 40, 40)
    rig.settle()


def preview_plane(rig):
    """The shown preview as a full-size plane of selection values."""
    h = rig.tool._hover
    assert h is not None
    out = np.zeros(fake_krita.Selection.shape, np.uint8)
    r = h["result"]
    if not r.get("empty"):
        w, hh = r["width"], r["height"]
        out[r["y"]: r["y"] + hh, r["x"]: r["x"] + w] = np.frombuffer(h["payload"][: w * hh], np.uint8).reshape(hh, w)
    return out


def hover_until_shown(rig, x, y, mods=Qt.NoModifier):
    rig.tool._hover = None
    rig.mouse(QtCore.QEvent.MouseMove, x, y, Qt.NoButton, Qt.NoButton, mods)
    wait(lambda: rig.tool._hover is not None)
    rig.settle()


@pytest.mark.parametrize("mode", ["object", "similar", "color", "boundary"])
def test_preview_is_exactly_the_selection(rig, mode, caplog):
    rig.config.set("mode", mode)
    rig.config.set("grow", 1.5)  # post-processing must match too
    start(rig)
    hover_until_shown(rig, 50, 50)
    shown = preview_plane(rig)
    assert shown[50, 50] > 0
    with caplog.at_level(logging.INFO, logger="sam3_magic_wand.tool"):
        rig.click(51, 50)  # a hand never clicks exactly where the preview was made
    assert "taken from the preview" in caplog.text
    np.testing.assert_array_equal(rig.doc.selection().a, shown)
    # Shift: the preview of the next object is what gets added
    before = rig.doc.selection().a.copy()
    hover_until_shown(rig, 150, 50, Qt.ShiftModifier)
    shown = preview_plane(rig)
    assert shown[50, 150] > 0
    rig.click(150, 50, mods=Qt.ShiftModifier)
    np.testing.assert_array_equal(rig.doc.selection().a, np.maximum(before, shown))


@pytest.mark.parametrize("mode", ["object", "similar"])
def test_refine_preview_is_exactly_the_selection(rig, mode):
    rig.config.set("mode", mode)
    start(rig)
    rig.click(50, 50)
    hover_until_shown(rig, 150, 50, Qt.ControlModifier)  # Ctrl: add to the clicked object
    shown = preview_plane(rig)
    assert shown[50, 150] > 0 and shown[50, 50] > 0  # the whole refined object
    rig.click(150, 50, mods=Qt.ControlModifier)
    assert len(rig.tool.session.doc.objects) == 1
    np.testing.assert_array_equal(rig.doc.selection().a, shown)


def test_box_preview_is_exactly_the_selection(rig):
    start(rig)
    rig.mouse(QtCore.QEvent.MouseButtonPress, 10, 10)
    for i in range(1, 6):
        rig.mouse(QtCore.QEvent.MouseMove, 10 + 80 * i / 5, 10 + 80 * i / 5, Qt.NoButton, Qt.LeftButton)
    wait(lambda: rig.tool._hover is not None and rig.tool._hover["kind"] == "box")
    rig.settle()
    shown = preview_plane(rig)
    rig.mouse(QtCore.QEvent.MouseButtonRelease, 90, 90)
    rig.settle()
    np.testing.assert_array_equal(rig.doc.selection().a, shown)


@pytest.mark.parametrize("mode", ["color", "boundary"])
def test_colour_wands_show_no_prompt_points(rig, mode):
    rig.config.set("mode", mode)
    start(rig)
    rig.click(50, 50)
    assert rig.sel()[50, 50]
    calls = []
    rig.tool.overlay._marker = lambda *a, **k: calls.append(a)
    rig.tool.overlay.grab()
    assert calls == []
    rig.config.set("mode", "object")
    rig.click(150, 50)
    rig.tool.overlay.grab()
    assert calls and all(c[1] == calls[0][1] for c in calls)  # SAM3's prompt point only


def test_text_and_similar_mode(rig):
    start(rig)
    rig.tool.select_by_text("blue", "replace")
    rig.settle()
    m = rig.sel()
    assert m[50, 150] and not m[50, 50]
    rig.config.set("mode", "similar")
    rig.click(50, 50)  # all red things: both red squares
    m = rig.sel()
    assert m[50, 50] and m[100, 100] and not m[50, 150]


def test_other_tool_and_toolbox_turn_it_off(rig):
    start(rig)
    rig.krita.action("KritaShape/KisToolBrush").trigger()
    wait(lambda: not rig.tool.active)
    rig.tool.set_active(True)
    wait(lambda: rig.tool.active)
    ev = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, QtCore.QPointF(3, 3), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(rig.window.toolbox_button, ev)
    wait(lambda: not rig.tool.active)
    # once off, clicks reach Krita
    rig.canvas.received.clear()
    rig.mouse(QtCore.QEvent.MouseButtonPress, 50, 50)
    assert QtCore.QEvent.MouseButtonPress in rig.canvas.received


def test_large_image_is_downscaled_and_layer_sampling(app, tmp_path):
    r = Rig(app, tmp_path, max_side=100, sample="layer")
    try:
        start(r)
        assert r.tool.image.params["width"] == 100 and r.tool.image.params["full_width"] == 200
        r.click(50, 50)
        m = r.sel()
        assert m.shape == (120, 200)
        assert m[50, 50] and m[22, 22] and m[77, 77] and not m[50, 150] and not m[10, 10]
    finally:
        r.close()


def test_engine_missing_is_reported(app, tmp_path):
    r = Rig(app, tmp_path, python=str(tmp_path / "nope" / "python.exe"))
    try:
        r.tool.set_active(True)
        assert r.tool.client.state == "error"
        text, kind, _pos = r.tool.bubble()
        assert kind == "error" and "Python" in text
        r.click(50, 50)  # does not crash, nothing selected
        assert r.doc.selection() is None
    finally:
        r.close()


def test_docker_panel(rig):
    from sam3_magic_wand.docker import WandPanel

    panel = WandPanel(rig.tool)
    assert not hasattr(panel, "toggle")
    rig.tool.set_active(True)
    wait(lambda: rig.tool.client.state == "ready")
    assert rig.tool.active
    rig.click(50, 50)
    assert panel.objects.count() == 1
    panel.fill_holes.setChecked(True)
    rig.settle()
    assert rig.config.get("fill_holes") is True
    panel.text.setText("blue")
    panel.text_op.setCurrentIndex(panel.text_op.findData("add"))
    panel.text_go.click()
    rig.settle()
    m = rig.sel()
    assert m[50, 50] and m[50, 150]
    panel.b_cancel.click()
    assert rig.doc.selection() is None
    rig.tool.set_active(False)
    assert not rig.tool.active


# -- robustness (found by the exhaustive check) ---------------------------------


def test_other_window_canvas_does_not_steal_the_session(rig, app):
    start(rig)
    rig.click(50, 50)
    assert rig.tool.session is not None
    other = fake_krita.Window(fake_krita.View(fake_krita.Document(scene())))
    try:
        app.processEvents()
        # hovering / wheeling over a view that is not active changes nothing
        for et in (QtCore.QEvent.MouseMove, QtCore.QEvent.Enter):
            if et == QtCore.QEvent.MouseMove:
                ev = QtGui.QMouseEvent(et, QtCore.QPointF(50, 50), Qt.NoButton, Qt.NoButton, Qt.NoModifier)
            else:
                ev = QtCore.QEvent(et)
            QtWidgets.QApplication.sendEvent(other.canvas, ev)
        assert rig.tool.session is not None and rig.tool.canvas is rig.canvas
        # a press there while it is not the active view goes to Krita untouched
        other.canvas.received.clear()
        ev = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, QtCore.QPointF(50, 50), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(other.canvas, ev)
        assert QtCore.QEvent.MouseButtonPress in other.canvas.received
        assert rig.tool.session is not None and rig.tool.canvas is rig.canvas
        QtWidgets.QApplication.sendEvent(
            other.canvas,
            QtGui.QMouseEvent(QtCore.QEvent.MouseButtonRelease, QtCore.QPointF(50, 50), Qt.LeftButton, Qt.NoButton, Qt.NoModifier),
        )
        # once that window is the active one, a press there follows it
        rig.krita.window = other
        other.canvas.received.clear()
        QtWidgets.QApplication.sendEvent(other.canvas, ev)
        assert rig.tool.canvas is other.canvas and rig.tool.session is None
        assert QtCore.QEvent.MouseButtonPress not in other.canvas.received
        rig.tool._cancel_press()
    finally:
        rig.krita.window = rig.window
        other.main.close()


def test_lost_release_does_not_leave_the_press_stuck(rig):
    start(rig)
    rig.mouse(QtCore.QEvent.MouseButtonPress, 50, 50)
    assert rig.tool._press is not None
    # the release went elsewhere (a popup, Alt+Tab...): the next move has no button
    rig.mouse(QtCore.QEvent.MouseMove, 60, 60, Qt.NoButton, Qt.NoButton)
    assert rig.tool._press is None
    rig.click(150, 50)
    assert rig.sel()[50, 150]
    # focus loss during a press cancels it too
    rig.mouse(QtCore.QEvent.MouseButtonPress, 50, 50)
    QtWidgets.QApplication.sendEvent(rig.canvas, QtGui.QFocusEvent(QtCore.QEvent.FocusOut))
    assert rig.tool._press is None


def test_touch_synthesized_clicks_work(rig):
    start(rig)

    def ev(et, x, y, buttons):
        p = rig.wpos(x, y)
        return QtGui.QMouseEvent(et, p, p, p, Qt.LeftButton, buttons, Qt.NoModifier, Qt.MouseEventSynthesizedBySystem)

    QtWidgets.QApplication.sendEvent(rig.canvas, ev(QtCore.QEvent.MouseButtonPress, 50, 50, Qt.LeftButton))
    QtWidgets.QApplication.sendEvent(rig.canvas, ev(QtCore.QEvent.MouseButtonRelease, 50, 50, Qt.NoButton))
    rig.settle()
    assert rig.tool._press is None and rig.sel()[50, 50]


def test_stale_hover_result_is_dropped(rig):
    start(rig)
    rig.mouse(QtCore.QEvent.MouseMove, 150, 50, Qt.NoButton, Qt.NoButton)
    wait(lambda: rig.tool.client._inflight is not None and rig.tool.client._inflight.slot == "hover")
    QtWidgets.QApplication.sendEvent(rig.canvas, QtCore.QEvent(QtCore.QEvent.Leave))  # left before the answer
    rig.settle()
    time.sleep(0.05)
    rig.settle()
    assert rig.tool._hover is None


def test_unrelated_held_key_does_not_block_clicks(rig):
    start(rig)
    # a key press whose release we never see (released over another widget)
    QtWidgets.QApplication.sendEvent(rig.canvas, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, Qt.Key_A, Qt.NoModifier))
    rig.click(50, 50)
    assert rig.sel()[50, 50]


def test_engine_forgetting_the_image_does_not_loop(rig):
    start(rig)
    tool = rig.tool
    tool._ensure_image_sent = lambda ref: None  # the image never reaches the engine again
    tool._sync_image = lambda: tool.image
    tool.client.submit("release", {"image_id": tool.image.image_id})
    rig.settle()
    n_sent = []
    real_submit = tool.client.submit

    def counting(method, *a, **kw):
        if method == "object_mask":
            n_sent.append(1)
        return real_submit(method, *a, **kw)

    tool.client.submit = counting
    tool.click(50, 50)
    rig.settle()
    assert 1 <= len(n_sent) <= 1 + 2
    assert tool._message[1] == "error"


def test_engine_crash_and_restart(rig):
    start(rig)
    rig.click(50, 50)
    client = rig.tool.client
    flashes = []
    rig.tool.statusChanged.connect(lambda kind, text: flashes.append((kind, text)))
    client._proc.kill()
    wait(lambda: client.state == "error")
    assert "engine stopped" not in [t for _k, t in flashes]
    # the next click starts the engine again and works
    rig.tool.restart_engine()
    wait(lambda: client.state == "ready")
    rig.settle()
    rig.click(150, 50)
    assert rig.sel()[50, 150]
    assert not any(k == "error" for k, _t in flashes[-3:])


def test_toolbox_sam3_is_independent(rig, monkeypatch):
    from PyQt5.QtTest import QTest
    from sam3_magic_wand import tool
    from sam3_magic_wand.extension import _make_extension_class
    from sam3_magic_wand.kritaglue import SAM3_BUTTON_ID
    from sam3_magic_wand.toolbox import schedule_install

    monkeypatch.setattr(tool, "_TOOL", rig.tool)
    dock = rig.window.toolbox
    class GridLayout(QtWidgets.QVBoxLayout):
        def hasHeightForWidth(self):
            return True

    scroll = QtWidgets.QScrollArea()
    dock.setWidget(scroll)
    grid = QtWidgets.QWidget()
    grid.resize(52, 56)
    scroll.setWidget(grid)
    layout = GridLayout(grid)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    section = QtWidgets.QWidget()
    section.setObjectName("5 Krita/Select")
    section.setFixedSize(52, 26)
    layout.addWidget(section)
    navigation = QtWidgets.QWidget()
    navigation.setFixedSize(52, 26)
    layout.addWidget(navigation)
    native = QtWidgets.QToolButton(section)
    native.setGeometry(0, 0, 26, 26)
    native.show()
    native.setCheckable(True)
    native.setObjectName("KisToolSelectRectangular")
    group = QtWidgets.QButtonGroup(grid)
    group.addButton(native)
    native.setChecked(True)
    ext = _make_extension_class()(rig.krita)
    ext.setup()
    monkeypatch.setattr(rig.window, "createAction", lambda *a: pytest.fail("unexpected menu action"))
    ext.createActions(rig.window)
    schedule_install(rig.window.main, rig.tool)
    wait(lambda: dock.findChild(QtWidgets.QToolButton, SAM3_BUTTON_ID))
    sam = dock.findChild(QtWidgets.QToolButton, SAM3_BUTTON_ID)
    assert len(dock.findChildren(QtWidgets.QToolButton, SAM3_BUTTON_ID)) == 1
    assert native.isVisible() and sam.isVisible()
    assert not sam.icon().isNull() and "SAM3" in sam.toolTip()
    assert sam.pos() == native.mapTo(grid, QtCore.QPoint(26, 0))
    extra = QtWidgets.QToolButton(section)
    extra.setGeometry(26, 0, 26, 26)
    extra.show()
    section.updateGeometry()
    wait(lambda: sam.y() >= section.geometry().bottom() + 1)
    assert not sam.geometry().intersects(navigation.geometry())
    assert grid.rect().contains(sam.geometry())
    navigation.move(0, 30)  # native layout resets the navigation row after loading
    wait(lambda: not sam.geometry().intersects(navigation.geometry()))
    QTest.mouseClick(sam, Qt.LeftButton)
    wait(lambda: rig.tool.client.state == "ready")
    assert rig.tool.active and sam.isChecked() and not native.isChecked()
    assert not rig.krita.triggered
    QTest.mouseClick(sam, Qt.LeftButton)
    QtWidgets.QApplication.processEvents()
    assert rig.tool.active and sam.isChecked()
    rig.click(50, 50)
    assert rig.sel()[50, 50]
    QTest.mouseClick(native, Qt.LeftButton)
    wait(lambda: not rig.tool.active)
    assert not sam.isChecked() and native.isChecked()
    rig.tool.set_active(True)
    rig.tool.set_active(False)
    assert native.isChecked() and not sam.isChecked()
    # no Krita tool was switched (redrawing the selection's ants is not one)
    assert not [n for n in rig.krita.triggered if n != "toggle_display_selection"]
    assert sam in rig.tool.toolbox_buttons
    sam.deleteLater()
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    assert sam not in rig.tool.toolbox_buttons


def test_options_modes_limits_and_refinement(rig):
    from sam3_magic_wand.docker import WandPanel

    panel = WandPanel(rig.tool)
    start(rig)
    panel.mode.setCurrentIndex(panel.mode.findData("color"))
    panel.contiguous.setChecked(False)
    rig.click(50, 50)
    assert rig.sel()[100, 100] and rig.sel()[50, 50]
    panel.contiguous.setChecked(True)
    rig.settle()
    assert rig.sel()[50, 50] and not rig.sel()[100, 100]
    panel.operation.setCurrentIndex(panel.operation.findData("add"))
    rig.drag(125, 30, 155, 60)
    assert rig.sel()[50, 50] and rig.sel()[45, 135]
    panel.operation.setCurrentIndex(panel.operation.findData("xor"))
    rig.click(50, 50)
    assert not rig.sel()[50, 50] and rig.sel()[45, 135]
    rig.click(50, 50, mods=Qt.ShiftModifier)
    assert rig.sel()[50, 50] and rig.sel()[45, 135]
    rig.tool.finish()
    panel.operation.setCurrentIndex(0)
    panel.limit_selection.setChecked(True)
    rig.click(150, 50)
    assert rig.sel()[45, 135] and not rig.sel()[45, 170]
    panel.limit_selection.setChecked(False)
    rig.settle()
    assert rig.sel()[45, 170]
    panel.smooth.setValue(3)
    panel.fill_holes.setChecked(True)
    panel.hole_limit.setValue(25)
    panel.grow.setValue(5)
    rig.settle()
    assert rig.config.post_params()["fill_holes"] == 25
    assert rig.config.post_params()["smooth"] == 3
    assert rig.sel()[45, 183]
    panel.reset.click()
    rig.settle()
    assert not rig.sel()[45, 183]
    assert rig.config.get("engine") == "mock" and rig.config.get("mode") == "object"


def test_native_tool_options_restore(rig):
    from sam3_magic_wand.docker import ToolOptions

    main = rig.window.main
    dock = QtWidgets.QDockWidget()
    dock.setObjectName("sharedtooldocker")
    orig = QtWidgets.QScrollArea()
    dock.setWidget(orig)
    main.addDockWidget(Qt.RightDockWidgetArea, dock)
    dock.hide()
    host = ToolOptions(main, rig.tool)
    for _ in range(2):
        host.show()
        assert not dock.isHidden() and dock.widget() is host.scroll and orig.isHidden()
        assert host.panel.grow.isVisibleTo(host.panel)
        host.restore()
        assert dock.widget() is orig and not orig.isHidden() and dock.isHidden()
    dock.setObjectName("other")
    alternate = QtWidgets.QDockWidget()
    alternate.setObjectName("sam3_magic_wand_docker")
    main.addDockWidget(Qt.RightDockWidgetArea, alternate)
    alternate.hide()
    host.show()
    assert not alternate.isHidden()
    host.restore()
    assert alternate.isHidden()


def test_hover_and_layer_options(rig):
    from sam3_magic_wand.docker import WandPanel

    panel = WandPanel(rig.tool)
    start(rig)
    panel.hover_delay.setValue(5)
    panel.hover_opacity.setValue(0)
    rig.mouse(QtCore.QEvent.MouseMove, 50, 50, Qt.NoButton, Qt.NoButton)
    wait(lambda: rig.tool._hover is not None)
    assert rig.tool._hover_timer.interval() == 5
    assert rig.tool.hover_view()["fill"].pixelColor(10, 10).alpha() == 0
    QtWidgets.QApplication.sendEvent(rig.canvas, QtCore.QEvent(QtCore.QEvent.Leave))
    assert rig.tool.hover_view() is None
    old = rig.tool.image
    panel.sample.setCurrentIndex(panel.sample.findData("layer"))
    wait(lambda: rig.tool.image and rig.tool.image is not old)
    assert rig.tool.image.params["order"] == "bgra"


def test_wand_action_order_and_shared_setting(rig):
    from sam3_magic_wand.config import Config, _KritaStore
    from sam3_magic_wand.docker import WandPanel

    rig.tool.config = Config(_KritaStore(rig.krita))
    panel = WandPanel(rig.tool)
    group = "KisToolSelectBase"
    rig.krita.writeSetting(group, "selectionAction", "2")
    rig.tool.config.reload_action()
    panel.load()
    assert panel.operation.currentData() == "subtract"
    for index, (action, enum) in enumerate([("replace", 0), ("intersect", 3), ("add", 1),
                                            ("subtract", 2), ("xor", 4)]):
        panel.operation.group.button(index).click()
        assert panel.operation.currentData() == action
        assert rig.krita.readSetting(group, "selectionAction", "") == str(enum)
    assert not rig.krita.triggered
    assert panel.sample.keys == ["layer", "merged", "labels"]
    panel.sample.group.button(2).click()
    panel.swatches[1].click()
    panel.swatches[4].click()
    assert rig.tool.config.get("labels") == "1,4"
    assert not panel.labels.isHidden()
    panel.sample.group.button(1).click()
    assert panel.labels.isHidden()


def test_selection_strip_and_slider_input(rig):
    from PyQt5.QtTest import QTest
    from sam3_magic_wand.docker import WandPanel

    panel = WandPanel(rig.tool)
    panel.show()
    try:
        panel.mode.group.button(0).click()
        assert panel.color_options.isVisible() and not panel.boundary.isVisible()
        panel.mode.group.button(1).click()
        assert panel.boundary.isVisible() and panel.spread.isVisible()
        QtWidgets.QApplication.processEvents()
        s = panel.tolerance
        assert (s.minimum(), s.maximum(), s.value()) == (1, 100, 8)
        QTest.mouseClick(s, Qt.LeftButton, pos=QtCore.QPoint(s.width() - 1, 10))
        assert rig.config.get("tolerance") == 255
        QTest.mouseClick(s, Qt.RightButton)
        QTest.keyClicks(s, "12")
        QTest.keyClick(s, Qt.Key_Return)
        assert rig.config.get("tolerance") == 31
        panel.grow.setValue(4)
        panel.stop_button.click()
        assert rig.config.post_params()["dark_stop"] > 0
        panel.stop_button.click()
        assert rig.config.post_params()["dark_stop"] == 0
    finally:
        panel.close()


def test_color_fill_cannot_cross_initial_selection(rig):
    from sam3_magic_wand.docker import WandPanel

    start(rig)
    original = fake_krita.Selection()
    original.a[20:80, 20:40] = 255
    original.a[20:80, 60:80] = 255
    rig.doc.setSelection(original)
    panel = WandPanel(rig.tool)
    panel.mode.group.button(0).click()
    panel.limit_selection.setChecked(True)
    rig.click(30, 40)
    assert rig.sel()[40, 30] and not rig.sel()[40, 70]
    panel.limit_selection.setChecked(False)
    rig.settle()
    assert rig.sel()[40, 70]


@pytest.mark.parametrize("action", ["replace", "intersect", "subtract", "xor", "add"])
def test_first_unmodified_click_selects_even_with_shared_action(rig, action):
    rig.config.set("operation", action)
    start(rig)
    rig.click(50, 50)
    mask = rig.sel()
    assert mask is not None and mask[50, 50] and not mask[50, 150]
    assert rig.config.get("operation") == action
    # once, plus once to bind a first selection to the image (for its ants)
    assert rig.doc.set_calls == 2
    rig.tool.set_active(False)
    assert rig.sel()[50, 50]


def test_shared_subtract_and_intersect_still_apply_to_existing_selection(rig):
    start(rig)
    rig.click(50, 50)
    rig.click(150, 50, mods=Qt.ShiftModifier)
    rig.config.set("operation", "subtract")
    rig.click(150, 50)
    assert rig.sel()[50, 50] and not rig.sel()[50, 150]
    rig.config.set("operation", "intersect")
    rig.click(50, 50)
    assert rig.sel()[50, 50] and not rig.sel()[50, 150]


def test_preview_updates_while_moving_pressing_and_dragging(rig):
    from PyQt5.QtTest import QTest
    rig.config.set("hover_delay", 50)
    rig.canvas.setMouseTracking(False)
    start(rig)
    assert rig.canvas.hasMouseTracking()
    for x in range(25, 70):
        rig.mouse(QtCore.QEvent.MouseMove, x, 50, Qt.NoButton, Qt.NoButton)
        if rig.tool.hover_view():
            break
        QTest.qWait(8)
    assert rig.tool.hover_view() is not None and rig.sel() is None
    rig.mouse(QtCore.QEvent.MouseButtonPress, x, 50)
    assert rig.tool.hover_view() is not None
    rig.mouse(QtCore.QEvent.MouseMove, 72, 74, Qt.NoButton, Qt.LeftButton)
    wait(lambda: rig.tool.hover_view() is not None)
    assert rig.tool.drag_view() is not None
    assert rig.tool.hover_view()["w"] < 60
    assert rig.sel() is None
    rig.mouse(QtCore.QEvent.MouseButtonRelease, 72, 74)
    rig.settle()
    assert rig.sel()[60, 70] and rig.tool.hover_view() is None
    rig.tool.set_active(False)
    assert not rig.canvas.hasMouseTracking()


def test_stationary_pointer_during_startup_gets_preview_and_one_click_selects(rig):
    rig.tool.set_active(True)
    rig.mouse(QtCore.QEvent.MouseMove, 50, 50, Qt.NoButton, Qt.NoButton)
    wait(lambda: rig.tool.hover_view() is not None)
    rig.click(50, 50)
    assert rig.sel()[50, 50] and rig.tool.hover_view() is None


def test_horizontal_slip_and_real_mouse_after_pen_hover(rig):
    start(rig)
    rig.tool._tablet_until = time.monotonic() + 0.4
    rig.mouse(QtCore.QEvent.MouseButtonPress, 50, 50)
    rig.mouse(QtCore.QEvent.MouseMove, 53, 50, Qt.NoButton, Qt.LeftButton)
    rig.mouse(QtCore.QEvent.MouseButtonRelease, 53, 50)
    rig.settle()
    assert rig.sel()[50, 50]


@pytest.mark.parametrize("action", ["subtract", "intersect"])
def test_emptied_selection_stays_empty_for_the_same_action(rig, action):
    rig.config.set("antialias", False)  # no soft edge left after subtracting
    start(rig)
    rig.click(50, 50)
    assert rig.sel()[50, 50]
    rig.config.set("operation", action)
    rig.click(50 if action == "subtract" else 150, 50)
    assert rig.doc.selection() is None or rig.doc.selection().width() == 0
    # the next clicks of the same action must not select anything
    for x in (150, 50):
        rig.click(x, 50)
        assert rig.sel() is None or not rig.sel().any()
    # a fresh start (Enter) with an empty selection seeds again
    rig.key(Qt.Key_Return)
    rig.click(150, 50)
    assert rig.sel()[50, 150] and not rig.sel()[50, 50]


def test_similar_preview_updates_while_moving(rig):
    from PyQt5.QtTest import QTest
    rig.config.set("mode", "similar")
    start(rig)
    sent = []
    submit = rig.tool.client.submit

    def counting(method, params=None, *a, **kw):
        if kw.get("slot") == "hover":
            sent.append(params["object"])
        return submit(method, params, *a, **kw)

    rig.tool.client.submit = counting
    for i in range(25):
        rig.mouse(QtCore.QEvent.MouseMove, 25 + i * 2, 50, Qt.NoButton, Qt.NoButton)
        QTest.qWait(10)
    # searched during the motion, without waiting for the pointer to rest
    assert len(sent) >= 2 and sent[0]["type"] == "concept"
    wait(lambda: rig.tool.hover_view() is not None)


def test_click_shows_progress_while_a_slow_preview_search_runs(app, tmp_path):
    from PyQt5.QtTest import QTest
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "sitecustomize.py").write_text(
        "import time\n"
        "from sam3_wand_engine.engines import mock\n"
        "_orig = mock.MockEngine.predict_concept\n"
        "def _slow(self, *a, **k):\n"
        "    time.sleep(0.5)\n"
        "    return _orig(self, *a, **k)\n"
        "mock.MockEngine.predict_concept = _slow\n"
    )
    r = Rig(app, tmp_path, mode="similar",
            engine_path=str(shim) + os.pathsep + os.path.join(ROOT, "engine"))
    try:
        start(r)
        r.mouse(QtCore.QEvent.MouseMove, 50, 50, Qt.NoButton, Qt.NoButton)
        wait(lambda: r.tool.client._inflight is not None and r.tool.client._inflight.slot == "hover")
        r.mouse(QtCore.QEvent.MouseButtonPress, 52, 50)
        r.mouse(QtCore.QEvent.MouseButtonRelease, 52, 50)
        QTest.qWait(20)
        assert r.tool.client._inflight.slot == "hover"  # the click waits behind it...
        text, kind, _pos = r.tool.bubble()
        assert kind == "busy" and text  # ...but visibly
        wait(lambda: r.sel() is not None and r.sel()[50, 50])
        r.settle()
        assert r.sel()[100, 100] and not r.sel()[50, 150]
        assert r.tool.bubble()[1] != "busy"
    finally:
        r.close()


def test_box_preview_survives_dragging_past_the_image_edge(rig):
    from PyQt5.QtTest import QTest
    start(rig)
    rig.mouse(QtCore.QEvent.MouseButtonPress, 120, 20)
    for x, y in ((150, 50), (190, 90), (215, 130)):  # the image is 200 x 120
        rig.mouse(QtCore.QEvent.MouseMove, x, y, Qt.NoButton, Qt.LeftButton)
        QTest.qWait(10)
    assert not rig.tool._inside_image(rig.tool.widget_to_image(Rig.wpos(215, 130)))
    wait(lambda: rig.tool.hover_view() is not None)
    assert rig.tool.drag_view() is not None
    rig.mouse(QtCore.QEvent.MouseButtonRelease, 215, 130)
    rig.settle()
    assert rig.sel()[50, 150] and rig.tool.hover_view() is None


def test_click_is_traced_in_plugin_and_engine_logs(rig, tmp_path):
    import logging
    from sam3_magic_wand import config as cfg
    from sam3_magic_wand.tool import enable_file_log
    pkg = logging.getLogger("sam3_magic_wand")
    for h in [h for h in pkg.handlers if getattr(h, "_sam3_file", False)]:
        pkg.removeHandler(h)  # (the extension's setup may have added one already)
        h.close()
    path = enable_file_log()
    try:
        assert path == os.path.join(cfg.data_dir(), "plugin.log")
        start(rig)
        rig.click(50, 50)
        assert rig.sel()[50, 50]
        for h in logging.getLogger("sam3_magic_wand").handlers:
            h.flush()
        text = open(path, encoding="utf-8").read()
        for step in ("click (50.0, 50.0)", "new object op=replace", "request mask session",
                     "ok=True empty=False", "apply session"):
            assert step in text, step
        rig.tool.client.shutdown()
        engine = open(cfg.log_path(), encoding="utf-8", errors="replace").read()
        assert "object_mask doc=session" in engine and "empty=False" in engine
    finally:
        pkg = logging.getLogger("sam3_magic_wand")
        for h in [h for h in pkg.handlers if getattr(h, "_sam3_file", False)]:
            pkg.removeHandler(h)
            h.close()


@pytest.mark.parametrize("krita6", [False, True], ids=["krita5", "krita6"])
@pytest.mark.parametrize("mode", ["object", "similar", "color"])
def test_clicked_selection_shows_marching_ants(rig, mode, krita6):
    # Selection.setPixelData leaves Krita's cached outline "valid" but empty:
    # the selection exists, yet no marching ants are drawn.
    rig.doc.copies_selection = krita6
    rig.config.set("mode", mode)
    start(rig)
    rig.click(50, 50)
    assert rig.sel()[50, 50]
    assert rig.doc.ants_ok
    rig.click(150, 50, mods=Qt.ShiftModifier)  # on top of an existing selection
    assert rig.sel()[50, 150] and rig.sel()[50, 50]
    assert rig.doc.ants_ok
    rig.key(Qt.Key_Return)
    rig.click(150, 50)  # a fresh replace
    assert rig.sel()[50, 150] and not rig.sel()[50, 50]
    assert rig.doc.ants_ok


def test_canvas_shows_kritas_magic_wand_cursor(rig):
    from sam3_magic_wand.cursor import same_cursor, wand_cursor

    rig.canvas.setCursor(Qt.CrossCursor)  # what Krita's current tool shows
    start(rig)
    assert same_cursor(rig.canvas.cursor(), wand_cursor("replace"))
    assert not wand_cursor("replace").pixmap().isNull()
    # the operation a click would do, as Krita's wand shows it
    rig.mouse(QtCore.QEvent.MouseMove, 150, 50, Qt.NoButton, Qt.NoButton, Qt.ShiftModifier)
    assert same_cursor(rig.canvas.cursor(), wand_cursor("add"))
    rig.mouse(QtCore.QEvent.MouseMove, 151, 50, Qt.NoButton, Qt.NoButton)
    assert same_cursor(rig.canvas.cursor(), wand_cursor("replace"))
    # Krita's tool putting its own cursor back does not stick
    rig.canvas.setCursor(Qt.CrossCursor)
    rig.settle()
    assert same_cursor(rig.canvas.cursor(), wand_cursor("replace"))
    # hovering is not passed on, and Krita's tool is told once that the
    # pointer is far away: its own outline (a brush circle) is not on the canvas
    rig.canvas.moves.clear()
    for x in range(140, 160, 2):
        rig.mouse(QtCore.QEvent.MouseMove, x, 50, Qt.NoButton, Qt.NoButton)
    assert len(rig.canvas.moves) <= 1 and all(p.x() < -1000 for p in rig.canvas.moves)
    # after Krita saw the pointer again (a middle-button pan), once more
    rig.mouse(QtCore.QEvent.MouseButtonPress, 100, 60, Qt.MiddleButton)
    rig.mouse(QtCore.QEvent.MouseMove, 110, 60, Qt.NoButton, Qt.MiddleButton)
    rig.mouse(QtCore.QEvent.MouseButtonRelease, 110, 60, Qt.MiddleButton)
    rig.canvas.moves.clear()
    rig.mouse(QtCore.QEvent.MouseMove, 150, 50, Qt.NoButton, Qt.NoButton)
    rig.mouse(QtCore.QEvent.MouseMove, 152, 50, Qt.NoButton, Qt.NoButton)
    assert len(rig.canvas.moves) == 1 and rig.canvas.moves[0].x() < -1000
    rig.tool.set_active(False)
    assert rig.canvas.cursor().shape() == Qt.CrossCursor


def as_selection(a):
    s = fake_krita.Selection()
    s.a = np.array(a, np.uint8)
    return s


@pytest.mark.parametrize("mode", ["object", "similar", "color", "boundary"])
@pytest.mark.parametrize("mods, combine", [(Qt.ShiftModifier, "add"), (Qt.AltModifier, "subtract"),
                                            (Qt.ShiftModifier | Qt.AltModifier, "intersect")],
                         ids=["add", "subtract", "intersect"])
def test_every_operation_applies_exactly_the_shown_preview(rig, mode, mods, combine, caplog):
    rig.config.set("mode", mode)
    before = np.zeros(fake_krita.Selection.shape, np.uint8)
    before[30:70, 40:160] = 255  # across both squares
    rig.doc.setSelection(as_selection(before))
    start(rig)
    hover_until_shown(rig, 50, 50, mods)
    shown = preview_plane(rig)
    assert shown[50, 50] > 0
    with caplog.at_level(logging.INFO, logger="sam3_magic_wand.tool"):
        rig.click(50, 50, mods=mods)
    assert "taken from the preview" in caplog.text
    want = as_selection(before)
    getattr(want, combine)(as_selection(shown))
    got = rig.doc.selection()
    np.testing.assert_array_equal(got.a if got is not None else np.zeros_like(want.a), want.a)


def test_changed_settings_remake_the_preview(rig):
    rig.config.set("mode", "color")
    start(rig)
    hover_until_shown(rig, 50, 50)
    first = preview_plane(rig)
    rig.config.set("tolerance", 200)  # from now on the grey around is similar too
    rig.tool._on_tick()
    assert rig.tool._hover is None  # the old preview is not shown any more
    wait(lambda: rig.tool._hover is not None)
    rig.settle()
    shown = preview_plane(rig)
    assert shown.sum() > first.sum()
    rig.click(50, 50)
    np.testing.assert_array_equal(rig.doc.selection().a, shown)


def test_changed_image_remakes_the_preview(rig):
    rig.config.set("mode", "color")
    start(rig)
    hover_until_shown(rig, 50, 50)
    first = preview_plane(rig)
    rig.doc.rgba[20:80, 80:100, :3] = (220, 40, 40)  # the red square is painted wider
    rig.tool._image_checked = 0.0
    rig.tool._on_tick()
    wait(lambda: rig.tool._hover is not None)
    rig.settle()
    shown = preview_plane(rig)
    assert shown[50, 90] > 0 and not first[50, 90]
    rig.click(50, 50)
    np.testing.assert_array_equal(rig.doc.selection().a, shown)


@pytest.mark.parametrize("mode", ["object", "similar", "color", "boundary"])
def test_click_on_the_shown_area_takes_it_while_the_preview_catches_up(rig, mode, caplog):
    rig.config.set("mode", mode)
    start(rig)
    hover_until_shown(rig, 30, 30)
    shown = preview_plane(rig)
    assert shown[70, 70] > 0
    # the pointer jumps and clicks before the preview for there is back
    with caplog.at_level(logging.INFO, logger="sam3_magic_wand.tool"):
        rig.click(70, 70)
    assert "taken from the preview" in caplog.text
    np.testing.assert_array_equal(rig.doc.selection().a, shown)


def test_shift_pressed_just_before_the_click_keeps_the_preview(rig, caplog):
    start(rig)
    rig.click(150, 50)  # something selected already
    before = rig.doc.selection().a.copy()
    hover_until_shown(rig, 50, 50)  # no modifier yet
    shown = preview_plane(rig)
    with caplog.at_level(logging.INFO, logger="sam3_magic_wand.tool"):
        rig.click(50, 50, mods=Qt.ShiftModifier)
    assert "taken from the preview" in caplog.text
    np.testing.assert_array_equal(rig.doc.selection().a, np.maximum(before, shown))
