"""Tool options docker (docks inside Krita's main window; no extra window)."""

from __future__ import annotations

from .config import DEFAULTS, log_path
from .i18n import _
from .qt_compat import Qt, QtCore, QtGui, QtWidgets
from .tool import MagicWandTool
from .selection_widgets import SliderSpin, Strip, icon_button, native, section

OPS = [("replace", "Replace"), ("intersect", "Intersect"), ("add", "Add"),
       ("subtract", "Subtract"), ("xor", "Symmetric Difference")]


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
        self.form.setContentsMargins(6, 0, 0, 4)
        self.form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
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

        self.setObjectName("sam3_options")
        # The same order and icon names as KisSelectionOptions (pixel only).
        self.operation = Strip([
            (key, "selection_" + ("symmetric_difference" if key == "xor" else key),
             native(label, "@info:tooltip"), glyph)
            for (key, label), glyph in zip(OPS, ("□", "∩", "+", "−", "⊻"))
        ])
        self.operation.setToolTip(_("Shift adds, Alt subtracts, Shift+Alt intersects"))
        self.operation.currentIndexChanged.connect(lambda i: self._set("operation", self.operation.itemData(i)))
        section(outer, "Action", native("Action", "The 'action' section label in selection tools options"), self.operation)

        self.sample = Strip([
            ("layer", "current-layer", native("Select regions found from the active layer", fallback="Active layer"), "▱"),
            ("merged", "all-layers", native("Select regions found from the merging of all layers", fallback="All visible layers"), "▤"),
            ("labels", "tag", native("Select regions found from the merging of layers with specific color labels",
                                     fallback="Color labeled layers"), "◆"),
        ])
        self.sample.currentIndexChanged.connect(lambda i: self._set("sample", self.sample.itemData(i)))
        section(outer, "Reference", native("Reference", "The 'reference' section label in selection tools options"), self.sample)
        self.labels = QtWidgets.QWidget()
        palette = QtWidgets.QHBoxLayout(self.labels)
        palette.setContentsMargins(0, 0, 0, 0)
        palette.setSpacing(1)
        self.swatches = []
        for i, rgb in enumerate((None, "#5baddc", "#97ca3f", "#f7e53d", "#ffaa3f",
                                 "#b1663f", "#ee3233", "#bf6ad1", "#767772")):
            b = QtWidgets.QToolButton()
            b.setCheckable(True)
            b.setFixedSize(20, 20)
            b.setToolTip(_("Color label") + " " + str(i) if i else _("No label"))
            b.setAccessibleName(b.toolTip())
            b.setText("×" if not i else "")
            b.setStyleSheet("QToolButton {background: " + (rgb or "transparent") +
                            "; border: 1px solid palette(mid);} QToolButton:checked {border: 3px solid palette(text);}")
            b.clicked.connect(self._labels_changed)
            palette.addWidget(b)
            self.swatches.append(b)
        palette.addStretch()
        outer.addWidget(self.labels)

        self.mode = Strip([
            ("color", "region-filling-flood-fill", native("Select regions similar in color to the clicked region",
                                                         fallback="Similar color"), "▨"),
            ("boundary", "region-filling-boundary-fill", native("Select all regions until a specific boundary color",
                                                               fallback="Until boundary color"), "▣"),
            ("object", "sam3-object", "SAM3 · " + _("Object"), "★"),
            ("similar", "sam3-similar", "SAM3 · " + _("All similar"), "★★"),
        ])
        self.mode.currentIndexChanged.connect(lambda i: self._set("mode", self.mode.itemData(i)))
        section(outer, "SelectionExtent", native("Selection extent",
                "The 'selection extent' section label in contiguous selection tool options"), self.mode)
        self.color_options = QtWidgets.QWidget()
        cf = QtWidgets.QVBoxLayout(self.color_options)
        cf.setContentsMargins(0, 0, 0, 0)
        cf.setSpacing(4)
        self.boundary = QtWidgets.QPushButton()
        self.boundary.setToolTip(native("Boundary color"))
        self.boundary.clicked.connect(self._choose_boundary)
        self.tolerance = SliderSpin(native("Threshold: ", "The 'threshold' spinbox prefix in contiguous selection tool options"), 1, 100)
        self.spread = SliderSpin(native("Spread: ", "The 'spread' spinbox prefix in contiguous selection tool options"), 0, 100, "%")
        self.gap = SliderSpin(native("Close Gap: ", "The 'close gap' spinbox prefix in contiguous selection tool options"), 0, 64, " px", (0, 32))
        self.gap.valueChanged.connect(lambda v: self._set_post("gap", int(v)))
        self.tolerance.valueChanged.connect(lambda v: self._set_post("tolerance", round(v * 255 / 100)))
        self.spread.valueChanged.connect(lambda v: self._set_post("spread", int(v)))
        self.spread.setToolTip(_("Lower values make less similar pixels partly selected"))
        for control in (self.boundary, self.tolerance, self.spread, self.gap):
            cf.addWidget(control)
        outer.addWidget(self.color_options)
        self.limit_selection = QtWidgets.QCheckBox(native("Use selection as boundary",
            "The 'use selection as boundary' checkbox in contiguous selection tool to use selection borders as boundary when filling"))
        self.limit_selection.setToolTip(_("Clip each result to the selection present at the start"))
        self.limit_selection.toggled.connect(lambda on: self._set_post("limit_selection", on))
        outer.addWidget(self.limit_selection)

        section(outer, "Adjustments", native("Adjustments", "The 'adjustments' section label in selection tools options"))
        self.antialias = QtWidgets.QCheckBox(native("Anti-aliasing", "The anti-alias checkbox in fill tool options"))
        outer.addWidget(self.antialias)
        self.grow = SliderSpin(native("Grow: ", "The 'grow/shrink' spinbox prefix in selection tools options"),
                               -200, 200, " px", (-40, 40), 1)
        self.grow.setToolTip(native("Grow or shrink the selection by the set amount", fallback="Grow / shrink"))
        self.stop_button = icon_button("stop-at-boundary", _("Stop at dark lines"), "◩")
        self.stop_button.clicked.connect(self._toggle_stop)
        grow_row = QtWidgets.QHBoxLayout()
        grow_row.setSpacing(3)
        grow_row.addWidget(self.grow, 1)
        grow_row.addWidget(self.stop_button)
        outer.addLayout(grow_row)
        self.feather = SliderSpin(native("Feather: ", "The 'feather' spinbox prefix in selection tools options"),
                                  0, 200, " px", (0, 40), 1)
        outer.addWidget(self.feather)

        header = QtWidgets.QHBoxLayout()
        header.addWidget(QtWidgets.QLabel("<b>SAM3</b>"), 1)
        self.reset = QtWidgets.QToolButton()
        self.reset.setText(_("Reset"))
        self.reset.setToolTip(_("Reset selection options without changing the engine"))
        self.reset.clicked.connect(self._reset)
        header.addWidget(self.reset)
        outer.addLayout(header)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        outer.addWidget(self.status)
        self.contiguous = QtWidgets.QCheckBox(_("Contiguous only"))
        self.contiguous.toggled.connect(lambda on: self._set_post("contiguous", on))
        outer.addWidget(self.contiguous)
        form = QtWidgets.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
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
        outer.addLayout(form)

        preview = _Collapsible(_("Preview"), False)
        self.hover_delay = _spin(0, 2000, 10, 0, "ms")
        self.hover_opacity = _spin(0, 100, 5, 0, "%")
        preview.form.addRow(self.hover)
        preview.form.addRow(_("Opacity"), self.hover_opacity)
        preview.form.addRow(_("Delay"), self.hover_delay)
        for key in ("hover_delay", "hover_opacity"):
            getattr(self, key).valueChanged.connect(lambda v, k=key: self._set(k, int(v)))

        # select by description
        desc = _Collapsible(_("Select by description"), False)
        row = QtWidgets.QHBoxLayout()
        self.text = QtWidgets.QLineEdit()
        self.text.setPlaceholderText(_("e.g. person, sky, red car (English)"))
        self.text_op = QtWidgets.QComboBox()
        for key, label in OPS:
            self.text_op.addItem(_(label), key)
        self.text_go = QtWidgets.QPushButton(_("Select"))
        desc.form.addRow(self.text)
        row.addWidget(self.text_op)
        row.addWidget(self.text_go)
        desc.form.addRow(row)
        score_row = QtWidgets.QHBoxLayout()
        self.score = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        self.score.setRange(0, 100)
        self.score_value = QtWidgets.QLabel()
        score_row.addWidget(self.score, 1)
        score_row.addWidget(self.score_value)
        form.addRow(_("Min. score"), score_row)
        self.text_go.clicked.connect(self._select_text)
        self.text.returnPressed.connect(self._select_text)
        self.score.valueChanged.connect(self._score_changed)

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
        for b in (self.b_undo, self.b_redo, self.b_delete):
            btns.addWidget(b)
        btns.addStretch(1)
        objs.form.addRow(btns)
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self.b_finish)
        actions.addWidget(self.b_cancel)
        actions.addStretch(1)
        objs.form.addRow(actions)
        self.b_undo.clicked.connect(self.tool.undo)
        self.b_redo.clicked.connect(self.tool.redo)
        self.b_delete.clicked.connect(self._delete_object)
        self.b_finish.clicked.connect(self.tool.finish)
        self.b_cancel.clicked.connect(self.tool.cancel)

        # refinement
        ref = _Collapsible(_("Advanced adjustments"), False)
        self._last_stop = 64
        self.dark_stop = _spin(0, 255, 1, 0)
        self.dark_stop.setSpecialValueText(_("Off"))
        self.dark_stop.setToolTip(_("When growing, stop at pixels this dark or darker (1–255)"))
        self.dark_stop.valueChanged.connect(lambda v: self._set_post("dark_stop", int(v)))
        self.grow.valueChanged.connect(self._enable_stop)
        self.smooth = _spin(0, 64, 1, 1, _("px"))
        self.hole_limit = _spin(0, 100_000_000, 16, 0, _("px") + "²")
        self.hole_limit.setSpecialValueText(_("All holes"))
        self.fill_holes = QtWidgets.QCheckBox(_("Fill holes"))
        self.min_island = _spin(0, 1_000_000, 16, 0, _("px") + "²")
        self.edge_refine = _spin(0, 64, 1, 0, _("px"))
        self.edge_refine.setToolTip(_("Follow fine edges (hair, fur) of the image"))
        ref.form.addRow(_("Stop at dark lines"), self.dark_stop)
        ref.form.addRow(_("Smooth"), self.smooth)
        ref.form.addRow(self.fill_holes)
        ref.form.addRow(_("Max. hole area"), self.hole_limit)
        self.fill_holes.toggled.connect(self.hole_limit.setEnabled)
        ref.form.addRow(_("Remove islands smaller than"), self.min_island)
        ref.form.addRow(_("Edge refine"), self.edge_refine)
        self.antialias.toggled.connect(lambda v: self._set_post("antialias", v))
        self.fill_holes.toggled.connect(lambda v: self._set_post("fill_holes", v))
        for key in ("grow", "feather", "min_island", "edge_refine", "smooth", "hole_limit"):
            getattr(self, key).valueChanged.connect(lambda v, k=key: self._set_post(k, float(v)))
        outer.addWidget(ref)
        outer.addWidget(preview)
        outer.addWidget(desc)
        outer.addWidget(objs)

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
        self.mock = QtWidgets.QCheckBox(_("Test engine"))
        self.mock.setToolTip(_("Test engine without a model (colour wand)"))
        eng.form.addRow("Python", self.python)
        eng.form.addRow(QtWidgets.QLabel(_("Checkpoint")))
        eng.form.addRow(self.checkpoint)
        eng.form.addRow(_("Max. image side"), self.max_side)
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

        tool.optionsChanged.connect(self.load)
        tool.sessionChanged.connect(self._sync_session)
        tool.statusChanged.connect(self._sync_status)
        self.load()

    # -- sync -----------------------------------------------------------------

    def load(self) -> None:
        c = self.config
        self._updating = True
        try:
            for key in ("mode", "operation"):
                combo = getattr(self, key)
                combo.setCurrentIndex(max(0, combo.findData(c.get(key))))
            self.tolerance.setValue(max(1, round(c.get("tolerance") * 100 / 255)))
            for key in ("spread", "gap", "dark_stop", "smooth", "hole_limit", "hover_delay", "hover_opacity"):
                getattr(self, key).setValue(c.get(key))
            self.limit_selection.setChecked(c.get("limit_selection"))
            self.contiguous.setChecked(c.get("contiguous"))
            self.hole_limit.setEnabled(c.get("fill_holes"))
            if c.get("dark_stop"):
                self._last_stop = c.get("dark_stop")
            self.stop_button.setChecked(c.get("dark_stop") > 0)
            self._enable_stop(c.get("grow"))
            self._mode_controls()
            self.hover.setChecked(c.get("hover"))
            self.sample.setCurrentIndex(max(0, self.sample.findData(c.get("sample"))))
            self.labels.setVisible(c.get("sample") == "labels")
            for i, b in enumerate(self.swatches):
                b.setChecked(str(i) in c.get("labels").split(","))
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
        self._sync_session()
        self._sync_status(*self.tool.status_text())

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
            active = s.doc.active if s else None
            score = active.get("min_score", self.config.get("min_score")) if active else self.config.get("min_score")
            self.score.setValue(round(score * 100))
            self.score_value.setText(f"{score:.2f}")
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

    def _mode_controls(self):
        mode = self.mode.currentData()
        self.color_options.setVisible(mode in ("color", "boundary"))
        self.sens_slider.setEnabled(mode == "object")
        self.hover_delay.setEnabled(self.config.get("hover"))
        self.hover_opacity.setEnabled(self.config.get("hover"))
        self.boundary.setVisible(mode == "boundary")
        self.contiguous.setVisible(mode == "color")
        color = QtGui.QColor(self.config.get("boundary"))
        self.boundary.setText(color.name().upper())
        swatch = QtGui.QPixmap(16, 16)
        swatch.fill(color)
        self.boundary.setIcon(QtGui.QIcon(swatch))

    def _labels_changed(self):
        selected = [str(i) for i, b in enumerate(self.swatches) if b.isChecked()]
        self._set("labels", ",".join(selected))

    def _toggle_stop(self, on):
        self._set_post("dark_stop", self._last_stop if on else 0)

    def _enable_stop(self, value):
        self.stop_button.setEnabled(value > 0)
        self.dark_stop.setEnabled(value > 0)

    def _choose_boundary(self):
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(self.config.get("boundary")), self, _("Boundary color"))
        if color.isValid():
            self._set_post("boundary", color.name())

    def _reset(self):
        # Keep paths, runtime settings, and the current selection intact.
        keys = ("operation", "mode", "sample", "labels", "limit_selection", "contiguous", "boundary", "tolerance",
                "spread", "gap", "dark_stop", "hover", "hover_delay", "hover_opacity", "antialias", "grow", "feather",
                "smooth", "edge_refine", "fill_holes", "hole_limit", "min_island")
        changed_source = self.config.get("sample") != DEFAULTS["sample"]
        for key in keys:
            self.config.set(key, DEFAULTS[key])
        if changed_source:
            self.tool.source_changed()
        self.tool.set_sensitivity(DEFAULTS["sensitivity"])
        self.tool.set_min_score(DEFAULTS["min_score"])
        self.text_op.setCurrentIndex(0)
        self.tool.settings_changed()
        self.tool.optionsChanged.emit()

    def _set(self, key, value) -> None:
        if self._updating:
            return
        self.config.set(key, value)
        if key in ("sample", "labels", "max_side"):
            self.tool.source_changed()
        elif key in ("operation", "mode", "hover", "hover_delay", "hover_opacity"):
            self.tool._clear_hover()
        if key in ("python", "checkpoint", "engine") and self.tool.client.is_running():
            self.tool.restart_engine()
        self.tool.optionsChanged.emit()

    def _set_post(self, key, value) -> None:
        if self._updating:
            return
        self.config.set(key, value)
        self.tool.settings_changed()
        self.tool.optionsChanged.emit()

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


class ToolOptions:
    """Display SAM3 in the Tool Options dock while its toolbox button is active.

    Krita keeps updating its own scroll area as tools change. Keep the original
    widget alive and put it back, including its scroll position, on exit.
    """

    def __init__(self, main, tool):
        self.main = main
        self.tool = tool
        self.scroll = None
        self.original = None
        self.dock = None
        self.was_hidden = False

    def show(self):
        dock = self.main.findChild(QtWidgets.QDockWidget, "sharedtooldocker")
        if dock is None or dock.widget() is None:
            # Krita also supports a toolbar popup instead of a Tool Options dock.
            from .extension import DOCKER_ID
            dock = self.main.findChild(QtWidgets.QDockWidget, DOCKER_ID)
        if dock is None:
            return
        if self.dock is None:
            self.dock = dock
            self.was_hidden = dock.isHidden()
            if dock.objectName() == "sharedtooldocker":
                if self.scroll is None:
                    self.scroll = QtWidgets.QScrollArea(dock)
                    self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
                    self.scroll.setWidgetResizable(True)
                    self.panel = WandPanel(self.tool)
                    self.scroll.setWidget(self.panel)
                self.original = dock.widget()
                self.original.hide()
                dock.setWidget(self.scroll)
                self.panel.load()
                self.scroll.show()
        dock.show()
        dock.raise_()

    def restore(self):
        dock, self.dock = self.dock, None
        if dock is None:
            return
        try:
            if self.original is not None and dock.widget() is self.scroll:
                self.scroll.hide()
                dock.setWidget(self.original)
                self.original.show()
            if self.was_hidden:
                dock.hide()
        except RuntimeError:  # window closed
            self.scroll = None
        self.original = None
