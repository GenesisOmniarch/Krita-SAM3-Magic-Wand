"""Resolution-independent toolbox icon. No system font or theme assets needed."""

from .qt_compat import Qt, QtCore, QtGui


def wand_icon():
    icon = QtGui.QIcon()
    for size in (16, 20, 22, 24, 32, 48, 64, 128):
        image = QtGui.QPixmap(size, size)
        image.fill(Qt.GlobalColor.transparent)
        p = QtGui.QPainter(image)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.scale(size / 32, size / 32)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#102b43"))
        p.drawRoundedRect(QtCore.QRectF(0, 0, 32, 32), 6, 6)
        pen = QtGui.QPen(QtGui.QColor("#62e9da"), 2)
        pen.setDashPattern([2, 1.4])
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QtCore.QRectF(3, 3, 26, 26), 3, 3)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#ffdc75"))
        star = QtGui.QPainterPath()
        star.moveTo(10, 5)
        star.quadTo(11, 12, 16, 13)
        star.quadTo(11, 14, 10, 21)
        star.quadTo(9, 14, 4, 13)
        star.quadTo(9, 12, 10, 5)
        p.drawPath(star)
        pen = QtGui.QPen(QtGui.QColor("#ffffff"), 3.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        three = QtGui.QPainterPath()
        three.moveTo(17, 10)
        three.cubicTo(24, 4, 29, 15, 20, 16)
        three.cubicTo(29, 16, 25, 28, 16, 23)
        p.drawPath(three)
        p.end()
        icon.addPixmap(image)
    return icon
