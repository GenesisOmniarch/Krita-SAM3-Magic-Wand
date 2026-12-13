"""Random event sequences (mouse, pen, keys, focus, view switches, engine
restarts) against the real stdio engine: nothing may raise, the press must
never stay stuck and the session must stay consistent with Krita's selection."""

import logging
import random

import pytest

from test_krita_tool import QtCore, QtGui, QtWidgets, Qt, Rig, start, wait

ET = QtCore.QEvent


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_random_event_sequences(app, tmp_path, seed, caplog):
    rnd = random.Random(seed)
    r = Rig(app, tmp_path)
    try:
        start(r)
        caplog.set_level(logging.ERROR, logger="sam3_magic_wand")
        mods = [Qt.NoModifier, Qt.ShiftModifier, Qt.AltModifier, Qt.ControlModifier, Qt.ShiftModifier | Qt.AltModifier]
        keys = [Qt.Key_Return, Qt.Key_Escape, Qt.Key_Backspace, Qt.Key_BracketLeft, Qt.Key_BracketRight, Qt.Key_Space, Qt.Key_R, Qt.Key_A]
        pressed = None
        for _step in range(250):
            x, y = rnd.uniform(-20, 220), rnd.uniform(-20, 140)
            m = rnd.choice(mods)
            k = rnd.random()
            if k < 0.25:
                b = rnd.choice([Qt.LeftButton, Qt.LeftButton, Qt.RightButton, Qt.MiddleButton])
                r.mouse(ET.MouseButtonPress, x, y, b, mods=m)
                pressed = b
            elif k < 0.5:
                r.mouse(ET.MouseMove, x, y, Qt.NoButton, pressed or Qt.NoButton, m)
            elif k < 0.65:
                b = pressed or Qt.LeftButton
                r.mouse(ET.MouseButtonRelease, x, y, b, mods=m)
                pressed = None
            elif k < 0.8:
                key = rnd.choice(keys)
                et = rnd.choice([ET.KeyPress, ET.KeyRelease, ET.ShortcutOverride])
                QtWidgets.QApplication.sendEvent(r.canvas, QtGui.QKeyEvent(et, key, m))
            elif k < 0.85:
                QtWidgets.QApplication.sendEvent(r.canvas, QtGui.QFocusEvent(rnd.choice([ET.FocusIn, ET.FocusOut])))
                pressed = None if rnd.random() < 0.5 else pressed
            elif k < 0.9:
                QtWidgets.QApplication.sendEvent(r.canvas, QtCore.QEvent(ET.Leave))
            elif k < 0.93:
                r.window.activeViewChanged.emit()
            elif k < 0.96:
                r.key(Qt.Key_Z, Qt.ControlModifier | rnd.choice([Qt.NoModifier, Qt.ShiftModifier]))
            elif k < 0.98:
                r.tool.settings_changed()
            else:
                r.tool.restart_engine()
            for _ in range(rnd.randint(0, 3)):
                QtWidgets.QApplication.processEvents()
            if rnd.random() < 0.1:
                r.settle()
            # the press must never outlive its button
            if pressed is None and r.tool._press is not None and not r.tool._press["tablet"]:
                r.mouse(ET.MouseMove, x, y, Qt.NoButton, Qt.NoButton)
                assert r.tool._press is None
        r.settle()
        # still usable afterwards
        r.key(Qt.Key_Return)
        for kk in (Qt.Key_Space, Qt.Key_R):
            QtWidgets.QApplication.sendEvent(r.canvas, QtGui.QKeyEvent(ET.KeyRelease, kk, Qt.NoModifier))
        wait(lambda: r.tool.client.state == "ready")
        r.settle()
        r.click(150, 50)
        assert r.sel() is not None and r.sel()[50, 150]
        errors = [rec for rec in caplog.records if rec.levelno >= logging.ERROR]
        assert not errors, [e.getMessage() for e in errors]
    finally:
        r.close()
