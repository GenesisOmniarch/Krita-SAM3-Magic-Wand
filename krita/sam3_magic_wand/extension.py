"""Register the toolbox button and options docker without a menu action."""

DOCKER_ID = "sam3_magic_wand_docker"


def _make_extension_class():
    from krita import Extension

    class Sam3MagicWandExtension(Extension):
        def setup(self):
            from .qt_compat import QtWidgets
            from .tool import enable_file_log, get_tool

            enable_file_log()

            app = QtWidgets.QApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(get_tool().shutdown)

        def createActions(self, window):  # noqa: N802 (Krita API)
            from .tool import get_tool
            from .toolbox import schedule_install

            schedule_install(window.qwindow(), get_tool())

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
