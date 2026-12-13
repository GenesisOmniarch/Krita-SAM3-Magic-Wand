"""The canvas cursor of the SAM3 tool: Krita's own magic wand cursor.

Krita ships its tool cursors as Qt resources (KisCursor::load reads
":/<name>"), so the very same images are used here, with the same hotspot,
including the variants Krita's magic wand shows for add / subtract /
intersect / symmetric difference.
"""

from __future__ import annotations

from .qt_compat import QColor, QImage, QPainter, QPen, Qt, QtCore, QtGui

HOTSPOT = (6, 6)  # KisToolSelectContiguous: KisCursor::load("tool_contiguous_selection_cursor.png", 6, 6)
BASE = "tool_contiguous_selection_cursor"
SUFFIX = {"add": "_add", "subtract": "_sub", "intersect": "_inter", "xor": "_symdiff", "refine+": "_add"}

_cache: dict = {}


def _resource(name: str) -> QImage:
    return QImage(":/" + name + ".png")


def _drawn_wand() -> QImage:
    """A plain wand, only for a Krita without the cursor resource."""
    img = QImage(32, 32, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    for colour, width in ((QColor(255, 255, 255), 4.0), (QColor(0, 0, 0), 2.0)):
        p.setPen(QPen(colour, width))
        p.drawLine(QtCore.QPointF(6, 6), QtCore.QPointF(24, 24))
        for a, b in (((6, 1), (6, 11)), ((1, 6), (11, 6))):
            p.drawLine(QtCore.QPointF(*a), QtCore.QPointF(*b))
    p.end()
    return img


def wand_cursor(op: str = "replace") -> QtGui.QCursor:
    suffix = SUFFIX.get(op, "")
    cur = _cache.get(suffix)
    if cur is None:
        img = _resource(BASE + suffix)
        if img.isNull():
            img = _resource(BASE)
        if img.isNull():
            img = _drawn_wand()
        cur = _cache[suffix] = QtGui.QCursor(QtGui.QPixmap.fromImage(img), *HOTSPOT)
    return cur


def same_cursor(a: QtGui.QCursor, b: QtGui.QCursor) -> bool:
    try:
        return a.shape() == b.shape() and a.pixmap().cacheKey() == b.pixmap().cacheKey()
    except Exception:
        return False
