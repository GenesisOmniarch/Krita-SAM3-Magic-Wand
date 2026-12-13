"""Transparent widget on top of Krita's canvas.

It never receives input (``WA_TransparentForMouseEvents``) and only draws
what Krita's own selection display cannot show: the hover preview, the
clicked points and boxes, the rubber band while dragging, and a small status
bubble next to the cursor.  The selection itself is a real Krita selection
(marching ants).
"""

from __future__ import annotations

import math
import time

from .qt_compat import QColor, QImage, QPainter, QPen, QPointF, QRectF, Qt, QtGui, QtWidgets

GREEN = QColor(40, 200, 90)
RED = QColor(235, 60, 60)
WHITE = QColor(255, 255, 255)
DARK = QColor(20, 20, 20)

OP_COLOURS = {
    "replace": QColor(30, 150, 255),
    "add": QColor(40, 200, 90),
    "subtract": QColor(235, 60, 60),
    "xor": QColor(190, 105, 255),
    "intersect": QColor(240, 200, 30),
    "refine+": QColor(40, 200, 90),
    "refine-": QColor(235, 60, 60),
}


def tinted(alpha: QImage, color: QColor, opacity: float) -> QImage:
    """Colour an Alpha8 mask image."""
    out = QImage(alpha.width(), alpha.height(), QImage.Format.Format_ARGB32_Premultiplied)
    c = QColor(color)
    c.setAlphaF(max(0.0, min(1.0, opacity)))
    out.fill(c)
    p = QPainter(out)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    p.drawImage(0, 0, alpha)
    p.end()
    return out


class Overlay(QtWidgets.QWidget):
    def __init__(self, tool, canvas):
        super().__init__(canvas)
        self.tool = tool
        self.setObjectName("sam3MagicWandOverlay")
        for attr in (
            Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            Qt.WidgetAttribute.WA_NoSystemBackground,
            Qt.WidgetAttribute.WA_TranslucentBackground,
        ):
            self.setAttribute(attr, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(canvas.rect())
        self.show()
        self.raise_()

    def follow_canvas(self) -> None:
        p = self.parentWidget()
        if p is not None and self.geometry() != p.rect():
            self.setGeometry(p.rect())
        self.raise_()

    # -- painting ---------------------------------------------------------------

    def paintEvent(self, _ev):
        t = self.tool
        xf = t.image_to_widget()
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if xf is not None:
                self._paint_hover(p, xf)
                self._paint_prompts(p, xf)
                self._paint_drag(p, xf)
            self._paint_status(p)
        finally:
            p.end()

    def _paint_hover(self, p: QPainter, xf) -> None:
        h = self.tool.hover_view()
        if not h:
            return
        p.save()
        p.setTransform(xf)
        target = QRectF(h["x"], h["y"], h["w"], h["h"])
        # the preview is the selection pixel for pixel: show its pixels as
        # they are when zoomed in, smooth them only when zoomed out
        zoomed_out = math.hypot(xf.m11(), xf.m12()) < 1.0
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, zoomed_out)
        p.drawImage(target, h["fill"])
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        if h.get("edge") is not None:
            p.drawImage(target, h["edge"])
        p.restore()

    def _marker(self, p: QPainter, pt: QPointF, positive: bool, active: bool, diamond: bool = False) -> None:
        r = 5.5 if active else 4.0
        p.setOpacity(1.0 if active else 0.55)
        p.setPen(QPen(DARK, 3.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        self._shape(p, pt, r + 1.0, diamond)
        p.setPen(QPen(WHITE, 1.5))
        p.setBrush(GREEN if positive else RED)
        self._shape(p, pt, r, diamond)
        # +/- glyph
        p.setPen(QPen(WHITE, 1.6))
        p.drawLine(QPointF(pt.x() - r * 0.5, pt.y()), QPointF(pt.x() + r * 0.5, pt.y()))
        if positive:
            p.drawLine(QPointF(pt.x(), pt.y() - r * 0.5), QPointF(pt.x(), pt.y() + r * 0.5))
        p.setOpacity(1.0)

    @staticmethod
    def _shape(p, pt, r, diamond):
        if diamond:
            poly = QtGui.QPolygonF([QPointF(pt.x(), pt.y() - r * 1.3), QPointF(pt.x() + r * 1.3, pt.y()),
                                    QPointF(pt.x(), pt.y() + r * 1.3), QPointF(pt.x() - r * 1.3, pt.y())])
            p.drawPolygon(poly)
        else:
            p.drawEllipse(pt, r, r)

    def _box(self, p: QPainter, xf, box, colour: QColor, active: bool) -> None:
        x0, y0, x1, y1 = box[:4]
        poly = xf.map(QtGui.QPolygonF(QRectF(QPointF(x0, y0), QPointF(x1, y1)).normalized()))
        p.setOpacity(1.0 if active else 0.55)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(DARK, 3.0))
        p.drawPolygon(poly)
        pen = QPen(colour, 1.5, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.drawPolygon(poly)
        p.setOpacity(1.0)

    def _paint_prompts(self, p: QPainter, xf) -> None:
        s = self.tool.session
        if s is None:
            return
        active_id = s.doc.active_id
        for o in s.doc.objects:
            active = o["id"] == active_id
            col = OP_COLOURS.get(o["op"], WHITE)
            if o["type"] == "points":
                if o.get("box"):
                    self._box(p, xf, o["box"], col, active)
                if o.get("method", "points") != "points":
                    continue  # colour wands: no SAM3 prompt points to show
                for x, y, lab in o["points"]:
                    self._marker(p, xf.map(QPointF(x, y)), lab == 1, active)
            else:
                for b in o.get("boxes") or []:
                    self._box(p, xf, b, col if (len(b) < 5 or b[4]) else RED, active)
                for x, y, lab in o.get("seed_points") or []:
                    self._marker(p, xf.map(QPointF(x, y)), lab == 1, active, diamond=True)

    def _paint_drag(self, p: QPainter, xf) -> None:
        d = self.tool.drag_view()
        if not d:
            return
        self._box(p, xf, d["box"], OP_COLOURS.get(d["op"], WHITE), True)

    def _paint_status(self, p: QPainter) -> None:
        text, kind, pos = self.tool.bubble()
        if not text or pos is None:
            return
        f = p.font()
        f.setPointSizeF(max(8.0, f.pointSizeF() * 0.95))
        p.setFont(f)
        fm = QtGui.QFontMetrics(f)
        lines = text.split("\n")[:4]
        tw = max(fm.horizontalAdvance(ln) if hasattr(fm, "horizontalAdvance") else fm.width(ln) for ln in lines)
        th = fm.height() * len(lines)
        spin = kind == "busy"
        pad = 6
        w = tw + pad * 2 + (18 if spin else 0)
        h = max(th, 14) + pad * 2
        x = pos.x() + 18
        y = pos.y() + 18
        if x + w > self.width():
            x = max(0, pos.x() - 18 - w)
        if y + h > self.height():
            y = max(0, pos.y() - 18 - h)
        box = QRectF(x, y, w, h)
        p.setOpacity(1.0)
        p.setPen(Qt.PenStyle.NoPen)
        bg = QColor(30, 30, 30, 215) if kind != "error" else QColor(140, 25, 25, 230)
        p.setBrush(bg)
        p.drawRoundedRect(box, 5, 5)
        tx = x + pad
        if spin:
            c = QPointF(x + pad + 7, y + h / 2.0)
            a0 = (time.monotonic() * 360.0) % 360.0
            p.setPen(QPen(QColor(120, 190, 255), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(c.x() - 6, c.y() - 6, 12, 12), int(-a0 * 16), int(270 * 16))
            tx += 18
        p.setPen(WHITE)
        for i, ln in enumerate(lines):
            p.drawText(QPointF(tx, y + pad + fm.ascent() + i * fm.height()), ln)


def distance(a: QPointF, b: QPointF) -> float:
    return math.hypot(a.x() - b.x(), a.y() - b.y())
