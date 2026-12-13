"""Krita extension: the toggle action and the docker."""

from __future__ import annotations

import logging

from .i18n import _

log = logging.getLogger(__name__)

ACTION_ID = "sam3_magic_wand_toggle"
DOCKER_ID = "sam3_magic_wand_docker"


def _make_extension_class():
    from krita import Extension

    class Sam3MagicWandExtension(Extension):
        def __init__(self, parent):
            super().__init__(parent)
            self._actions = []

        def setup(self):
            from .qt_compat import QtWidgets
            from .tool import get_tool

            tool = get_tool()
            tool.activeChanged.connect(self._sync)
            app = QtWidgets.QApplication.instance()
            if app is not None:
                # stop the engine with Krita (it would also exit on its own
                # when its stdin closes)
                app.aboutToQuit.connect(tool.shutdown)

        def createActions(self, window):  # noqa: N802 (Krita API)
            from .tool import get_tool

            action = window.createAction(ACTION_ID, _("SAM3 Magic Wand (on/off)"), "tools/scripts")
            action.setCheckable(True)
            action.setChecked(get_tool().active)
            action.toggled.connect(self._toggled)
            self._actions.append(action)

            # Krita can still be constructing its docks during createActions.
            from .toolbox import schedule_install

            schedule_install(window.qwindow(), get_tool())

        def _toggled(self, on):
            from .tool import get_tool

            get_tool().set_active(on)

        def _sync(self, on):
            for a in list(self._actions):
                try:
                    if a.isChecked() != on:
                        a.blockSignals(True)
                        a.setChecked(on)
                        a.blockSignals(False)
                except RuntimeError:  # window closed
                    self._actions.remove(a)

    return Sam3MagicWandExtension


def register():
    try:
        from krita import DockWidgetFactory, DockWidgetFactoryBase, Krita
    except ImportError:  # imported outside Krita (tests)
        return
    from .docker import make_docker_class

    app = Krita.instance()
    app.addExtension(_make_extension_class()(app))
    if hasattr(DockWidgetFactoryBase, "DockRight"):  # PyQt5-style unscoped enum
        pos = DockWidgetFactoryBase.DockRight
    else:
        pos = DockWidgetFactoryBase.DockPosition.DockRight
    app.addDockWidgetFactory(DockWidgetFactory(DOCKER_ID, pos, make_docker_class()))
