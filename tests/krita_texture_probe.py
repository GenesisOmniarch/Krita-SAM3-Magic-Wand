"""Probe (not a test): colour wand on a textured image in real Krita, with
screenshots of the preview, Krita's marching ants and Krita's mask view."""
import base64
import os
import traceback

from sam3_magic_wand.qt_compat import QT_API, QtCore, QtGui, QtWidgets
from krita import Krita


def _wait(ms):
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(ms, loop.quit)
    (loop.exec if hasattr(loop, "exec") else loop.exec_)()


def _send(widget, kind, pos, button, buttons):
    local = QtCore.QPointF(pos)
    QtWidgets.QApplication.sendEvent(widget, QtGui.QMouseEvent(
        kind, local, QtCore.QPointF(widget.mapToGlobal(pos)), button, buttons,
        QtCore.Qt.KeyboardModifier.NoModifier))


def probe():
    try:
        from sam3_magic_wand.tool import get_tool
        from sam3_magic_wand import config as cfg
        app = Krita.instance()
        for _ in range(100):
            if app.activeDocument() is not None:
                break
            _wait(100)
        doc = app.activeDocument()
        print("PROBE Krita", app.version(), QT_API, doc.width(), doc.height(), flush=True)
        tool = get_tool()
        tool.config.set("python", "/usr/bin/python3")
        tool.config.set("engine", "mock")
        tool.config.set("mode", "color")
        tool.set_active(True)
        for _ in range(300):
            if tool.client.state == "ready" and tool.canvas is not None:
                break
            _wait(100)
        canvas = tool.canvas
        NB, LB = QtCore.Qt.MouseButton.NoButton, QtCore.Qt.MouseButton.LeftButton
        MM = QtCore.QEvent.Type.MouseMove
        xf = tool.image_to_widget()
        print("PROBE zoom", xf.m11(), flush=True)

        def shot(name):
            if tool.overlay is not None:
                tool.overlay.raise_()
            _wait(600)
            top = canvas.mapToGlobal(QtCore.QPoint(0, 0))
            pix = QtWidgets.QApplication.primaryScreen().grabWindow(0, top.x(), top.y(), canvas.width(), canvas.height())
            buf = QtCore.QBuffer()
            buf.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
            pix.toImage().save(buf, "PNG")
            data = base64.b64encode(bytes(buf.data())).decode()
            for i in range(0, len(data), 4000):
                print("IMG", name, i // 4000, data[i:i + 4000], flush=True)

        def stats(name, data):
            n = len(data)
            nz = sum(1 for b in data if b)
            full = sum(1 for b in data if b >= 128)
            faint = sum(1 for b in data if 0 < b < 64)
            print("PROBE", name, "pixels", n, "nonzero", nz, ">=128", full, "faint(1..63)", faint, flush=True)

        # the preview along a few neighbouring pixels: it must not jump around
        for dx in range(0, 25, 5):
            tool._hover = None
            pt = xf.map(QtCore.QPointF(doc.width() * 0.3 + dx, doc.height() * 0.5)).toPoint()
            _send(canvas, MM, pt + QtCore.QPoint(3, 0), NB, NB)
            _wait(60)
            _send(canvas, MM, pt, NB, NB)
            for _ in range(400):
                if tool._hover is not None and tool._hover["point"] is not None and \
                        abs(tool._hover["wpos"].x() - pt.x()) < 1:
                    break
                _wait(50)
            h = tool._hover
            r = h["result"]
            stats("hover +%d" % dx, h["payload"][: r["width"] * r["height"]])
        for antialias in (True,):
            tool.config.set("antialias", antialias)
            doc.setSelection(None)
            tool.finish()
            target = xf.map(QtCore.QPointF(doc.width() * 0.3, doc.height() * 0.5)).toPoint()
            tool._hover = None
            for i in range(6):
                _send(canvas, MM, target + QtCore.QPoint(6 - i, 0), NB, NB)
                _wait(40)
            for _ in range(400):
                if tool._hover is not None:
                    break
                _wait(50)
            _wait(500)
            h = tool._hover
            r = h["result"]
            stats("preview aa=%s" % antialias, h["payload"][: r["width"] * r["height"]])
            shot("preview_aa%d" % antialias)
            _send(canvas, QtCore.QEvent.Type.MouseButtonPress, target, LB, LB)
            _send(canvas, QtCore.QEvent.Type.MouseButtonRelease, target, LB, NB)
            for _ in range(400):
                if doc.selection() is not None:
                    break
                _wait(50)
            sel = doc.selection()
            got = bytes(sel.pixelData(r["x"], r["y"], r["width"], r["height"]))
            print("PROBE selection equals preview", got == h["payload"][: r["width"] * r["height"]], flush=True)
            stats("selection aa=%s" % antialias, got)
            tool.finish()
            # move the pointer away so only Krita's selection display is seen
            _send(canvas, MM, QtCore.QPoint(5, 5), NB, NB)
            tool._clear_hover()
            shot("ants_aa%d" % antialias)
            act = app.action("toggle-selection-overlay-mode")
            act.trigger()
            shot("mask_aa%d" % antialias)
            act.trigger()
        try:
            print("PROBE plugin.log\n" + open(os.path.join(cfg.data_dir(), "plugin.log")).read()[-3000:], flush=True)
        except OSError:
            pass
        print("PROBE done", flush=True)
    except BaseException:
        traceback.print_exc()
    os._exit(0)


QtCore.QTimer.singleShot(6000, probe)
