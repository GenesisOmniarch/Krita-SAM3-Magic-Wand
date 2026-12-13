"""Krita-style controls for a pixel selection tool, independent of the active native tool."""
from .i18n import _
from .icon import wand_icon
from .qt_compat import Qt, QtCore, QtGui, QtWidgets, event_pos, pyqtSignal


def native(text, context="", fallback=None):
    """Use Krita's own translations, including context-dependent labels."""
    try:
        from krita import Krita
        translated = Krita.krita_i18nc(context, text) if context else Krita.krita_i18n(text)
        if translated and translated != text:
            return translated
    except (ImportError, AttributeError):
        pass
    return _(fallback or text)


def icon_button(name, title, fallback):
    b = QtWidgets.QToolButton()
    b.setObjectName(name)
    b.setToolTip(title)
    b.setAccessibleName(title)
    b.setCheckable(True)
    b.setAutoRaise(True)
    b.setIconSize(QtCore.QSize(18, 18))
    b.setText(fallback)
    if name == "sam3-object":
        b.setIcon(wand_icon())
    elif name == "sam3-similar":
        pixmap = QtGui.QPixmap(36, 36)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(pixmap)
        icon = wand_icon()
        icon.paint(painter, QtCore.QRect(0, 0, 24, 24))
        icon.paint(painter, QtCore.QRect(12, 12, 24, 24))
        painter.end()
        b.setIcon(QtGui.QIcon(pixmap))
    else:
        try:
            from krita import Krita
            b.setIcon(Krita.instance().icon(name))
        except (ImportError, AttributeError, TypeError):
            pass
    return b


class Strip(QtWidgets.QWidget):
    currentIndexChanged = pyqtSignal(int)

    def __init__(self, choices):
        super().__init__()
        self.keys = []
        self.group = QtWidgets.QButtonGroup(self)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for i, (key, icon, title, fallback) in enumerate(choices):
            self.keys.append(key)
            button = icon_button(icon, title, fallback)
            self.group.addButton(button, i)
            layout.addWidget(button)
            button.toggled.connect(lambda on, idx=i: self.currentIndexChanged.emit(idx) if on else None)
        self.setCurrentIndex(0)

    def count(self):
        return len(self.keys)

    def itemData(self, index):
        return self.keys[index]

    def currentData(self):
        return self.keys[self.group.checkedId()]

    def findData(self, key):
        return self.keys.index(key) if key in self.keys else -1

    def setCurrentIndex(self, index):
        self.group.button(index).setChecked(True)


def section(layout, key, title, controls=None):
    if layout.count():
        line = QtWidgets.QFrame()
        line.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        line.setFrameShadow(QtWidgets.QFrame.Shadow.Sunken)
        layout.addWidget(line)
    label = QtWidgets.QLabel(title)
    label.setObjectName("section" + key)
    if controls is None:
        layout.addWidget(label)
    else:
        row = QtWidgets.QFormLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        row.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        row.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        row.addRow(label, controls)
        layout.addLayout(row)


class SliderSpin(QtWidgets.QDoubleSpinBox):
    """Drag to adjust the soft range. Right click for direct numeric input."""
    def __init__(self, prefix, low, high, suffix="", soft=None, decimals=0):
        super().__init__()
        self.soft = soft or (low, high)
        self.setDecimals(decimals)
        self.setRange(low, high)
        self.setPrefix(prefix)
        self.setSuffix(suffix)
        self.setAccessibleName(prefix.rstrip(": ："))
        self.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.setKeyboardTracking(False)
        self.lineEdit().setStyleSheet("QLineEdit {background-color: transparent;}")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.lineEdit().setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._dragging = False
        self.editingFinished.connect(self._end_edit)
        self.valueChanged.connect(lambda _: self.update())

    def _end_edit(self):
        self.lineEdit().setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.update()

    def _drag(self, event):
        lo, hi = self.soft
        ratio = max(0, min(1, event_pos(event).x() / max(1, self.width() - 1)))
        self.setValue(round(lo + ratio * (hi - lo)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.lineEdit().setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
            self.setFocus()
            self.selectAll()
            self.update()
        elif event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag(event)
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._drag(event)
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging:
            self._dragging = False
            self._drag(event)
        else:
            super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.lineEdit().testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents):
            return
        # The line edit paints the centered text over the fill.
        painter = QtGui.QPainter(self)
        rect = self.rect().adjusted(2, 2, -2, -2)
        low, high = self.soft
        rect.setWidth(round(rect.width() * min(1, max(0, (self.value() - low) / (high - low)))))
        color = self.palette().highlight().color()
        color.setAlpha(125)
        painter.fillRect(rect, color)
        painter.end()
