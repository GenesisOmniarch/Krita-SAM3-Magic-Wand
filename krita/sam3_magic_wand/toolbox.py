"""Place SAM3 alongside Krita's tool grid in the existing Toolbox dock."""

from .i18n import _
from .kritaglue import SAM3_BUTTON_ID
from .qt_compat import Qt, QTimer, QtWidgets


class _ToolboxContents(QtWidgets.QWidget):
    """Keep Krita's scroll area intact. Its private grid rejects addWidget."""

    def __init__(self, dock, grid, tool):
        super().__init__(dock)
        self._tool = tool
        self._previous = None
        self._group = grid.findChild(QtWidgets.QButtonGroup)
        self._layout = QtWidgets.QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(1)
        self.button = QtWidgets.QToolButton(self)
        self.button.setObjectName(SAM3_BUTTON_ID)
        self.button.setText("SAM3")
        self.button.setToolTip(_("SAM3 Magic Wand"))
        self.button.setAccessibleName(_("SAM3 Magic Wand"))
        self.button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.button.setCheckable(True)
        self.button.setAutoRaise(True)
        self.button.clicked.connect(self._select)
        self._layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignCenter)
        self._orient(dock.size())
        dock.setWidget(self)
        self._layout.addWidget(grid, 1)
        grid.show()
        self.show()
        tool.activeChanged.connect(self._sync)
        self._sync(tool.active)

    def _orient(self, size):
        direction = QtWidgets.QBoxLayout.Direction
        self._layout.setDirection(direction.LeftToRight if size.width() > size.height() else direction.TopToBottom)

    def resizeEvent(self, event):
        self._orient(event.size())
        super().resizeEvent(event)

    def _select(self):
        self._tool.set_active(True)
        self.button.setChecked(True)

    def _sync(self, on):
        # Join the exclusive group only while selected. Restore the visual
        # selection on cancellation without triggering a native tool action.
        group = self._group
        if group is not None and group.exclusive():
            if on:
                self._previous = group.checkedButton()
                self.button.setChecked(False)
                group.addButton(self.button)
            elif self.button.group() is group:
                group.removeButton(self.button)
                if group.checkedButton() is None and self._previous in group.buttons():
                    self._previous.setChecked(True)
                self._previous = None
        self.button.setChecked(on)


def schedule_install(main, tool):
    if main is None:
        return
    timer = QTimer(main)
    timer.setInterval(150)
    attempts = 0

    def install():
        nonlocal attempts
        attempts += 1
        dock = main.findChild(QtWidgets.QDockWidget, "ToolBox")
        if dock is not None and dock.widget() is not None:
            if not dock.findChild(QtWidgets.QToolButton, SAM3_BUTTON_ID):
                _ToolboxContents(dock, dock.widget(), tool)
        elif attempts < 30:
            return
        timer.stop()
        timer.deleteLater()

    timer.timeout.connect(install)
    timer.start()
