"""Tool options docker (docks inside Krita's main window; no extra window)."""

from __future__ import annotations

from .config import log_path
from .i18n import _
from .qt_compat import Qt, QtCore, QtGui, QtWidgets
from .tool import MagicWandTool

OPS = [("replace", "Replace"), ("add", "Add"), ("subtract", "Subtract"), ("intersect", "Intersect")]


def _spin(minimum, maximum, step, decimals=1, suffix=""):
    s = QtWidgets.QDoubleSpinBox()
    s.setRange(minimum, maximum)
    s.setSingleStep(step)
    s.setDecimals(decimals)
    if suffix:
        s.setSuffix(" " + suffix)
    s.setKeyboardTracking(False)
    return s


class _Collapsible(QtWidgets.QWidget):
    def __init__(self, title: str, expanded: bool = True):
        super().__init__()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.button = QtWidgets.QToolButton()
        self.button.setText(title)
        self.button.setCheckable(True)
        self.button.setChecked(expanded)
        self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.button.setStyleSheet("QToolButton { border: none; font-weight: bold; }")
        self.button.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.body = QtWidgets.QWidget()
        self.form = QtWidgets.QFormLayout(self.body)
        self.form.setContentsMargins(12, 0, 0, 4)
        self.body.setVisible(expanded)
        lay.addWidget(self.button)
        lay.addWidget(self.body)
        self.button.toggled.connect(self._toggle)

    def _toggle(self, on):
        self.body.setVisible(on)
        self.button.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)


class WandPanel(QtWidgets.QWidget):
    """The docker's contents; independent of Krita's DockWidget class so it
    can be tested on its own."""

    def __init__(self, tool: MagicWandTool, parent=None):
        super().__init__(parent)
        self.tool = tool
        self.config = tool.config
        self._updating = False
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(4)

        # on/off + status
        self.toggle = QtWidgets.QPushButton()
        self.toggle.setCheckable(True)
        self.toggle.setMinimumHeight(30)
        self.toggle.toggled.connect(self.tool.set_active)
        outer.addWidget(self.toggle)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        outer.addWidget(self.status)

        # main options
        form = QtWidgets.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        mode_row = QtWidgets.QHBoxLayout()
        self.mode_object = QtWidgets.QRadioButton(_("Object"))
        self.mode_object.setToolTip(_("Click selects the object under the cursor"))
        self.mode_similar = QtWidgets.QRadioButton(_("All similar"))
        self.mode_similar.setToolTip(_("Click selects every object similar to the one under the cursor"))
        mode_row.addWidget(self.mode_object)
        mode_row.addWidget(self.mode_similar)
        mode_row.addStretch(1)
        form.addRow(_("Mode"), mode_row)
        self.mode_object.toggled.connect(lambda on: on and self._set("mode", "object"))
        self.mode_similar.toggled.connect(lambda on: on and self._set("mode", "similar"))

        sens_row = QtWidgets.QHBoxLayout()
        self.sens_slider = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        self.sens_slider.setRange(-100, 100)
        self.sens_slider.setToolTip(_("Larger = the selection spreads further (applies to the current object at once)"))
        self.sens_value = QtWidgets.QLabel()
        self.sens_value.setMinimumWidth(34)
        sens_row.addWidget(self.sens_slider, 1)
        sens_row.addWidget(self.sens_value)
        form.addRow(_("Sensitivity"), sens_row)
        self.sens_slider.valueChanged.connect(self._sens_changed)
        self.sens_slider.sliderReleased.connect(lambda: self._sens_changed(self.sens_slider.value(), final=True))

        self.hover = QtWidgets.QCheckBox(_("Hover preview"))
        self.hover.setToolTip(_("Show the object under the cursor before clicking"))
        self.hover.toggled.connect(lambda on: self._set("hover", on))
        self.sample = QtWidgets.QComboBox()
        self.sample.addItem(_("All visible layers"), "merged")
        self.sample.addItem(_("Active layer"), "layer")
        self.sample.currentIndexChanged.connect(lambda i: self._set("sample", self.sample.itemData(i)))
        form.addRow(self.hover)
        form.addRow(_("Sample"), self.sample)
        outer.addLayout(form)

        # select by description
        desc = _Collapsible(_("Select by description"), True)
        row = QtWidgets.QHBoxLayout()
        self.text = QtWidgets.QLineEdit()
        self.text.setPlaceholderText(_("e.g. person, sky, red car (English)"))
        self.text_op = QtWidgets.QComboBox()
        for key, label in OPS:
            self.text_op.addItem(_(label), key)
        self.text_go = QtWidgets.QPushButton(_("Select"))
        row.addWidget(self.text, 1)
        row.addWidget(self.text_op)
        row.addWidget(self.text_go)
        desc.form.addRow(row)
        score_row = QtWidgets.QHBoxLayout()
        self.score = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        self.score.setRange(5, 95)
        self.score_value = QtWidgets.QLabel()
        score_row.addWidget(self.score, 1)
        score_row.addWidget(self.score_value)
        desc.form.addRow(_("Min. score"), score_row)
        self.text_go.clicked.connect(self._select_text)
        self.text.returnPressed.connect(self._select_text)
        self.score.valueChanged.connect(self._score_changed)
        outer.addWidget(desc)

        # objects of the current session
        objs = _Collapsible(_("Objects"), True)
        self.objects = QtWidgets.QListWidget()
        self.objects.setMaximumHeight(110)
        self.objects.itemClicked.connect(lambda it: self.tool.set_active_object(it.data(Qt.ItemDataRole.UserRole)))
        objs.form.addRow(self.objects)
        btns = QtWidgets.QHBoxLayout()
        self.b_undo = QtWidgets.QToolButton()
        self.b_undo.setText("↶")
        self.b_undo.setToolTip(_("Undo") + " (Ctrl+Z)")
        self.b_redo = QtWidgets.QToolButton()
        self.b_redo.setText("↷")
        self.b_redo.setToolTip(_("Redo") + " (Ctrl+Shift+Z)")
        self.b_delete = QtWidgets.QToolButton()
        self.b_delete.setText(_("Delete"))
        self.b_finish = QtWidgets.QToolButton()
        self.b_finish.setText(_("Finish"))
        self.b_finish.setToolTip("Enter")
        self.b_cancel = QtWidgets.QToolButton()
        self.b_cancel.setText(_("Cancel"))
        self.b_cancel.setToolTip("Esc")
        for b in (self.b_undo, self.b_redo, self.b_delete, self.b_finish, self.b_cancel):
            btns.addWidget(b)
        btns.addStretch(1)
        objs.form.addRow(btns)
        self.b_undo.clicked.connect(self.tool.undo)
        self.b_redo.clicked.connect(self.tool.redo)
        self.b_delete.clicked.connect(self._delete_object)
        self.b_finish.clicked.connect(self.tool.finish)
        self.b_cancel.clicked.connect(self.tool.cancel)
        outer.addWidget(objs)

        # refinement
        ref = _Collapsible(_("Refinement"), False)
        self.antialias = QtWidgets.QCheckBox(_("Antialiasing"))
        self.grow = _spin(-200, 200, 1, 1, _("px"))
        self.feather = _spin(0, 200, 1, 1, _("px"))
        self.fill_holes = QtWidgets.QCheckBox(_("Fill holes"))
        self.min_island = _spin(0, 1_000_000, 16, 0, _("px") + "²")
        self.edge_refine = _spin(0, 64, 1, 0, _("px"))
        self.edge_refine.setToolTip(_("Follow fine edges (hair, fur) of the image"))
        ref.form.addRow(self.antialias)
        ref.form.addRow(_("Grow / shrink"), self.grow)
        ref.form.addRow(_("Feather"), self.feather)
        ref.form.addRow(self.fill_holes)
        ref.form.addRow(_("Remove islands smaller than"), self.min_island)
        ref.form.addRow(_("Edge refine"), self.edge_refine)
        self.antialias.toggled.connect(lambda v: self._set_post("antialias", v))
        self.fill_holes.toggled.connect(lambda v: self._set_post("fill_holes", v))
        for key in ("grow", "feather", "min_island", "edge_refine"):
            getattr(self, key).valueChanged.connect(lambda v, k=key: self._set_post(k, float(v)))
        outer.addWidget(ref)

        # engine
        eng = _Collapsible(_("Engine"), False)
        self.python = QtWidgets.QLineEdit()
        self.python.setPlaceholderText(_("(auto)"))
        self.checkpoint = QtWidgets.QLineEdit()
        self.checkpoint.setPlaceholderText(_("(auto)"))
        self.max_side = QtWidgets.QSpinBox()
        self.max_side.setRange(512, 16384)
        self.max_side.setSingleStep(512)
        self.max_side.setSuffix(" " + _("px"))
        self.mock = QtWidgets.QCheckBox(_("Test engine without a model (colour wand)"))
        eng.form.addRow(_("Python of the SAM 3.1 environment"), self.python)
        eng.form.addRow(_("Checkpoint (sam3.1_multiplex.pt)"), self.checkpoint)
        eng.form.addRow(_("Max. image side sent to the model"), self.max_side)
        eng.form.addRow(self.mock)
        erow = QtWidgets.QHBoxLayout()
        self.b_restart = QtWidgets.QPushButton(_("Restart engine"))
        self.b_log = QtWidgets.QPushButton(_("Show log"))
        erow.addWidget(self.b_restart)
        erow.addWidget(self.b_log)
        erow.addStretch(1)
        eng.form.addRow(erow)
        self.python.editingFinished.connect(lambda: self._set("python", self.python.text().strip()))
        self.checkpoint.editingFinished.connect(lambda: self._set("checkpoint", self.checkpoint.text().strip()))
        self.max_side.valueChanged.connect(lambda v: self._set("max_side", int(v)))
        self.mock.toggled.connect(lambda on: self._set("engine", "mock" if on else "sam3.1"))
        self.b_restart.clicked.connect(self.tool.restart_engine)
        self.b_log.clicked.connect(self._open_log)
        outer.addWidget(eng)

        # help
        hlp = _Collapsible(_("Help"), False)
        help_label = QtWidgets.QLabel(_("Help text"))
        help_label.setWordWrap(True)
        hlp.form.addRow(help_label)
        outer.addWidget(hlp)
        outer.addStretch(1)

        tool.activeChanged.connect(self._sync_active)
        tool.sessionChanged.connect(self._sync_session)
        tool.statusChanged.connect(self._sync_status)
        self.load()

    # -- sync -----------------------------------------------------------------

    def load(self) -> None:
        c = self.config
        self._updating = True
        try:
            (self.mode_similar if c.get("mode") == "similar" else self.mode_object).setChecked(True)
            self.hover.setChecked(c.get("hover"))
            self.sample.setCurrentIndex(max(0, self.sample.findData(c.get("sample"))))
            self.score.setValue(int(round(c.get("min_score") * 100)))
            self.score_value.setText(f"{c.get('min_score'):.2f}")
            self.antialias.setChecked(c.get("antialias"))
            self.grow.setValue(c.get("grow"))
            self.feather.setValue(c.get("feather"))
            self.fill_holes.setChecked(c.get("fill_holes"))
            self.min_island.setValue(c.get("min_island"))
            self.edge_refine.setValue(c.get("edge_refine"))
            self.python.setText(c.get("python"))
            self.checkpoint.setText(c.get("checkpoint"))
            self.max_side.setValue(c.get("max_side"))
            self.mock.setChecked(c.get("engine") == "mock")
        finally:
            self._updating = False
        self._sync_active(self.tool.active)
        self._sync_session()
        self._sync_status(*self.tool.status_text())

    def _sync_active(self, on: bool) -> None:
        self.toggle.blockSignals(True)
        self.toggle.setChecked(on)
        self.toggle.blockSignals(False)
        self.toggle.setText("🪄 " + (_("Magic wand: ON") if on else _("Magic wand: OFF")))

    def _sync_status(self, state: str, text: str) -> None:
        colour = {"ready": "#3a3", "error": "#d33", "loading": "#c90", "starting": "#c90"}.get(state, "#888")
        self.status.setText(f"<span style='color:{colour}'>●</span> {_escape(text)}")

    def _sync_session(self) -> None:
        s = self.tool.session
        self._updating = True
        try:
            self.objects.clear()
            if s is not None:
                for o in s.doc.objects:
                    it = QtWidgets.QListWidgetItem(s.doc.describe(o))
                    it.setData(Qt.ItemDataRole.UserRole, o["id"])
                    self.objects.addItem(it)
                    if o["id"] == s.doc.active_id:
                        it.setSelected(True)
            sens = self.tool.active_sensitivity()
            self.sens_slider.setValue(int(round(sens * 100)))
            self.sens_value.setText(f"{sens:+.2f}")
        finally:
            self._updating = False
        has = s is not None
        self.b_undo.setEnabled(has and s.doc.can_undo())
        self.b_redo.setEnabled(has and s.doc.can_redo())
        self.b_delete.setEnabled(has and s.doc.active is not None)
        self.b_finish.setEnabled(has)
        self.b_cancel.setEnabled(has)

    # -- edits ----------------------------------------------------------------

    def _set(self, key, value) -> None:
        if self._updating:
            return
        self.config.set(key, value)
        if key in ("sample", "max_side"):
            self.tool.settings_changed()
        if key in ("python", "checkpoint", "engine") and self.tool.client.is_running():
            self.tool.restart_engine()

    def _set_post(self, key, value) -> None:
        if self._updating:
            return
        self.config.set(key, value)
        self.tool.settings_changed()

    def _sens_changed(self, v, final=False) -> None:
        self.sens_value.setText(f"{v / 100.0:+.2f}")
        if self._updating:
            return
        if self.sens_slider.isSliderDown() and not final:
            return  # applied on release: one undo step per adjustment
        self.tool.set_sensitivity(v / 100.0)

    def _score_changed(self, v) -> None:
        self.score_value.setText(f"{v / 100.0:.2f}")
        if self._updating:
            return
        self.tool.set_min_score(v / 100.0)

    def _select_text(self) -> None:
        text = self.text.text().strip()
        if not text:
            return
        if not self.tool.active:
            self.tool.set_active(True)
        self.tool.select_by_text(text, self.text_op.currentData())

    def _delete_object(self) -> None:
        s = self.tool.session
        if s is not None and s.doc.active_id is not None:
            self.tool.delete_object(s.doc.active_id)

    def _open_log(self) -> None:
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(log_path()))


def _escape(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")


def make_docker_class():
    from krita import DockWidget

    class Sam3MagicWandDocker(DockWidget):
        def __init__(self):
            super().__init__()
            from .tool import get_tool

            self.setWindowTitle(_("SAM3 Magic Wand"))
            scroll = QtWidgets.QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            self.panel = WandPanel(get_tool())
            scroll.setWidget(self.panel)
            self.setWidget(scroll)

        def canvasChanged(self, canvas):  # noqa: N802 (Krita API)
            pass

    return Sam3MagicWandDocker
