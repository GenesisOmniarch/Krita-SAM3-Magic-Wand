"""Run inside a disposable Krita profile with an image open (see release tests)."""
import os
import traceback

from sam3_magic_wand.qt_compat import QT_API, QtCore, QtGui, QtWidgets

try:
    if QT_API == "PyQt6":  # Krita 6
        from PyQt6.QtTest import QTest
    else:  # Krita 5
        from PyQt5.QtTest import QTest
except ImportError:  # Krita 6's AppImage ships PyQt6 without QtTest

    class QTest:
        """The few QTest calls used here, sent as plain Qt events."""

        @staticmethod
        def qWait(ms):
            loop = QtCore.QEventLoop()
            QtCore.QTimer.singleShot(ms, loop.quit)
            (loop.exec if hasattr(loop, "exec") else loop.exec_)()

        @staticmethod
        def _send(widget, kind, button, buttons, pos):
            if pos is None:
                pos = widget.rect().center()
            local = QtCore.QPointF(pos)
            QtWidgets.QApplication.sendEvent(widget, QtGui.QMouseEvent(
                kind, local, QtCore.QPointF(widget.mapToGlobal(pos)), button, buttons,
                QtCore.Qt.KeyboardModifier.NoModifier))

        @staticmethod
        def mouseMove(widget, pos=None):
            QTest._send(widget, QtCore.QEvent.Type.MouseMove, QtCore.Qt.MouseButton.NoButton,
                        QtCore.Qt.MouseButton.NoButton, pos)
            QtWidgets.QApplication.processEvents()

        @staticmethod
        def mousePress(widget, button, pos=None):
            QTest._send(widget, QtCore.QEvent.Type.MouseButtonPress, button, button, pos)

        @staticmethod
        def mouseRelease(widget, button, pos=None):
            QTest._send(widget, QtCore.QEvent.Type.MouseButtonRelease, button, QtCore.Qt.MouseButton.NoButton, pos)
            QtWidgets.QApplication.processEvents()

        @staticmethod
        def mouseClick(widget, button, pos=None):
            QTest.mousePress(widget, button, pos=pos)
            QTest.mouseRelease(widget, button, pos=pos)
from krita import Krita


def check_toolbox():
    try:
        from sam3_magic_wand.tool import get_tool

        app = Krita.instance()
        win = app.activeWindow().qwindow()
        print("Krita", app.version(), QT_API, "QTest" if hasattr(QTest, "keyClick") else "plain events", flush=True)
        for _ in range(100):  # a slow start may still be opening the image
            if app.activeDocument() is not None:
                break
            QTest.qWait(100)
        assert app.activeDocument() is not None
        assert not app.action("sam3_magic_wand_toggle")
        section = win.findChild(QtWidgets.QWidget, "5 Krita/Select")
        native = next(b for b in section.findChildren(QtWidgets.QToolButton)
                      if b.isVisible() and b.objectName() != "KisToolSelectContiguous")
        wand = win.findChild(QtWidgets.QToolButton, "KisToolSelectContiguous")
        if wand:
            wand.hide()
        QTest.qWait(150)
        assert native is not None
        buttons = win.findChildren(QtWidgets.QToolButton, "sam3_magic_wand_button")
        assert len(buttons) == 1, len(buttons)
        button = buttons[0]
        assert button in get_tool().toolbox_buttons
        grid = native.parentWidget().parentWidget()
        assert button.parentWidget() is grid
        print("Selection tools", native.parentWidget().geometry(), "SAM3", button.geometry(), flush=True)
        assert not button.icon().isNull() and button.isVisible()
        assert grid.childAt(button.geometry().center()) is button
        for b in grid.findChildren(QtWidgets.QToolButton):
            if b is not button and b.isVisible():
                rect = QtCore.QRect(b.mapTo(grid, QtCore.QPoint()), b.size())
                assert not rect.intersects(button.geometry()), (b.objectName(), rect)
        tool = get_tool()
        tool.config.set("python", "/usr/bin/python3")
        tool.config.set("engine", "mock")
        options = win.findChild(QtWidgets.QDockWidget, "sharedtooldocker")
        assert options is not None
        original = options.widget()
        app.writeSetting("KisToolSelectBase", "selectionAction", "3")
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        QTest.qWait(100)
        panel = options.widget().findChild(QtWidgets.QWidget, "sam3_options")
        assert panel is not None and panel.isVisible()
        assert panel.grow.isVisible() and panel.feather.isVisible()
        assert panel.operation.count() == 5 and panel.mode.count() == 4
        assert panel.operation.currentData() == "intersect"
        for strip in (panel.operation, panel.sample, panel.mode):
            print("Option icons", [(b.objectName(), not b.icon().isNull()) for b in strip.group.buttons()], flush=True)
            assert all(not b.icon().isNull() for b in strip.group.buttons())
        # A 200x120 white test image has a red square at (20,20)-(80,80).
        # Exercise real canvas events and Krita's selection, with mock inference.
        def wait_for(predicate):
            for _ in range(200):
                if predicate():
                    return
                QTest.qWait(50)
            raise AssertionError((tool.client.state, tool.client.detail, tool._message))

        wait_for(lambda: tool.client.state == "ready")
        pos = tool.image_to_widget().map(QtCore.QPointF(50, 50)).toPoint()

        def ants_on_square_edge():
            """Dark marching-ants pixels Krita drew along the red square's edge
            (the image itself has only white and red there).  The screen is
            grabbed: the GL canvas's own grab() leaves the decorations out."""
            QTest.mouseMove(tool.canvas, pos + QtCore.QPoint(250, 250))  # keep the cursor outline away
            QTest.qWait(800)
            top = tool.canvas.mapToGlobal(QtCore.QPoint(0, 0))
            pix = QtWidgets.QApplication.primaryScreen().grabWindow(
                0, top.x(), top.y(), tool.canvas.width(), tool.canvas.height())
            img, dpr = pix.toImage(), pix.devicePixelRatio()  # device pixels when scaled
            xf = tool.image_to_widget()
            dark = 0
            # Cross each edge pixel by pixel on screen (the ants are 1 px thin,
            # whatever the zoom); a clicked selection is a little larger than
            # the square, its edge being smoothed.  Count the crossings with ants.
            for t in range(26, 75, 2):
                for ix, iy, horizontal in ((t, 20, True), (20, t, False), (t, 80, True), (80, t, False)):
                    c = (xf.map(QtCore.QPointF(ix, iy)) * dpr).toPoint()
                    for d in range(-15, 16):
                        q = c + (QtCore.QPoint(0, d) if horizontal else QtCore.QPoint(d, 0))
                        if img.rect().contains(q) and img.pixelColor(q).lightness() < 70:
                            dark += 1
                            break
            return dark

        assert tool.canvas.rect().contains(pos)
        doc = app.activeDocument()
        QTest.mouseMove(tool.canvas, pos + QtCore.QPoint(200, 200))
        baseline = ants_on_square_edge()
        print("Dark pixels before any selection", baseline, flush=True)
        assert baseline == 0, baseline

        # Controls: how Krita draws selections made in different ways.
        from krita import Selection
        from sam3_magic_wand import kritaglue as kg

        def square_by_pixels():
            sel = Selection()
            sel.setPixelData(QtCore.QByteArray(b"\xff" * (60 * 60)), 20, 20, 60, 60)
            return sel

        def dump_screen(name):
            import base64
            top = tool.canvas.mapToGlobal(QtCore.QPoint(0, 0))
            pix = QtWidgets.QApplication.primaryScreen().grabWindow(0, top.x(), top.y(), tool.canvas.width(),
                                                                    tool.canvas.height())
            print("DIAG screen", name, pix.size(), "image (20,20)->(80,80) at",
                  tool.image_to_widget().map(QtCore.QPointF(20, 20)), tool.image_to_widget().map(QtCore.QPointF(80, 80)),
                  flush=True)
            buf = QtCore.QBuffer()
            buf.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
            pix.toImage().save(buf, "PNG")
            data = base64.b64encode(bytes(buf.data())).decode()
            for i in range(0, len(data), 4000):
                print("IMG", name.replace(" ", "_"), i // 4000, data[i:i + 4000], flush=True)

        def diagnose(name):
            from sam3_magic_wand import config as cfg
            print("DIAG overlay", tool.overlay and (tool.overlay.isVisible(), tool.overlay.geometry(),
                  tool.overlay.testAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)), flush=True)
            print("DIAG current node", doc.activeNode() and (doc.activeNode().name(), doc.activeNode().type()),
                  flush=True)
            print("DIAG later", ants_on_square_edge(), flush=True)
            dump_screen(name + " click")
            if tool.overlay is not None:
                tool.overlay.hide()
                print("DIAG overlay hidden", ants_on_square_edge(), flush=True)
                tool.overlay.show()
            tool.finish()
            print("DIAG after finish", ants_on_square_edge(), flush=True)
            kg.set_document_selection(doc, doc.selection().duplicate(), app)
            print("DIAG re-set by helper", ants_on_square_edge(), flush=True)
            try:
                print("DIAG plugin.log\n" + open(os.path.join(cfg.data_dir(), "plugin.log")).read()[-4000:], flush=True)
            except OSError as exc:
                print("DIAG no plugin.log", exc, flush=True)

        by_select = Selection()
        by_select.select(20, 20, 60, 60, 255)
        controls = {}
        for name, make in (("native select()", lambda: doc.setSelection(by_select)),
                           ("raw setPixelData", lambda: doc.setSelection(square_by_pixels())),
                           ("helper, no selection yet", lambda: kg.set_document_selection(doc, square_by_pixels(), app)),
                           ("helper, over a selection", lambda: kg.set_document_selection(doc, square_by_pixels(), app))):
            if name != "helper, over a selection":
                doc.setSelection(None)
                QTest.qWait(300)
            make()
            controls[name] = ants_on_square_edge()
            if name == "native select()" and controls[name] <= 20:
                dump_screen("native")
            print("Control", name, "ants", controls[name], "selection", doc.selection() and
                  (doc.selection().x(), doc.selection().y(), doc.selection().width(), doc.selection().height()),
                  flush=True)
        print("Display selection action", app.action("toggle_display_selection"), flush=True)
        doc.setSelection(None)
        QTest.qWait(300)
        assert controls["native select()"] > 20, controls  # the screenshot can see ants at all
        assert controls["raw setPixelData"] < 5, controls  # the bug: a selection without ants
        assert controls["helper, no selection yet"] > 20, controls
        assert controls["helper, over a selection"] > 20, controls
        # The canvas shows Krita's own magic wand cursor, and no outline of
        # the Krita tool that was active before (the brush circle).
        from sam3_magic_wand.cursor import same_cursor, wand_cursor

        it = QtCore.QDirIterator(":/", QtCore.QDirIterator.IteratorFlag.Subdirectories)
        names = []
        while it.hasNext():
            n = it.next()
            if "contiguous_selection_cursor" in n:
                names.append(n)
        print("Wand cursor resources", sorted(names), flush=True)

        def stray_dark_pixels(name):
            if tool.overlay is not None:
                tool.overlay.hide()
            QTest.qWait(400)
            top = tool.canvas.mapToGlobal(QtCore.QPoint(0, 0))
            img = QtWidgets.QApplication.primaryScreen().grabWindow(
                0, top.x(), top.y(), tool.canvas.width(), tool.canvas.height()).toImage()
            dark = sum(1 for y in range(0, img.height(), 2) for x in range(0, img.width(), 2)
                       if img.pixelColor(x, y).lightness() < 70)
            if dark:
                dump_screen(name)
            if tool.overlay is not None:
                tool.overlay.show()
            return dark

        for step in range(6):
            QTest.mouseMove(tool.canvas, pos + QtCore.QPoint(100 + step * 5, 40))
            QTest.qWait(30)
        QTest.qWait(300)
        print("Canvas cursor is the wand", same_cursor(tool.canvas.cursor(), wand_cursor(tool._hover_mods_op)),
              tool.canvas.cursor().shape(), not wand_cursor().pixmap().isNull(), flush=True)
        assert ":/tool_contiguous_selection_cursor.png" in names, names  # Krita's own wand cursor
        assert same_cursor(tool.canvas.cursor(), wand_cursor(tool._hover_mods_op))
        stray = stray_dark_pixels("outline")
        print("Dark pixels of another tool's outline", stray, flush=True)
        assert stray == 0, stray
        for action in ("intersect", "subtract", "replace"):
            if action != "intersect":
                tool.finish()
                doc.setSelection(None)
                QTest.qWait(100)
                panel.operation.group.button(panel.operation.findData(action)).click()
            assert doc.selection() is None
            tool._hover = None  # wait for a preview made here
            QTest.mouseMove(tool.canvas, pos + QtCore.QPoint(8, 0))
            QTest.mouseMove(tool.canvas, pos)
            wait_for(lambda: tool.hover_view() is not None)
            assert doc.selection() is None
            shown = tool._hover["result"], tool._hover["payload"]
            QTest.mouseClick(tool.canvas, QtCore.Qt.MouseButton.LeftButton, pos=pos)
            wait_for(lambda: doc.selection() is not None)
            sel = doc.selection()
            # what the preview showed is exactly what got selected
            r, data = shown
            x, y, w, h = r["x"] - 2, r["y"] - 2, r["width"] + 4, r["height"] + 4
            want = bytearray(w * h)
            for row in range(r["height"]):
                i = (row + 2) * w + 2
                want[i:i + r["width"]] = data[row * r["width"]:(row + 1) * r["width"]]
            got = bytes(sel.pixelData(x, y, w, h))
            print("Preview equals selection", action, got == bytes(want), flush=True)
            assert got == bytes(want), sum(a != b for a, b in zip(got, want))
            assert bytes(sel.pixelData(50, 50, 1, 1))[0] > 128
            assert bytes(sel.pixelData(150, 50, 1, 1))[0] == 0
            assert tool.hover_view() is None and panel.operation.currentData() == action
            print("One click passed", action, sel.x(), sel.y(), sel.width(), sel.height(), flush=True)
            # the selection must also be visible: Krita draws its marching ants
            ants = ants_on_square_edge()
            print("Marching ants pixels", action, ants, flush=True)
            if ants <= 20:
                diagnose(action)
            assert ants > 20, ants
        # A hand-like click while previews keep the engine busy, in both SAM3 modes.
        for mode in ("object", "similar"):
            tool.finish()
            doc.setSelection(None)
            panel.mode.group.button(panel.mode.findData(mode)).click()
            QTest.qWait(100)
            assert tool.config.get("mode") == mode and doc.selection() is None
            for i in range(30):
                QTest.mouseMove(tool.canvas, pos + QtCore.QPoint(30 - i, (i % 3) - 1))
                QTest.qWait(10)
            QTest.mousePress(tool.canvas, QtCore.Qt.MouseButton.LeftButton, pos=pos)
            # QTest.mouseMove sends a move without buttons; a hand holds the button
            jitter = QtCore.QPointF(pos + QtCore.QPoint(2, 1))
            QtWidgets.QApplication.sendEvent(tool.canvas, QtGui.QMouseEvent(
                QtCore.QEvent.Type.MouseMove, jitter, QtCore.QPointF(tool.canvas.mapToGlobal(jitter.toPoint())),
                QtCore.Qt.MouseButton.NoButton, QtCore.Qt.MouseButton.LeftButton,
                QtCore.Qt.KeyboardModifier.NoModifier))
            QTest.mouseRelease(tool.canvas, QtCore.Qt.MouseButton.LeftButton, pos=pos + QtCore.QPoint(2, 1))
            wait_for(lambda: doc.selection() is not None)
            sel = doc.selection()
            assert bytes(sel.pixelData(50, 50, 1, 1))[0] > 128
            assert bytes(sel.pixelData(150, 50, 1, 1))[0] == 0
            print("Hand-like click passed", mode, sel.x(), sel.y(), sel.width(), sel.height(), flush=True)
            tool.finish()  # (no prompt markers in the screenshot)
            ants = ants_on_square_edge()
            print("Marching ants pixels", mode, ants, flush=True)
            assert ants > 20, ants
        # Where the preview is drawn on screen: over exactly the pixels that
        # get selected, i.e. its edge is where Krita draws the marching ants.
        def grab():
            QTest.qWait(600)
            top = tool.canvas.mapToGlobal(QtCore.QPoint(0, 0))
            pix = QtWidgets.QApplication.primaryScreen().grabWindow(
                0, top.x(), top.y(), tool.canvas.width(), tool.canvas.height())
            return pix.toImage(), pix.devicePixelRatio()

        def differs(a, b, q):
            ca, cb = a.pixelColor(q), b.pixelColor(q)
            return max(abs(ca.red() - cb.red()), abs(ca.green() - cb.green()), abs(ca.blue() - cb.blue())) > 12

        def along(start, stop, fixed, horizontal):
            step = 1 if stop > start else -1
            for i in range(start, stop + step, step):
                yield i, (QtCore.QPoint(i, fixed) if horizontal else QtCore.QPoint(fixed, i))

        def median(values):
            values = sorted(v for v in values if v is not None)
            return values[len(values) // 2] if values else None

        QTest.mouseMove(tool.canvas, pos + QtCore.QPoint(250, 250))
        tool.overlay.hide()
        ants_img, dpr = grab()
        sel = doc.selection()
        box = (sel.x(), sel.y(), sel.x() + sel.width(), sel.y() + sel.height())
        doc.setSelection(None)
        plain, _ = grab()
        tool.overlay.show()
        tool._hover = None
        QTest.mouseMove(tool.canvas, pos)
        wait_for(lambda: tool.hover_view() is not None)
        shown_img, _ = grab()
        xf = tool.image_to_widget()

        def dev(ix, iy):
            q = xf.map(QtCore.QPointF(ix, iy))
            return int(q.x() * dpr), int(q.y() * dpr)

        edges = []
        # From inside the square (image 30 px in from each edge) out to 12
        # image px beyond it, on many lines across the edge: the ants are the
        # first change (they are dashed, hence many lines), the preview's
        # edge the last pixel it tints.  Outside the square Krita 6 may put
        # its selection action bar, so nothing there is taken for ants.
        for side in ("left", "right", "top", "bottom"):
            horizontal = side in ("left", "right")
            a_found, p_found = [], []
            for t in range(32, 69, 3):
                if side == "left":
                    (x0, y0), (x1, _), fixed = dev(50, t), dev(8, t), dev(50, t)[1]
                    start, stop = x0, x1
                elif side == "right":
                    (x0, y0), (x1, _), fixed = dev(50, t), dev(92, t), dev(50, t)[1]
                    start, stop = x0, x1
                elif side == "top":
                    (x0, y0), (_, y1), fixed = dev(t, 50), dev(t, 8), dev(t, 50)[0]
                    start, stop = y0, y1
                else:
                    (x0, y0), (_, y1), fixed = dev(t, 50), dev(t, 92), dev(t, 50)[0]
                    start, stop = y0, y1
                a = p = None
                for i, q in along(start, stop, fixed, horizontal):
                    if not plain.rect().contains(q):
                        break
                    if a is None and differs(ants_img, plain, q):
                        a = i
                    if differs(shown_img, plain, q):
                        p = i
                a_found.append(a)
                p_found.append(p)
            edges.append((side, median(a_found), median(p_found)))
        print("Canvas geometry", tool.canvas.size(), tool.canvas.mapToGlobal(QtCore.QPoint(0, 0)),
              "grab", plain.size(), "screen", QtWidgets.QApplication.primaryScreen().geometry(),
              "square", dev(20, 20), dev(80, 80), flush=True)
        # Where the selection's edge maps to on screen: the preview must end
        # there on every side, and Krita's ants must be drawn there too (a
        # side may lack visible ants: Krita 6 puts its selection action bar
        # under the selection, and at 150% the bottom ants may not show).
        x0, y0, x1, y1 = box
        expected = {"left": dev(x0, 50)[0], "right": dev(x1, 50)[0], "top": dev(50, y0)[1], "bottom": dev(50, y1)[1]}
        tol = max(2, int(dpr * 2))
        edges = [(side, expected[side], a, p) for side, a, p in edges]
        print("Preview edge vs selection edge vs ants (screen px, dpr %s)" % dpr, edges, flush=True)
        assert all(p is not None and abs(p - e) <= tol for _, e, a, p in edges), edges
        assert sum(a is not None and abs(a - e) <= tol for _, e, a, p in edges) >= 3, edges
        panel.mode.group.button(panel.mode.findData("object")).click()
        QTest.mouseClick(panel.operation.group.button(2), QtCore.Qt.MouseButton.LeftButton)
        assert app.readSetting("KisToolSelectBase", "selectionAction", "") == "1"
        QTest.mouseClick(panel.mode.group.button(1), QtCore.Qt.MouseButton.LeftButton)
        QTest.qWait(100)
        print("Option geometry", panel.operation.geometry(), panel.mode.geometry(), panel.grow.geometry(),
              panel.feather.geometry(), panel.tolerance.prefix(), flush=True)
        from sam3_magic_wand.kritaglue import capture_image
        doc = app.activeDocument()
        params, data = capture_image(doc, True, 512, {doc.activeNode().colorLabel()})
        assert data[:3] == bytes([255, 255, 255]) and doc.activeNode().visible()
        print("Label projection passed", flush=True)
        assert panel.boundary.isVisible() and panel.gap.isVisible()
        panel.grow.setValue(3)
        assert panel.dark_stop.isEnabled()
        panel.reset.click()
        print("SAM3 Tool Options visible", panel.size(), flush=True)
        assert not wand or (not wand.isVisible() and not wand.isChecked())
        assert tool.active and button.isChecked() and not native.isChecked()
        assert same_cursor(tool.canvas.cursor(), wand_cursor(tool._hover_mods_op))
        QTest.mouseClick(native, QtCore.Qt.MouseButton.LeftButton)
        QTest.qWait(100)
        assert options.widget() is original and not original.isHidden()
        assert not tool.active and not button.isChecked() and native.isChecked()
        print("Krita toolbox smoke test passed", flush=True)
    except BaseException:
        traceback.print_exc()
        os._exit(1)
    os._exit(0)


QtCore.QTimer.singleShot(6000, check_toolbox)
