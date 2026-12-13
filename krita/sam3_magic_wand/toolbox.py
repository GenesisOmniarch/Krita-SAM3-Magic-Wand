"""A selectable SAM3 button in Krita's scrolling selection-tool grid."""

from functools import partial
from weakref import ref

from .i18n import _
from .icon import wand_icon
from .kritaglue import SAM3_BUTTON_ID
from .qt_compat import QEvent, Qt, QtCore, QTimer, QtWidgets

ET = QEvent.Type


class _SelectionButton(QtWidgets.QToolButton):
    """Krita's private SectionLayout rejects addWidget. Use the next grid cell
    in the same scrolling widget, outside the section's native clipping mask.
    """

    def __init__(self, main, grid, section, tool):
        from .docker import ToolOptions

        super().__init__(grid)
        self._tool = tool
        self._options = ToolOptions(main, tool)
        self._section = section
        self._previous = None
        self._group = grid.findChild(QtWidgets.QButtonGroup)
        self._placing = False
        self._minimum = grid.minimumSize()
        self.setObjectName(SAM3_BUTTON_ID)
        self.setIcon(wand_icon())
        self.setToolTip(_("SAM3 Magic Wand"))
        self.setAccessibleName(self.toolTip())
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCheckable(True)
        self.setAutoRaise(True)
        self.clicked.connect(self._select)
        tool.activeChanged.connect(self._sync)
        self._sync(tool.active)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._place)
        # Krita can reset navigation to its original row without resizing the
        # selection section (e.g. when the first document finishes loading).
        layout = grid.layout()
        sections = [layout.itemAt(i).widget() for i in range(layout.count())]
        for w in [grid, *sections, *section.findChildren(QtWidgets.QToolButton)]:
            w.installEventFilter(self)
        self._place()

    def eventFilter(self, obj, ev):
        if not self._placing and ev.type() in (ET.Show, ET.Hide, ET.Move, ET.Resize, ET.LayoutRequest):
            self._timer.start(0)
        return False

    def _place(self):
        self._placing = True
        try:
            self._position()
        finally:
            self._placing = False

    def _position(self):
        grid = self.parentWidget()
        layout = grid.layout()
        # Recompute original geometry so successive relayouts never accumulate offsets.
        layout.setGeometry(grid.rect())
        vertical = layout.hasHeightForWidth()
        rtl = grid.isRightToLeft()
        buttons = [b for b in self._section.findChildren(QtWidgets.QToolButton) if not b.isHidden()]
        if not buttons:
            self.hide()
            return
        def order(b):
            r = b.geometry()
            x = -r.x() if rtl else r.x()
            return (r.y(), x) if vertical else (x, r.y())

        last = max(buttons, key=order)
        if self.iconSize() != last.iconSize():
            self.setIconSize(last.iconSize())
        cell = QtCore.QRect(last.mapTo(grid, QtCore.QPoint()), last.size())
        dx = -cell.width() if rtl else cell.width()
        dy = cell.height()
        slot = cell.translated(dx, 0) if vertical else cell.translated(0, dy)
        sections = [layout.itemAt(i).widget() for i in range(layout.count())]
        sections = [w for w in sections if w is not None and not w.size().isEmpty()]
        following = sections[sections.index(self._section) + 1:]
        occupied = any(slot.intersects(b.geometry().translated(w.pos()))
                       for w in following for b in w.findChildren(QtWidgets.QToolButton) if not b.isHidden())
        if not grid.rect().contains(slot) or occupied:
            # A full row needs one extra cell before the navigation section.
            # Compact mode may share the last row with navigation. Keep that row intact.
            end = self._section.geometry()
            if any(w.geometry().intersects(end) for w in following):
                end = following[-1].geometry()
                following = []
            if vertical:
                slot.moveTopLeft(QtCore.QPoint(grid.width() - cell.width() if rtl else 0, end.bottom() + 1))
            else:
                slot.moveTopLeft(QtCore.QPoint(end.left() + dx if rtl else end.right() + 1, 0))
            for w in following:
                w.move(w.x() + (0 if vertical else dx), w.y() + (dy if vertical else 0))
        # Let the native scroll area include any extra row in its scroll range.
        bounds = QtCore.QRect(slot)
        for w in sections:
            bounds = bounds.united(w.geometry())
        minimum = QtCore.QSize(self._minimum)
        if vertical:
            minimum.setHeight(max(minimum.height(), bounds.bottom() + 1))
        else:
            minimum.setWidth(max(minimum.width(), bounds.width()))
        if grid.minimumSize() != minimum:
            grid.setMinimumSize(minimum)
            self._timer.start(0)
        self.setGeometry(slot)
        self.show()
        self.raise_()

    def _select(self):
        self._tool.set_active(True)
        if self._options.dock is None or not self._options.dock.isVisible():
            self._options.show()
        self.setChecked(True)

    def _sync(self, on):
        # Join the exclusive group only while selected. Restore the visual
        # selection on cancellation without triggering a native tool action.
        group = self._group
        if group is not None and group.exclusive():
            if on:
                self._previous = group.checkedButton()
                self.setChecked(False)
                group.addButton(self)
            elif self.group() is group:
                group.removeButton(self)
                if group.checkedButton() is None and self._previous in group.buttons():
                    self._previous.setChecked(True)
                self._previous = None
        self.setChecked(on)
        if on and self._options.main.isActiveWindow():
            self._options.show()
        elif not on:
            self._options.restore()


def _forget_button(buttons_ref, button_ref, *_):
    # Qt can emit destroyed while Python is collecting the whole window.
    buttons, button = buttons_ref(), button_ref()
    if buttons is not None and button is not None:
        buttons.discard(button)


def schedule_install(main, tool):
    if main is None or main.findChild(QTimer, SAM3_BUTTON_ID + "_install") is not None:
        return
    # Do not time out while Krita loads resources or waits for the first document.
    timer = QTimer(main)
    timer.setObjectName(SAM3_BUTTON_ID + "_install")
    timer.setInterval(300)

    def install():
        # Anchor to the section itself. No particular native tool has to exist.
        section = main.findChild(QtWidgets.QWidget, "5 Krita/Select")
        if section is None or not section.findChildren(QtWidgets.QToolButton):
            return
        grid = section.parentWidget()
        if grid is None or grid.layout() is None:
            return
        if not any(grid.layout().itemAt(i).widget() is section for i in range(grid.layout().count())):
            return
        if grid.findChild(QtWidgets.QToolButton, SAM3_BUTTON_ID) is None:
            # Krita owns the C++ grid. Without a Python reference the SIP
            # wrapper can die, leaving an inert plain QToolButton behind.
            button = _SelectionButton(main, grid, section, tool)
            tool.toolbox_buttons.add(button)
            button.destroyed.connect(partial(_forget_button, ref(tool.toolbox_buttons), ref(button)))
        timer.stop()
        timer.deleteLater()

    timer.timeout.connect(install)
    timer.start()
