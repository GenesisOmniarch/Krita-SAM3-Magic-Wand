"""Run inside a disposable Krita profile with an image open (see release tests)."""
import os
import traceback

from PyQt5 import QtCore, QtWidgets
from PyQt5.QtTest import QTest
from krita import Krita


def check_toolbox():
    try:
        from sam3_magic_wand.tool import get_tool

        app = Krita.instance()
        win = app.activeWindow().qwindow()
        print("Krita", app.version(), flush=True)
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
        tool.client.ensure_started = lambda: None
        options = win.findChild(QtWidgets.QDockWidget, "sharedtooldocker")
        assert options is not None
        original = options.widget()
        QTest.mouseClick(button, QtCore.Qt.LeftButton)
        QTest.qWait(100)
        panel = options.widget().findChild(QtWidgets.QWidget, "sam3_options")
        assert panel is not None and panel.isVisible()
        assert panel.grow.isVisible() and panel.feather.isVisible()
        assert panel.operation.count() == 5 and panel.mode.count() == 4
        panel.mode.setCurrentIndex(panel.mode.findData("boundary"))
        assert panel.boundary.isVisible() and panel.gap.isVisible()
        panel.grow.setValue(3)
        assert panel.dark_stop.isEnabled()
        panel.reset.click()
        print("SAM3 Tool Options visible", panel.size(), flush=True)
        assert not wand or (not wand.isVisible() and not wand.isChecked())
        assert tool.active and button.isChecked() and not native.isChecked()
        QTest.mouseClick(native, QtCore.Qt.LeftButton)
        QTest.qWait(100)
        assert options.widget() is original and not original.isHidden()
        assert not tool.active and not button.isChecked() and native.isChecked()
        print("Krita toolbox smoke test passed", flush=True)
    except BaseException:
        traceback.print_exc()
        os._exit(1)
    os._exit(0)


QtCore.QTimer.singleShot(6000, check_toolbox)
