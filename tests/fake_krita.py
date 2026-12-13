"""A small stand-in for Krita's ``krita`` Python module (libkis).

Only what the plug-in uses is implemented, with the same names and
semantics as libkis, so that the tool can be driven end to end with real Qt
events in an offscreen QApplication.
"""

from __future__ import annotations

import types

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets


class Selection:
    shape = (1, 1)  # set by the test (document size)

    def __init__(self, parent=None):
        self.a = np.zeros(Selection.shape, np.uint8)

    def duplicate(self):
        s = Selection()
        s.a = self.a.copy()
        return s

    def setPixelData(self, data, x, y, w, h):
        arr = np.frombuffer(bytes(data), np.uint8).reshape(h, w)
        H, W = self.a.shape
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(W, x + w), min(H, y + h)
        self.a[y0:y1, x0:x1] = arr[y0 - y : y1 - y, x0 - x : x1 - x]

    def pixelData(self, x, y, w, h):
        return QtCore.QByteArray(self.a[y : y + h, x : x + w].tobytes())

    def add(self, o):
        self.a = np.maximum(self.a, o.a)

    def subtract(self, o):
        self.a = (self.a.astype(np.uint16) * (255 - o.a) // 255).astype(np.uint8)

    def intersect(self, o):
        self.a = np.minimum(self.a, o.a)

    def symmetricdifference(self, o):
        self.a = np.abs(self.a.astype(np.int16) - o.a).astype(np.uint8)

    def _bbox(self):
        ys, xs = np.nonzero(self.a)
        if ys.size == 0:
            return (0, 0, 0, 0)
        return (int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))

    def x(self):
        return self._bbox()[0]

    def y(self):
        return self._bbox()[1]

    def width(self):
        return self._bbox()[2]

    def height(self):
        return self._bbox()[3]


class Node:
    def __init__(self, doc, uid):
        self.doc = doc
        self.uid = QtCore.QUuid.createUuid() if uid is None else uid

    def uniqueId(self):
        return self.uid

    def colorModel(self):
        return "RGBA"

    def colorDepth(self):
        return "U8"

    def projectionPixelData(self, x, y, w, h):
        return QtCore.QByteArray(self.doc.rgba[y : y + h, x : x + w][..., [2, 1, 0, 3]].tobytes())

    def thumbnail(self, w, h):
        return self.doc.thumbnail(w, h)


class Document:
    def __init__(self, rgba: np.ndarray):
        self.rgba = np.ascontiguousarray(rgba)
        self._sel = None
        self.set_calls = 0
        self.root = Node(self, None)
        self.layer = Node(self, None)
        Selection.shape = rgba.shape[:2]

    def width(self):
        return self.rgba.shape[1]

    def height(self):
        return self.rgba.shape[0]

    def rootNode(self):
        return self.root

    def activeNode(self):
        return self.layer

    def projection(self, x=0, y=0, w=0, h=0):
        a = np.ascontiguousarray(self.rgba[y : y + h, x : x + w])
        img = QtGui.QImage(a.data, a.shape[1], a.shape[0], a.shape[1] * 4, QtGui.QImage.Format_RGBA8888)
        return img.convertToFormat(QtGui.QImage.Format_ARGB32)

    def thumbnail(self, w, h):
        return self.projection(0, 0, self.width(), self.height()).scaled(w, h, QtCore.Qt.KeepAspectRatio)

    def selection(self):
        return self._sel

    def setSelection(self, sel):
        self.set_calls += 1
        self._sel = sel.duplicate() if sel is not None else None


class View(QtCore.QObject):
    def __init__(self, doc, zoom=2.0, offset=(10.0, 20.0)):
        super().__init__()
        self.doc = doc
        self.zoom = zoom
        self.offset = offset

    def document(self):
        return self.doc

    # flake = points (image px / 2 here, like a 144 dpi image)
    def flakeToImageTransform(self):
        return QtGui.QTransform.fromScale(2.0, 2.0)

    def flakeToCanvasTransform(self):
        return QtGui.QTransform.fromScale(2.0 * self.zoom, 2.0 * self.zoom) * QtGui.QTransform.fromTranslate(*self.offset)


class KisQPainterCanvas(QtWidgets.QWidget):
    """Plays Krita's canvas: records the events that reach it."""

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMouseTracking(True)
        self.received = []

    def event(self, ev):
        if ev.type() in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.KeyPress):
            self.received.append(ev.type())
        return super().event(ev)


class Window(QtCore.QObject):
    activeViewChanged = QtCore.pyqtSignal()

    def __init__(self, view):
        super().__init__()
        self.view = view
        self.main = QtWidgets.QMainWindow()
        self.mdi = QtWidgets.QMdiArea()
        self.main.setCentralWidget(self.mdi)
        self.canvas = KisQPainterCanvas()
        self.sub = self.mdi.addSubWindow(self.canvas)
        self.main.resize(800, 600)
        self.main.show()
        self.sub.showMaximized()
        self.mdi.setActiveSubWindow(self.sub)
        self.toolbox = QtWidgets.QDockWidget("Toolbox")
        self.toolbox.setObjectName("ToolBox")
        self.toolbox_button = QtWidgets.QToolButton()
        self.toolbox.setWidget(self.toolbox_button)
        self.main.addDockWidget(QtCore.Qt.LeftDockWidgetArea, self.toolbox)

    def qwindow(self):
        return self.main

    def activeView(self):
        return self.view

    def createAction(self, name, text="", menu="tools/scripts"):
        a = QtWidgets.QAction(text, self.main)
        a.setObjectName(name)
        return a


class Krita(QtCore.QObject):
    _inst = None

    def __init__(self):
        super().__init__()
        self.window = None
        self.settings = {}
        self._actions = {}
        for name in ("KisToolSelectContiguous", "KritaShape/KisToolBrush", "edit_undo"):
            a = QtWidgets.QAction(name)
            a.setObjectName(name)
            self._actions[name] = a
        self.triggered = []
        for name, a in self._actions.items():
            a.triggered.connect(lambda *_x, n=name: self.triggered.append(n))

    @classmethod
    def instance(cls):
        if cls._inst is None:
            cls._inst = Krita()
        return cls._inst

    def activeWindow(self):
        return self.window

    def actions(self):
        return list(self._actions.values())

    def action(self, name):
        return self._actions.get(name)

    extensions = []
    dock_factories = []

    def addExtension(self, ext):
        Krita.extensions.append(ext)

    def addDockWidgetFactory(self, f):
        Krita.dock_factories.append(f)

    def readSetting(self, group, name, default):
        return self.settings.get((group, name), default)

    def writeSetting(self, group, name, value):
        self.settings[(group, name)] = value


class Extension(QtCore.QObject):
    def __init__(self, parent=None):
        super().__init__(parent)


class DockWidget(QtWidgets.QDockWidget):
    pass


class DockWidgetFactoryBase:
    DockRight = 4


class DockWidgetFactory:
    def __init__(self, *a):
        self.args = a


def install():
    import sys

    m = types.ModuleType("krita")
    for k, v in dict(
        Selection=Selection,
        Krita=Krita,
        Extension=Extension,
        DockWidget=DockWidget,
        DockWidgetFactory=DockWidgetFactory,
        DockWidgetFactoryBase=DockWidgetFactoryBase,
    ).items():
        setattr(m, k, v)
    sys.modules["krita"] = m
    return m
