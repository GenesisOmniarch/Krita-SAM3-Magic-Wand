"""PyQt5 (Krita 5.x) / PyQt6 (Krita 6.x) compatibility.

Krita loads exactly one PyQt flavour; importing the other one could crash, so
the flavour that is already loaded wins.  Only scoped enum names
(``Qt.MouseButton.LeftButton``) are used in the plug-in: they work in both.
"""

from __future__ import annotations

import sys

if "PyQt6" in sys.modules or "PyQt6.QtCore" in sys.modules:
    _order = ("PyQt6", "PyQt5")
else:
    _order = ("PyQt5", "PyQt6")

_err = None
for _name in _order:
    try:
        if _name == "PyQt6":
            from PyQt6 import QtCore, QtGui, QtWidgets  # noqa: F401
            from PyQt6.QtCore import pyqtSignal  # noqa: F401
        else:
            from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: F401
            from PyQt5.QtCore import pyqtSignal  # noqa: F401
        QT_API = _name
        break
    except ImportError as exc:  # pragma: no cover - depends on the host
        _err = exc
else:  # pragma: no cover
    raise ImportError(f"PyQt5 or PyQt6 is required: {_err}")

QT6 = QT_API == "PyQt6"

Qt = QtCore.Qt
QEvent = QtCore.QEvent
QPointF = QtCore.QPointF
QRectF = QtCore.QRectF
QTimer = QtCore.QTimer
QObject = QtCore.QObject
QByteArray = QtCore.QByteArray
QImage = QtGui.QImage
QColor = QtGui.QColor
QPainter = QtGui.QPainter
QPen = QtGui.QPen
QTransform = QtGui.QTransform
QMouseEvent = QtGui.QMouseEvent


def event_pos(ev) -> QPointF:
    """Position of a mouse/tablet event in the receiving widget's coordinates."""
    if hasattr(ev, "position"):
        try:
            return QPointF(ev.position())
        except TypeError:
            pass
    if hasattr(ev, "posF"):  # Qt 5 tablet events
        return QPointF(ev.posF())
    if hasattr(ev, "localPos"):  # Qt 5 mouse events
        return QPointF(ev.localPos())
    return QPointF(ev.pos())


def is_synthesized_mouse(ev) -> bool:
    """True for mouse events Qt/the OS made up from tablet or touch input."""
    src = getattr(ev, "source", None)
    if src is None:
        return False
    try:
        return src() != Qt.MouseEventSource.MouseEventNotSynthesized
    except Exception:
        return False


def image_bytes(img) -> bytes:
    """Raw bytes of a QImage (including any row padding)."""
    n = img.sizeInBytes() if hasattr(img, "sizeInBytes") else img.byteCount()
    ptr = img.constBits()
    try:
        ptr.setsize(n)
    except AttributeError:  # pragma: no cover
        pass
    return bytes(ptr.asstring(n)) if hasattr(ptr, "asstring") else bytes(ptr)


def class_name(obj) -> str:
    try:
        return obj.metaObject().className()
    except Exception:
        return ""


def exec_(obj, *args):
    return obj.exec(*args) if hasattr(obj, "exec") else obj.exec_(*args)
