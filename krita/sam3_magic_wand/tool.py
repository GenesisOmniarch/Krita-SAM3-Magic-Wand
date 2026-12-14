"""The on-canvas magic wand.

While the tool is on, an application-wide event filter takes left/right
clicks and drags on Krita's canvas (Krita re-installs its own filter on the
canvas widget at every focus change, so a filter on the widget itself would
not stay first).  Wheel, middle button, Space/R-drags and everything outside
the canvas go to Krita untouched, so zoom, pan and rotate work as usual.

Every result becomes Krita's real selection (marching ants, one undo step per
result, like Krita's own magic wand).  Within one *session* (from a plain
click until Enter/Esc or another plain click) the clicked objects stay
editable: extra include/exclude clicks, boxes, sensitivity, undo/redo.
"""

from __future__ import annotations

import copy
import functools
import json
import logging
import os
import time
import zlib

from . import kritaglue as kg
from .backend import ERROR, LOADING, P_HOVER, P_IMAGE, P_MASK, READY, STARTING, STOPPED, EngineClient
from .config import Config
from .cursor import same_cursor, wand_cursor
from .document import SENSITIVITY_SCALE, SelectionDocument
from .i18n import _
from .overlay import OP_COLOURS, Overlay, distance, tinted
from .qt_compat import (
    QColor,
    QMouseEvent,
    QEvent,
    QObject,
    QPointF,
    Qt,
    QTimer,
    QtWidgets,
    event_pos,
    is_synthesized_mouse,
    pyqtSignal,
)

log = logging.getLogger(__name__)


def enable_file_log() -> str | None:
    """Write the plug-in's log (clicks, mask results, selection updates) to
    plugin.log next to engine.log, so a failing click can be diagnosed."""
    from logging.handlers import RotatingFileHandler

    from . import config as cfg

    pkg = logging.getLogger(__package__)
    if any(getattr(h, "_sam3_file", False) for h in pkg.handlers):
        return None
    try:
        os.makedirs(cfg.data_dir(), exist_ok=True)
        path = os.path.join(cfg.data_dir(), "plugin.log")
        h = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    except OSError:
        return None
    h._sam3_file = True
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    pkg.addHandler(h)
    pkg.setLevel(logging.INFO)
    return path

DRAG_THRESHOLD = 4.0  # screen pixels before a press becomes a box drag
PREVIEW_SNAP = 3.0  # screen pixels: a click this close to the preview's point takes the preview
IMAGE_CHECK_S = 0.5  # while the pointer is on the canvas: did the image change (layers shown/hidden ...)?

ET = QEvent.Type
MOUSE_EVENTS = {ET.MouseButtonPress, ET.MouseButtonRelease, ET.MouseMove, ET.MouseButtonDblClick}
TABLET_EVENTS = {ET.TabletPress, ET.TabletMove, ET.TabletRelease}
KEY_EVENTS = {ET.KeyPress, ET.KeyRelease, ET.ShortcutOverride}
OTHER_EVENTS = {ET.Leave, ET.Enter, ET.Resize, ET.Wheel, ET.FocusIn, ET.FocusOut, ET.CursorChange}
WATCHED = MOUSE_EVENTS | TABLET_EVENTS | KEY_EVENTS | OTHER_EVENTS

K = Qt.Key
M = Qt.KeyboardModifier
B = Qt.MouseButton
MODIFIER_KEYS = {K.Key_Shift, K.Key_Control, K.Key_Alt, K.Key_Meta, K.Key_AltGr}
# Ctrl+<key> shortcuts that only move the view: they do not end a session
NAV_CTRL_KEYS = {K.Key_Plus, K.Key_Minus, K.Key_Equal, K.Key_0, K.Key_1, K.Key_2, K.Key_3, K.Key_Space}
# keys that, while held, turn a canvas drag into Krita navigation
# (Space: pan, Ctrl/Shift+Space: zoom/rotate, R: pick layer)
NAV_HOLD_KEYS = {K.Key_Space, K.Key_R}
# events on another view's canvas that make us follow that view
REATTACH_EVENTS = {ET.MouseButtonPress, ET.MouseButtonDblClick, ET.TabletPress, ET.FocusIn}
MAX_IMAGE_RESENDS = 2
SLOW_REQUEST_S = 15.0


def _mods(ev):
    m = ev.modifiers()
    return bool(m & M.ShiftModifier), bool(m & M.AltModifier), bool(m & M.ControlModifier)


def op_for(shift: bool, alt: bool) -> str:
    """Krita's selection modifier convention."""
    if shift and alt:
        return "intersect"
    if shift:
        return "add"
    if alt:
        return "subtract"
    return "replace"


def object_key(o: dict, post: dict) -> str:
    return json.dumps([o, post], sort_keys=True)


def mask_key(o: dict, post: dict) -> str:
    """What an object's mask depends on: its prompts and the post-processing
    (not its id, nor how it is combined with the selection)."""
    return json.dumps([{k: v for k, v in o.items() if k not in ("id", "op")}, post], sort_keys=True)


class ImageRef:
    def __init__(self, sig: str, image_id: str, width: int, height: int, params: dict, payload: bytes):
        self.sig = sig
        self.image_id = image_id
        self.width = width
        self.height = height
        self.params = params
        self.payload = payload  # kept to re-send after an engine restart


class Session:
    _n = 0

    def __init__(self, kdoc, doc_key: str, image: ImageRef, base, original):
        Session._n += 1
        self.name = f"session{Session._n}"
        self.kdoc = kdoc
        self.doc_key = doc_key
        self.image = image
        self.base = base  # selection the objects are combined with (None = empty)
        self.original = original  # selection before the session (for Esc)
        self.doc = SelectionDocument()
        self.masks: dict = {}  # object id -> (key, Selection | None, result)
        self.requested: dict = {}  # object id -> key in flight
        self.boundary_mask = None
        self.applied_limit = False
        self.applied = None  # composition last written to Krita
        self.applied_bounds = None
        self.last_edit = None
        self.resends = 0  # image re-sends after "unknown image" answers
        # True once the session's selection was non-empty: from then on an
        # empty selection is the result of a subtract/intersect, not a blank start
        self.had_selection = not kg.is_empty_selection(original)


class MagicWandTool(QObject):
    optionsChanged = pyqtSignal()
    activeChanged = pyqtSignal(bool)
    sessionChanged = pyqtSignal()
    statusChanged = pyqtSignal(str, str)  # state, text

    def __init__(self, config: Config | None = None, client: EngineClient | None = None, krita=None):
        super().__init__()
        self.config = config or Config()
        self.client = client or EngineClient(self.config, self)
        self._krita = krita
        self.toolbox_buttons = set()
        self.active = False
        self.window = None
        self.view = None
        self.canvas = None
        self.overlay = None
        self.session: Session | None = None
        self.image: ImageRef | None = None
        self._sent_images: set = set()
        self._press = None
        self._hover = None
        self._hover_want = None
        self._hover_sent_wpos = None
        self._hover_mods_op = "replace"
        self._hover_mods = (False, False, False)  # (shift, alt, ctrl) the preview is made for
        self._hover_gen = 0  # bumped whenever a pending hover result becomes stale
        self._mouse_wpos = None
        self._held_keys: set = set()
        self._tablet_until = 0.0
        self._message = ("", "", 0.0)
        self._hooked_actions: set = set()
        self._hooked_windows: set = set()
        self._last_xform = None

        self._tracking_before = None
        self._hover_errors = 0
        self._boundary_cache = None
        self._image_checked = 0.0
        self._cursor_before = None  # the canvas cursor of Krita's tool, put back when the tool is off
        self.hide_native_outline = True  # keep the Krita tool's own outline (e.g. a brush circle) away
        self._outline_parked = False  # Krita's tool was last told the pointer is far off the canvas
        self._parking = False
        self._click_preview = None  # the preview shown when a click is made: it becomes the click's mask
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._send_hover)
        self._tick = QTimer(self)
        self._tick.setInterval(60)
        self._tick.timeout.connect(self._on_tick)

        self.client.stateChanged.connect(self._on_engine_state)
        self.client.busyChanged.connect(lambda _b: self._update_overlay())

    # ------------------------------------------------------------------
    # activation
    # ------------------------------------------------------------------

    @property
    def krita(self):
        return self._krita or kg.krita_instance()

    def set_active(self, on: bool) -> None:
        on = bool(on)
        if on == self.active:
            return
        if on:
            self._activate()
        else:
            self._deactivate()
        self.activeChanged.emit(self.active)

    def toggle(self) -> None:
        self.set_active(not self.active)

    def _activate(self) -> None:
        self.config.reload_action()
        self.optionsChanged.emit()
        self.active = True
        self._held_keys.clear()
        app = QtWidgets.QApplication.instance()
        app.installEventFilter(self)
        self._hook_tool_actions()
        self._hook_window()
        self._attach()
        self._tick.start()
        self.client.ensure_started()
        # capture the image now so that the embedding is ready for the first click
        QTimer.singleShot(0, self._prefetch)

    def _deactivate(self) -> None:
        self.active = False
        self._end_session()
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._tick.stop()
        self._clear_hover()
        self._press = None
        self._detach()

    def shutdown(self) -> None:
        self.set_active(False)
        self.client.shutdown()

    def _hook_tool_actions(self) -> None:
        """Turn the tool off when the user picks another Krita tool."""
        try:
            actions = self.krita.actions()
        except Exception:
            return
        for a in actions:
            try:
                name = a.objectName()
            except Exception:
                continue
            if not kg.looks_like_tool_action(name):
                continue
            key = (name, id(a))
            if key in self._hooked_actions:
                continue
            self._hooked_actions.add(key)
            a.triggered.connect(self._on_tool_action)

    def _on_tool_action(self, *_args) -> None:
        if not self.active:
            return
        QTimer.singleShot(0, lambda: self.set_active(False))

    def _hook_window(self) -> None:
        try:
            win = self.krita.activeWindow()
        except Exception:
            win = None
        if win is None:
            return
        qwin = win.qwindow()
        if id(qwin) in self._hooked_windows:
            return
        self._hooked_windows.add(id(qwin))
        try:
            win.activeViewChanged.connect(self._on_view_changed)
        except Exception:
            pass

    def _on_view_changed(self, *_args) -> None:
        if not self.active:
            return
        self._end_session()
        self._clear_hover()
        self.image = None
        QTimer.singleShot(0, self._attach)

    def _attach(self) -> None:
        self._detach()
        try:
            win = self.krita.activeWindow()
            view = win.activeView() if win else None
            doc = view.document() if view else None
        except Exception:
            win = view = doc = None
        if view is None or doc is None:
            return
        canvas = kg.find_canvas_widget(win)
        if canvas is None:
            log.warning("canvas widget not found")
            return
        self.window, self.view, self.canvas = win, view, canvas
        self._tracking_before = canvas.hasMouseTracking()
        canvas.setMouseTracking(True)
        self._cursor_before = canvas.cursor()
        self._show_cursor()
        self.overlay = Overlay(self, canvas)
        self._last_xform = None

    def _detach(self) -> None:
        self._clear_hover()
        self._press = None
        if self.canvas is not None and self._tracking_before is not None:
            try:
                self.canvas.setMouseTracking(self._tracking_before)
            except RuntimeError:
                pass
        self._tracking_before = None
        if self.canvas is not None and self._cursor_before is not None:
            try:
                self.canvas.setCursor(self._cursor_before)
            except RuntimeError:
                pass
        self._cursor_before = None
        if self.overlay is not None:
            try:
                self.overlay.hide()
                self.overlay.deleteLater()
            except RuntimeError:
                pass
        self.overlay = None
        self.canvas = None
        self.view = None

    def _doc(self):
        try:
            return self.view.document() if self.view is not None else None
        except Exception:
            return None

    # ------------------------------------------------------------------
    # coordinates
    # ------------------------------------------------------------------

    def image_to_widget(self):
        if self.view is None:
            return None
        try:
            return kg.image_to_widget_transform(self.view)
        except Exception as exc:  # Krita < 5.2 has no flakeTo*Transform
            self._flash(f"Krita 5.2+: {exc}", "error")
            return None

    def widget_to_image(self, wpos: QPointF):
        xf = self.image_to_widget()
        if xf is None:
            return None
        inv = xf.inverted()
        inv = inv[0] if isinstance(inv, tuple) else inv
        return inv.map(QPointF(wpos))

    def _inside_image(self, ipt) -> bool:
        doc = self._doc()
        if doc is None or ipt is None:
            return False
        return 0 <= ipt.x() < doc.width() and 0 <= ipt.y() < doc.height()

    # ------------------------------------------------------------------
    # event filter
    # ------------------------------------------------------------------

    def eventFilter(self, obj, ev):  # noqa: N802 (Qt API)
        try:
            t = ev.type()
            if t not in WATCHED or not self.active or self._parking:
                return False
            taken = self._filter(obj, ev, t)
            if not taken and (t in MOUSE_EVENTS or t in TABLET_EVENTS or t == ET.Wheel) and obj is self.canvas:
                self._outline_parked = False  # Krita's tool saw the pointer again
            return taken
        except Exception:
            log.exception("SAM3 magic wand event handling failed")
            return False

    def _on_canvas(self, obj, t=None) -> bool:
        if not isinstance(obj, QtWidgets.QWidget):
            return False
        c = self.canvas
        if c is not None:
            try:
                if obj is c or c.isAncestorOf(obj):
                    return True
            except RuntimeError:  # the canvas was deleted
                self.canvas = None
        if t in REATTACH_EVENTS and kg.is_canvas_widget(obj) and obj is self._active_canvas():
            # the user went to another view (another window, or a switch we
            # did not hear about): follow it.  Events on canvases of views that
            # are not active (e.g. hovering another window) are left alone.
            self._end_session()
            self._hook_window()
            self._hook_tool_actions()  # (Krita.actions() are per main window)
            self._attach()
            return self.canvas is obj
        return False

    def _show_cursor(self) -> None:
        """Krita's magic wand cursor, for the operation a click would do."""
        c = self.canvas
        if c is None or not self.active:
            return
        cur = wand_cursor(self._hover_mods_op)
        try:
            if not same_cursor(c.cursor(), cur):
                c.setCursor(cur)
        except RuntimeError:
            pass

    def _park_outline(self) -> None:
        """Krita's tool draws its outline (a brush circle ...) where it last
        saw the pointer, and the pointer's moves are not passed on while this
        tool is on: tell it, once, that the pointer is far off the canvas."""
        c = self.canvas
        if self._outline_parked or c is None:
            return
        self._outline_parked = True
        local = QPointF(-100000.0, -100000.0)
        ev = QMouseEvent(ET.MouseMove, local, QPointF(c.mapToGlobal(local.toPoint())),
                         B.NoButton, B.NoButton, M.NoModifier)
        self._parking = True
        try:
            QtWidgets.QApplication.sendEvent(c, ev)
        except RuntimeError:
            pass
        finally:
            self._parking = False

    def _active_canvas(self):
        try:
            win = self.krita.activeWindow()
            return kg.find_canvas_widget(win) if win is not None else None
        except Exception:
            return None

    def _filter(self, obj, ev, t) -> bool:
        if t in KEY_EVENTS:
            if not self._on_canvas(obj, t):
                return False
            return self._key(ev, t)
        if t in MOUSE_EVENTS or t in TABLET_EVENTS:
            if not self._on_canvas(obj, t):
                if t == ET.MouseButtonPress and isinstance(obj, QtWidgets.QWidget) and self._is_toolbox(obj):
                    QTimer.singleShot(0, lambda: self.set_active(False))
                return False
            wpos = event_pos(ev)
            if obj is not self.canvas:
                wpos = QPointF(obj.mapTo(self.canvas, wpos.toPoint()))
            if t in TABLET_EVENTS:
                return self._tablet(ev, t, wpos)
            p = self._press
            if p is not None and p["tablet"]:
                # a pen stroke is in progress: the OS's mouse copies of it are
                # dropped, but a late mouse release also ends it in case the
                # TabletRelease got lost (focus change, driver quirks)
                if t == ET.MouseButtonRelease and time.monotonic() >= self._tablet_until:
                    self._release_at(wpos)
                    return True
                return t != ET.MouseMove
            if is_synthesized_mouse(ev) and p is None and self._recent_pen():
                # mouse events made up from the pen we already handled
                return t != ET.MouseMove
            return self._mouse(ev, t, wpos)
        if t == ET.CursorChange:
            if obj is self.canvas:
                # Krita's tool sets its own cursor (on enter, on key presses ...)
                QTimer.singleShot(0, self._show_cursor)
            return False
        if t == ET.Resize and obj is self.canvas and self.overlay is not None:
            self.overlay.follow_canvas()
        elif t == ET.Leave and obj is self.canvas:
            self._clear_hover()
        elif t in (ET.FocusIn, ET.FocusOut) and self._on_canvas(obj, t):
            self._held_keys.clear()  # a key released elsewhere must not stay "held"
            if t == ET.FocusOut and self._press is not None:
                self._cancel_press()  # the release will go elsewhere
        elif t == ET.Wheel and self._on_canvas(obj, t):
            QTimer.singleShot(0, self._update_overlay)
        return False

    def _recent_pen(self) -> bool:
        return time.monotonic() < self._tablet_until + 0.6

    def _cancel_press(self) -> None:
        if self._press is not None:
            self._press = None
            self._clear_hover()
            self._update_overlay()

    @staticmethod
    def _is_toolbox(w) -> bool:
        for _depth in range(8):
            if w is None:
                return False
            if w.objectName() == kg.SAM3_BUTTON_ID:
                return False
            if w.objectName() == "ToolBox" or kg.class_name(w) in ("KoToolBoxButton", "KoToolBox", "KoToolBoxDocker"):
                return True
            w = w.parentWidget()
        return False

    # -- mouse ----------------------------------------------------------------

    def _mouse(self, ev, t, wpos) -> bool:
        if t in (ET.MouseButtonPress, ET.MouseButtonDblClick):
            btn = ev.button()
            if btn not in (B.LeftButton, B.RightButton) or self._held_keys:
                return False  # middle button, Space+drag, R+drag ...: Krita navigates
            return self._press_at(wpos, btn, _mods(ev))
        if t == ET.MouseMove:
            self._mouse_wpos = wpos
            if self._press is not None:
                if not (ev.buttons() & self._press["button"]):
                    self._cancel_press()  # we never saw the release
                    return False
                self._drag_to(wpos)
                return True
            if ev.buttons() or self._held_keys:
                self._clear_hover()
                return False
            self._hover_at(wpos, _mods(ev))
            # Krita's active tool would follow the pointer with its own outline
            # (a brush circle ...): the canvas shows the wand cursor instead
            if self.hide_native_outline:
                self._park_outline()
            return self.hide_native_outline
        if t == ET.MouseButtonRelease:
            if self._press is None or ev.button() != self._press["button"]:
                return self._press is not None
            self._release_at(wpos)
            return True
        return False

    def _tablet(self, ev, t, wpos) -> bool:
        self._tablet_until = time.monotonic() + 0.4
        ev.accept()
        if t == ET.TabletPress:
            btn = ev.button()
            if btn not in (B.LeftButton, B.RightButton) or self._held_keys:
                return False  # side button mapped to pan, Space held...: Krita navigates
            return self._press_at(wpos, btn, _mods(ev), tablet=True)
        if t == ET.TabletMove:
            self._mouse_wpos = wpos
            if self._press is not None:
                if not (ev.buttons() & self._press["button"]):
                    self._cancel_press()  # pen lifted without a TabletRelease
                    return False
                self._drag_to(wpos)
                return True
            if ev.buttons() or self._held_keys:
                self._clear_hover()
                return False
            self._hover_at(wpos, _mods(ev))
            # Krita's active tool would follow the pointer with its own outline
            # (a brush circle ...): the canvas shows the wand cursor instead
            if self.hide_native_outline:
                self._park_outline()
            return self.hide_native_outline
        if t == ET.TabletRelease:
            if self._press is None:
                return False
            self._release_at(wpos)
            return True
        return False

    def _press_at(self, wpos, button, mods, tablet: bool = False) -> bool:
        if self._doc() is None:
            return False
        if self.canvas is not None and not self.canvas.hasFocus():
            self.canvas.setFocus(Qt.FocusReason.MouseFocusReason)
        self._press = {
            "wpos": QPointF(wpos),
            "button": button,
            "mods": mods,
            "drag": False,
            "cur": QPointF(wpos),
            "tablet": tablet,
        }
        self._mouse_wpos = QPointF(wpos)
        if button == B.LeftButton:
            self._hover_at(wpos, mods)
        else:
            self._clear_hover()
        self._update_overlay()
        return True

    def _drag_to(self, wpos) -> None:
        p = self._press
        p["cur"] = QPointF(wpos)
        if not p["drag"] and distance(wpos, p["wpos"]) >= DRAG_THRESHOLD and p["button"] == B.LeftButton:
            p["drag"] = True
            self._clear_hover()
        if p["drag"]:
            self._hover_at(wpos, p["mods"])
            self._update_overlay()

    def _release_at(self, wpos) -> None:
        p, self._press = self._press, None
        shown = self._hover if p["button"] == B.LeftButton else None
        self._clear_hover()
        a = self.widget_to_image(p["wpos"])
        if a is None:
            return
        shift, alt, ctrl = p["mods"]
        try:
            if p["drag"]:
                b = self.widget_to_image(wpos)
                box = self._clip_box([a.x(), a.y(), b.x(), b.y()])
                pv = self._preview_for(shown, wpos, "box")
                if box is not None and pv is not None:
                    box = list(pv["box"])
                if box is not None:
                    self._click_preview = pv
                    self.box_select(box, shift, alt, ctrl)
                elif self._inside_image(a):
                    # A slight horizontal/vertical slip is still a click.
                    self.click(a.x(), a.y(), False, shift, alt, ctrl)
            elif self._inside_image(a):
                pv = self._preview_for(shown, p["wpos"], "point", a)
                if pv is not None:
                    a = QPointF(pv["point"][0], pv["point"][1])
                    self._click_preview = pv
                self.click(a.x(), a.y(), p["button"] == B.RightButton, shift, alt, ctrl)
        finally:
            self._click_preview = None
        self._update_overlay()

    def _preview_for(self, shown, wpos, kind, ipt=None):
        """The shown preview, if this click/drag takes it: what is shown is
        what is selected.  A click takes it when it lands on the shown area
        (the preview may still be catching up with the pointer) or next to
        the point it was made for; a drag when it ends where the preview's
        box ended.  A preview made with other settings is never taken."""
        if shown is None or shown["kind"] != kind or shown["settings"] != self._preview_settings():
            return None
        if distance(QPointF(wpos), shown["wpos"]) <= PREVIEW_SNAP:
            return shown
        if kind == "point" and ipt is not None and self._preview_covers(shown, ipt):
            return shown
        return None

    @staticmethod
    def _preview_covers(shown, ipt) -> bool:
        r = shown["result"]
        if r.get("empty"):
            return False
        x, y = int(ipt.x()) - r["x"], int(ipt.y()) - r["y"]
        if not (0 <= x < r["width"] and 0 <= y < r["height"]):
            return False
        return shown["payload"][y * r["width"] + x] > 0

    def _preview_settings(self) -> str:
        """Everything a preview depends on besides the pointer and the image."""
        c = self.config
        keys = ("mode", "operation", "sensitivity", "min_score", "limit_selection", "contiguous", "boundary",
                "tolerance", "spread", "gap", "sample", "labels")
        return json.dumps([[c.get(k) for k in keys], c.post_params()], sort_keys=True, default=str)

    def _clip_box(self, box):
        doc = self._doc()
        if doc is None:
            return None
        x0, x1 = sorted((box[0], box[2]))
        y0, y1 = sorted((box[1], box[3]))
        x0, y0 = max(0.0, x0), max(0.0, y0)
        x1, y1 = min(float(doc.width()), x1), min(float(doc.height()), y1)
        if x1 - x0 < 1 or y1 - y0 < 1:
            return None
        return [x0, y0, x1, y1]

    # -- keys -----------------------------------------------------------------

    def _key(self, ev, t) -> bool:
        key = ev.key()
        if t == ET.KeyRelease:
            if not ev.isAutoRepeat():
                self._held_keys.discard(key)
            if key in MODIFIER_KEYS:
                self._refresh_hover_colour(ev)
            return False
        shift, _alt, ctrl = _mods(ev)
        if t == ET.KeyPress and key in MODIFIER_KEYS:
            self._refresh_hover_colour(ev)
            return False
        action = self._key_action(key, shift, ctrl)
        if action is None:
            if t == ET.KeyPress and not ev.isAutoRepeat() and key in NAV_HOLD_KEYS:
                self._clear_hover()
                self._held_keys.add(key)  # Space, R held: the drag is Krita's navigation
            if t == ET.ShortcutOverride and ctrl and key not in NAV_CTRL_KEYS and key not in MODIFIER_KEYS:
                # another shortcut may change the selection (deselect, invert...):
                # what we did so far stays, the next click starts afresh
                self._end_session()
            return False
        if t == ET.ShortcutOverride:
            ev.accept()  # keep the key from Krita's shortcuts
            return True
        action()
        return True

    def _key_action(self, key, shift, ctrl):
        s = self.session
        if s is None:
            return None
        if key in (K.Key_Return, K.Key_Enter):
            return self.finish
        if key == K.Key_Escape:
            return self.cancel
        if key == K.Key_Backspace and not ctrl:
            return self.remove_last_prompt
        if ctrl and key == K.Key_Z:
            if shift and s.doc.can_redo():
                return self.redo
            if not shift and s.doc.can_undo():
                return self.undo
        if ctrl and key == K.Key_Y and s.doc.can_redo():
            return self.redo
        if not ctrl and key in (K.Key_BracketLeft, K.Key_BracketRight) and s.doc.active is not None:
            step = 0.1 if key == K.Key_BracketRight else -0.1
            return functools.partial(self.nudge_sensitivity, step)
        return None

    # ------------------------------------------------------------------
    # actions (also used by the docker)
    # ------------------------------------------------------------------

    def _operation(self, shift, alt):
        if shift or alt:
            return op_for(shift, alt)
        op = self.config.get("operation")
        if op in ("subtract", "intersect"):
            # A shared action may outlive the selection made by another tool.
            # Seed the first mask without changing Krita's stored action, but
            # never after this session subtracted/intersected down to nothing.
            session = self.session
            if session is None or not (session.requested or session.had_selection):
                doc = self._doc()
                if doc is not None and kg.is_empty_selection(doc.selection()):
                    return "replace"
        return op

    def _point_method(self):
        mode = self.config.get("mode")
        return mode if mode in ("color", "boundary") else "points"

    def _with_color_options(self, obj):
        if obj["type"] in ("color", "boundary"):
            obj["selection_boundary"] = self.config.get("limit_selection")
            for name in ("tolerance", "spread", "contiguous", "boundary", "gap"):
                obj[name] = self.config.get(name)
        return obj

    def _boundary_mask(self, obj, image, new_session: bool = False):
        """The selection a colour object stays inside ("limit to selection"):
        the session's original selection, or for a click that starts a new
        session (``new_session``) the document's selection as it is now."""
        if not obj.get("selection_boundary"):
            return b""
        session = None if new_session else self.session
        if session is not None and session.boundary_mask is not None:
            return session.boundary_mask
        selection = session.original if session is not None else self._doc().selection()
        if kg.is_empty_selection(selection):
            return b""
        cache_key = (image.image_id, kg.selection_bounds(selection), id(session))
        if session is None and self._boundary_cache is not None and self._boundary_cache[0] == cache_key:
            return self._boundary_cache[1]
        mask = kg.selection_plane(selection, image.width, image.height,
                                  image.params["width"], image.params["height"])
        if session is not None:
            session.boundary_mask = mask
        else:
            self._boundary_cache = (cache_key, mask)
        return mask

    def click(self, x, y, right=False, shift=False, alt=False, ctrl=False) -> None:
        """A click at image pixel (x, y)."""
        log.info("click (%.1f, %.1f) right=%s shift=%s alt=%s ctrl=%s mode=%s operation=%s engine=%s",
                 x, y, right, shift, alt, ctrl, self.config.get("mode"), self.config.get("operation"), self.client.state)
        self._check_session()
        self._do_edit(*self._plan_edit(point=(x, y), shift=shift, alt=alt, ctrl=ctrl, label=0 if right else 1))

    def box_select(self, box, shift=False, alt=False, ctrl=False) -> None:
        log.info("box %s shift=%s alt=%s ctrl=%s mode=%s", [round(v, 1) for v in box], shift, alt, ctrl,
                 self.config.get("mode"))
        self._check_session()
        self._do_edit(*self._plan_edit(box=box, shift=shift, alt=alt, ctrl=ctrl))

    def _plan_edit(self, point=None, box=None, shift=False, alt=False, ctrl=False, label=1):
        """What a click (``point``) or a drag (``box``) does, for the click
        itself and for its preview alike: returns (op, edit) where ``edit(doc)``
        applies it to a SelectionDocument and returns the edited object's id,
        and op is "replace" (a new session), another op (a new object in the
        session), or None (a refinement of the active object)."""
        s = self.session
        active = s.doc.active if s is not None else None
        if (ctrl or label == 0) and active is not None:
            if point is not None:
                def edit(d):
                    o = d.active
                    if o["type"] == "points":
                        d.add_point(point[0], point[1], label)
                    else:
                        d.add_seed(point[0], point[1], label)
                    return o["id"]
            else:
                def edit(d):
                    o = d.active
                    if o["type"] == "points":
                        d.set_box(box)
                    else:
                        d.add_exemplar(box, 1)
                    return o["id"]
            return None, edit
        if point is not None and (ctrl or label == 0):
            op = "add" if label else "subtract"  # nothing to refine yet
        else:
            op = self._operation(shift, alt)
        sop = "add" if op == "replace" else op
        similar = self.config.get("mode") == "similar"
        sens = self.config.get("sensitivity")
        min_score = self.config.get("min_score")
        method = self._point_method()

        def edit(d):
            if similar:
                o = d.new_concept_object(sop, box=box, seed=point if box is None else None, min_score=min_score)
            else:
                o = d.new_points_object(sop, point, 1, box, sensitivity=sens, method=method)
            return o["id"]
        return op, edit

    def _do_edit(self, op, edit) -> None:
        if op is not None and (op == "replace" or self.session is None):
            self._end_session()
            if not self._start_session(op == "replace"):
                return
        s = self.session
        if s is None:
            return
        if op is not None:
            log.info("new object op=%s in %s, selection before: %s", op, s.name, kg.selection_bounds(s.original))
        edit(s.doc)
        s.last_edit = None
        self._after_edit()

    def select_by_text(self, text: str, op: str = "replace") -> None:
        text = (text or "").strip()
        if not text:
            return
        self._check_session()
        self._new_object(op, text=text)

    def finish(self) -> None:
        self._end_session()

    def cancel(self) -> None:
        self._end_session(cancel=True)

    def undo(self) -> None:
        if self.session and self.session.doc.undo():
            self._after_edit()

    def redo(self) -> None:
        if self.session and self.session.doc.redo():
            self._after_edit()

    def remove_last_prompt(self) -> None:
        if self.session and self.session.doc.remove_last_prompt():
            self._after_edit()

    def delete_object(self, oid: int) -> None:
        if self.session:
            self.session.doc.delete(oid)
            self._after_edit()

    def set_active_object(self, oid: int) -> None:
        if self.session:
            self.session.doc.set_active(oid)
            self.sessionChanged.emit()
            self._update_overlay()

    def active_sensitivity(self) -> float:
        s = self.session
        o = s.doc.active if s else None
        if o is not None and o["type"] == "points":
            return float(o.get("sensitivity", 0.0))
        return float(self.config.get("sensitivity"))

    def set_sensitivity(self, value: float, record: bool = True) -> None:
        """Sensitivity of the current object (and the default for new ones)."""
        value = max(-1.0, min(1.0, float(value)))
        self.config.set("sensitivity", value)
        s = self.session
        o = s.doc.active if s else None
        if o is not None and o["type"] == "points":
            # a run of changes to one object is one undo step
            rec = record and s.last_edit != ("sens", o["id"])
            s.doc.set_field(o["id"], "sensitivity", value, record=rec)
            s.last_edit = ("sens", o["id"])
            self._after_edit(keep_last_edit=True)
        self._refresh_hover_request()

    def nudge_sensitivity(self, step: float) -> None:
        s = self.session
        o = s.doc.active if s else None
        if o is not None and o["type"] == "concept":
            v = max(0.0, min(1.0, float(o.get("min_score", 0.5)) - step * 0.5))
            rec = s.last_edit != ("score", o["id"])
            s.doc.set_field(o["id"], "min_score", round(v, 3), record=rec)
            s.last_edit = ("score", o["id"])
            self._after_edit(keep_last_edit=True)
            return
        self.set_sensitivity(round(self.active_sensitivity() + step, 3))
        self._flash(f"{_('Sensitivity')}: {self.active_sensitivity():+.1f}", "info", 1.2)

    def set_min_score(self, value: float) -> None:
        self.config.set("min_score", float(value))
        s = self.session
        o = s.doc.active if s else None
        if o is not None and o["type"] == "concept":
            rec = s.last_edit != ("score", o["id"])
            s.doc.set_field(o["id"], "min_score", float(value), record=rec)
            s.last_edit = ("score", o["id"])
            self._after_edit(keep_last_edit=True)

    def source_changed(self):
        # A different layer or resolution invalidates the cached embedding.
        self._clear_hover()
        self._end_session()
        self.image = None
        if self.active:
            QTimer.singleShot(0, self._prefetch)

    def settings_changed(self) -> None:
        """Refinement settings changed: recompute the session's objects."""
        self._clear_hover()
        if self.session is not None:
            self._request_masks()
        self._update_overlay()

    def restart_engine(self) -> None:
        self._end_session()
        self._sent_images.clear()
        self.client.start()
        if self.active:
            QTimer.singleShot(0, self._prefetch)

    # ------------------------------------------------------------------
    # session
    # ------------------------------------------------------------------

    def _check_session(self) -> None:
        """End the session if the document, image or selection changed
        behind our back (another tool, a shortcut, painting...)."""
        s = self.session
        if s is None:
            return
        doc = self._doc()
        if doc is None or kg.doc_key(doc) != s.doc_key:
            self._end_session()
            return
        img = self._sync_image()
        if img is None or img.image_id != s.image.image_id:
            self._end_session()
            return
        if s.applied is not None and kg.selection_bounds(doc.selection()) != s.applied_bounds:
            self._end_session()

    def _new_object(self, op: str, point=None, box=None, text=None, similar=False) -> None:
        replace = op == "replace"
        if replace or self.session is None:
            self._end_session()
            if not self._start_session(replace):
                return
        sop = "add" if replace else op
        log.info("new object op=%s (as %s) in %s, selection before: %s", op, sop, self.session.name,
                 kg.selection_bounds(self.session.original))
        d = self.session.doc
        if text is not None:
            d.new_concept_object(sop, text=text, min_score=self.config.get("min_score"))
        elif similar:
            d.new_concept_object(sop, box=box, seed=point if box is None else None, min_score=self.config.get("min_score"))
        else:
            d.new_points_object(sop, point, 1, box, sensitivity=self.config.get("sensitivity"), method=self._point_method())
        self.session.last_edit = None
        self._after_edit()

    def _start_session(self, replace: bool) -> bool:
        doc = self._doc()
        if doc is None:
            self._flash(_("Open a document first"), "error")
            return False
        img = self._sync_image()
        if img is None:
            return False
        cur = doc.selection()
        original = cur.duplicate() if cur is not None else None
        base = None if replace or original is None else original.duplicate()
        self.session = Session(doc, kg.doc_key(doc), img, base, original)
        return True

    def _end_session(self, cancel: bool = False) -> None:
        s, self.session = self.session, None
        if s is None:
            return
        if s.requested:
            log.info("%s ended with %d mask(s) still pending (cancel=%s)", s.name, len(s.requested), cancel)
        for oid in list(s.requested):
            self.client.cancel(("mask", s.name, oid))
        if cancel and s.applied is not None:
            try:
                kg.set_document_selection(s.kdoc, s.original.duplicate() if s.original is not None else None,
                                          self.krita)
            except Exception as exc:
                log.warning("restoring the selection failed: %s", exc)
        self.sessionChanged.emit()
        self._update_overlay()

    def _after_edit(self, keep_last_edit: bool = False) -> None:
        if self.session is not None and not keep_last_edit:
            self.session.last_edit = None
        self._request_masks()
        self.sessionChanged.emit()
        self._update_overlay()

    def _request_masks(self) -> None:
        s = self.session
        if s is None:
            return
        objs = [self._with_color_options(o) for o in s.doc.to_objects()]
        live = [o["id"] for o in objs]
        post = self.config.post_params()
        self._ensure_image_sent(s.image)
        for o in objs:
            key = object_key(o, post)
            cur = s.masks.get(o["id"])
            if (cur is not None and cur[0] == key) or s.requested.get(o["id"]) == key:
                continue
            if self._take_preview(s, o, key):
                continue
            s.requested[o["id"]] = key
            log.info("request mask %s/%s type=%s op=%s image=%s", s.name, o["id"], o["type"], o["op"], s.image.image_id)
            params = {
                "image_id": s.image.image_id,
                "doc": s.name,
                "object": o,
                "live_ids": live,
                "post": post,
                "output": {"mode": "full"},
            }
            self.client.submit(
                "object_mask",
                params,
                payload=self._boundary_mask(o, s.image),
                callback=functools.partial(self._on_mask, s, o["id"], key),
                slot=("mask", s.name, o["id"]),
                priority=P_MASK,
            )
        self._maybe_apply()

    def _take_preview(self, s: Session, o: dict, key: str) -> bool:
        """Use the shown preview as the mask of the object just clicked, when it
        was made for exactly this object: what was shown is what is selected."""
        pv = self._click_preview
        if pv is None or pv["mask_key"] != mask_key(o, self.config.post_params()) or pv["image_id"] != s.image.image_id:
            return False
        if pv["boundary"] != zlib.crc32(self._boundary_mask(o, s.image)):
            return False
        self._click_preview = None
        r = pv["result"]
        sel = None
        if not r.get("empty"):
            sel = kg.make_selection(pv["payload"][: r["width"] * r["height"]], r["x"], r["y"], r["width"], r["height"])
        else:
            self._flash(_("Nothing found"), "info", 2.0)
        log.info("mask %s/%s taken from the preview: empty=%s box=%s", s.name, o["id"], r.get("empty"),
                 [r.get(k) for k in ("x", "y", "width", "height")])
        s.masks[o["id"]] = (key, sel, r)
        return True

    def _on_mask(self, s: Session, oid: int, key: str, ok, result, payload, error) -> None:
        if s is not self.session or s.requested.get(oid) != key:
            log.info("mask %s/%s superseded (ok=%s)", s.name, oid, ok)
            return  # superseded
        del s.requested[oid]
        log.info("mask %s/%s ok=%s empty=%s box=%s %s ms error=%s", s.name, oid, ok,
                 (result or {}).get("empty"), [(result or {}).get(k) for k in ("x", "y", "width", "height")],
                 (result or {}).get("_elapsed_ms"), error)
        if not ok:
            if result is None:
                # the engine stopped or crashed: its state is shown instead, and
                # the masks are requested again once it is ready
                self.sessionChanged.emit()
                return
            if result.get("code") == 404 and s.resends < MAX_IMAGE_RESENDS:
                # the engine dropped the image: send it again
                s.resends += 1
                self._sent_images.discard(s.image.image_id)
                self._request_masks()
                return
            self._flash(error or _("Engine error"), "error", 6.0)
            self.sessionChanged.emit()
            return
        s.resends = 0
        sel = None
        if not result.get("empty"):
            sel = kg.make_selection(payload[: result["width"] * result["height"]], result["x"], result["y"], result["width"], result["height"])
        else:
            self._flash(_("Nothing found"), "info", 2.0)
        s.masks[oid] = (key, sel, result)
        self._maybe_apply()
        self.sessionChanged.emit()

    def _maybe_apply(self) -> None:
        s = self.session
        if s is None:
            return
        post = self.config.post_params()
        objs = [self._with_color_options(o) for o in s.doc.to_objects()]
        comp = []
        for o in objs:
            m = s.masks.get(o["id"])
            if m is None or m[0] != object_key(o, post):
                if m is not None and o["id"] not in s.requested:
                    # a stale mask that nobody is fetching any more: fetch it
                    log.info("mask %s/%s is stale, requesting it again", s.name, o["id"])
                    QTimer.singleShot(0, self._request_masks)
                return  # wait for the rest
            comp.append((o["id"], o["op"], m[0]))
        limit = self.config.get("limit_selection") and not kg.is_empty_selection(s.original)
        comp = tuple(comp)
        if comp == s.applied and limit == s.applied_limit:
            return
        if s.applied is None and not comp:
            return  # nothing done yet
        final = s.base.duplicate() if s.base is not None else kg.empty_selection()
        for o in objs:
            sel = s.masks[o["id"]][1]
            op = o["op"]
            if limit and sel is not None:
                sel = sel.duplicate()
                sel.intersect(s.original)
            if op == "xor" and sel is not None:
                final.symmetricdifference(sel)
            elif op == "add" and sel is not None:
                final.add(sel)
            elif op == "subtract" and sel is not None:
                final.subtract(sel)
            elif op == "intersect":
                if sel is None:
                    final = kg.empty_selection()
                else:
                    final.intersect(sel)
        try:
            log.info("apply %s: %d object(s) -> %s", s.name, len(comp),
                     "empty" if kg.is_empty_selection(final) else kg.selection_bounds(final))
            kg.set_document_selection(s.kdoc, final, self.krita)
            if not kg.is_empty_selection(final):
                s.had_selection = True
            s.applied_limit = limit
            s.applied = comp
            s.applied_bounds = kg.selection_bounds(s.kdoc.selection())
        except Exception as exc:
            log.exception("setting the selection failed")
            self._flash(str(exc), "error")

    # ------------------------------------------------------------------
    # image
    # ------------------------------------------------------------------

    def _sync_image(self) -> ImageRef | None:
        """Make sure the engine has the current pixels; returns the image."""
        doc = self._doc()
        if doc is None:
            return None
        merged = self.config.get("sample") != "layer"
        labels = None
        if self.config.get("sample") == "labels":
            labels = {int(v) for v in self.config.get("labels").split(",") if v.isdigit()}
            if not labels:
                self._flash(_("Choose a color label"), "info")
                return None
        sig = kg.image_signature(doc, merged, labels)
        if self.image is not None and self.image.sig == sig:
            self._ensure_image_sent(self.image)
            return self.image
        try:
            params, payload = kg.capture_image(doc, merged, int(self.config.get("max_side")), labels)
        except Exception as exc:
            log.exception("capturing the image failed")
            self._flash(str(exc), "error")
            return None
        import zlib

        image_id = f"{sig}:{params['width']}x{params['height']}:{zlib.crc32(payload):08x}"
        ref = ImageRef(sig, image_id, int(doc.width()), int(doc.height()), params, payload)
        self.image = ref
        self._hover = None
        self._ensure_image_sent(ref)
        return ref

    def _ensure_image_sent(self, ref: ImageRef) -> None:
        if ref.image_id in self._sent_images:
            return
        self._sent_images.add(ref.image_id)
        params = dict(ref.params)
        params["image_id"] = ref.image_id

        def done(ok, result, payload, error):
            if not ok:
                self._sent_images.discard(ref.image_id)
                if result is not None:  # (None: the engine stopped; its state says so)
                    self._flash(error or _("Engine error"), "error", 6.0)

        self.client.submit("add_image", params, ref.payload, callback=done, slot=("image", ref.image_id), priority=P_IMAGE)
        if self.config.get("mode") not in ("color", "boundary"):
            self.client.submit("prepare", {"image_id": ref.image_id}, slot=("prepare",), priority=P_IMAGE)

    def _prefetch(self) -> None:
        if self.active and self._doc() is not None:
            self._sync_image()

    # ------------------------------------------------------------------
    # hover preview
    # ------------------------------------------------------------------

    def _hover_op(self, mods) -> str:
        shift, alt, ctrl = mods
        if ctrl:
            return "refine+"
        return self._operation(shift, alt)

    def _hover_at(self, wpos, mods) -> None:
        if self._held_keys or (self._press and self._press["button"] != B.LeftButton):
            self._clear_hover()
            return
        ipt = self.widget_to_image(wpos)
        dragging = self._press is not None and self._press["drag"]
        # A box may be dragged past the image edge: it is clipped, not dropped.
        if ipt is None or (not dragging and not self._inside_image(ipt)):
            self._clear_hover()
            return
        self._hover_mods_op = self._hover_op(mods)
        self._show_cursor()
        if tuple(mods) != self._hover_mods:
            self._hover_mods = tuple(mods)
            self._hover_sent_wpos = None  # another op makes another object: ask again
        if self._hover is not None and self._hover["op"] != self._hover_mods_op:
            self._hover["op"] = self._hover_mods_op
            self._update_overlay()
        if self._hover_sent_wpos is not None and distance(wpos, self._hover_sent_wpos) < 1.0:
            self._hover_want = None
            return
        # Throttle, don't debounce, in every mode: a debounced "similar" preview
        # starts its search only after the pointer rests, so the click that
        # follows finds nothing cached and waits for a whole search.
        # EngineClient coalesces queued work in the hover slot behind clicks.
        self._hover_want = (ipt, QPointF(wpos))
        if self.client.state == READY and not self._hover_timer.isActive():
            self._hover_timer.start(min(100, max(0, self.config.get("hover_delay"))))

    def _refresh_hover_request(self) -> None:
        self._hover_gen += 1
        if self._hover_want is not None or self._hover is not None:
            self._hover_sent_wpos = None
            if self._mouse_wpos is not None:
                ipt = self.widget_to_image(self._mouse_wpos)
                dragging = self._press is not None and self._press["drag"]
                if ipt is None or (not dragging and not self._inside_image(ipt)):
                    self._clear_hover()  # zoomed/panned so the image is no longer under the cursor
                    return
                self._hover_want = (ipt, QPointF(self._mouse_wpos))
                self._hover_timer.start(0)

    def _send_hover(self) -> None:
        want, self._hover_want = self._hover_want, None
        if want is None or not self.active or self.client.state != READY:
            return
        ipt, wpos = want
        if ipt is None:
            return
        img = self.image or self._sync_image()
        if img is None:
            return
        self._ensure_image_sent(img)
        self._hover_sent_wpos = wpos
        gen = self._hover_gen
        # Build the very object the click (or the drag) would make, on a copy
        # of the session, and ask for it exactly like the click does: same
        # resolution and post-processing, so that the preview *is* the result.
        shift, alt, ctrl = self._press["mods"] if self._press is not None else self._hover_mods
        drag = self.drag_view()
        if drag:
            box = self._clip_box(drag["box"])
            if box is None:
                return
            op, edit = self._plan_edit(box=box, shift=shift, alt=alt, ctrl=ctrl)
            kind, point = "box", None
        else:
            box, point = None, (ipt.x(), ipt.y())
            op, edit = self._plan_edit(point=point, shift=shift, alt=alt, ctrl=ctrl)
            kind = "point"
        new_session = op is not None and (op == "replace" or self.session is None)
        doc = SelectionDocument() if new_session else copy.deepcopy(self.session.doc)
        oid = edit(doc)
        objs = [o for o in doc.to_objects() if o["id"] == oid]
        if not objs:
            return
        obj = self._with_color_options(objs[0])
        post = self.config.post_params()
        boundary = self._boundary_mask(obj, img, new_session=new_session)
        desc = {
            "kind": kind,
            "point": point,
            "box": box,
            "wpos": QPointF(wpos),
            "key": object_key(obj, post),
            "mask_key": mask_key(obj, post),
            "settings": self._preview_settings(),
            "image_id": img.image_id,
            "boundary": zlib.crc32(boundary),
            "limit": self._limit_selection(new_session),
        }
        params = {
            "image_id": img.image_id,
            "doc": "hover",
            "object": obj,
            "post": post,
            "output": {"mode": "full", "edge": True},
            "ephemeral": True,
        }
        self.client.submit("object_mask", params, payload=boundary,
                           callback=functools.partial(self._on_hover, img.image_id, gen, desc), slot="hover",
                           priority=P_HOVER)

    def _limit_selection(self, new_session: bool):
        """The selection a result is clipped to ("limit to selection"), if any."""
        if not self.config.get("limit_selection"):
            return None
        sel = self._doc().selection() if new_session or self.session is None else self.session.original
        return None if kg.is_empty_selection(sel) else sel

    def _on_hover(self, image_id, gen, desc, ok, result, payload, error) -> None:
        if not ok and result is not None:
            self._hover_errors += 1
            if self._hover_errors in (1, 10, 100) or self._hover_errors % 1000 == 0:
                log.warning("preview failed (%d times): %s", self._hover_errors, error)
        if not ok or not self.active or self.image is None or image_id != self.image.image_id:
            return
        if gen != self._hover_gen:
            return  # cursor left, click completed or settings changed
        hover = dict(desc, result=result, payload=bytes(payload or b""), op=self._hover_mods_op, rendered_op=None)
        if result.get("empty"):
            hover.update(alpha=None, edge_alpha=None, x=0, y=0, w=0, h=0)
        else:
            x, y, w, h = result["x"], result["y"], result["width"], result["height"]
            alpha = kg.alpha_qimage(payload, w, h)
            if desc["limit"] is not None:
                alpha = kg.clip_alpha(alpha, desc["limit"], x, y)
            edge = kg.alpha_qimage(payload, w, h, offset=w * h) if result.get("edge") else None
            hover.update(alpha=alpha, edge_alpha=edge, x=x, y=y, w=w, h=h)
        self._hover = hover
        self._update_overlay()

    def _refresh_hover_colour(self, ev) -> None:
        # on a modifier key event, modifiers() is the state *before* the key
        mods = list(_mods(ev))
        idx = {K.Key_Shift: 0, K.Key_Alt: 1, K.Key_Control: 2}.get(ev.key())
        if idx is not None:
            mods[idx] = ev.type() == ET.KeyPress
        self._hover_mods_op = self._hover_op(tuple(mods))
        self._show_cursor()
        if tuple(mods) != self._hover_mods:
            self._hover_mods = tuple(mods)
            self._refresh_hover_request()  # another op makes another object: ask again
        if self._hover is not None:
            self._hover["op"] = self._hover_mods_op
            self._update_overlay()

    def _clear_hover(self) -> None:
        self._hover_gen += 1
        self.client.cancel("hover")
        self._hover_timer.stop()
        self._hover_want = None
        self._hover_sent_wpos = None
        if self._hover is not None:
            self._hover = None
            self._update_overlay()

    def hover_view(self):
        """Hover preview for the overlay (images coloured for the current op)."""
        h = self._hover
        if h is None or h["alpha"] is None:
            return None
        if h["rendered_op"] != h["op"]:
            col = OP_COLOURS.get(h["op"], QColor(30, 150, 255))
            h["fill"] = tinted(h["alpha"], col, self.config.get("hover_opacity") / 100.0)
            h["edge"] = tinted(h["edge_alpha"], col.lighter(130), 0.95) if h["edge_alpha"] is not None else None
            h["rendered_op"] = h["op"]
        return h

    def drag_view(self):
        p = self._press
        if p is None or not p["drag"]:
            return None
        a = self.widget_to_image(p["wpos"])
        b = self.widget_to_image(p["cur"])
        if a is None or b is None:
            return None
        shift, alt, ctrl = p["mods"]
        return {"box": [a.x(), a.y(), b.x(), b.y()], "op": "refine+" if ctrl else self._operation(shift, alt)}

    # ------------------------------------------------------------------
    # status
    # ------------------------------------------------------------------

    def _flash(self, text: str, kind: str = "info", seconds: float = 4.0) -> None:
        self._message = (text, kind, time.monotonic() + seconds)
        self.statusChanged.emit(kind, text)
        self._update_overlay()

    def bubble(self):
        """(text, kind, position) of the status bubble next to the cursor."""
        pos = self._mouse_wpos
        st = self.client.state
        if st in (STARTING, LOADING):
            return f"{_('Loading SAM 3.1…')} {self.client.loading_seconds():.0f}s", "busy", pos
        if st == ERROR:
            return f"{_('Engine error')}: {self.client.detail}"[:300], "error", pos
        text, kind, until = self._message
        if text and time.monotonic() < until:
            return text, kind, pos
        if self.session is not None and self.session.requested:
            # also while a preview search still holds the engine: the click
            # waits behind it and must not look as if nothing happened
            secs = self.client.inflight_seconds()
            if secs > SLOW_REQUEST_S:
                return f"{_('Segmenting…')} {secs:.0f}s — {_('stuck? Restart the engine in the docker')}", "busy", pos
            return _("Segmenting…"), "busy", pos
        return "", "", pos

    def status_text(self) -> tuple[str, str]:
        st = self.client.state
        if st == STOPPED:
            return st, _("Engine stopped")
        if st == STARTING:
            return st, _("Starting engine…")
        if st == LOADING:
            return st, f"{_('Loading SAM 3.1…')} {self.client.loading_seconds():.0f}s"
        if st == READY:
            return st, f"{_('Ready')} · {self.client.detail}"
        return st, f"{_('Engine error')}: {self.client.detail}"

    def _on_engine_state(self, state, detail) -> None:
        if state == STARTING:
            self._sent_images.clear()
        if state == READY and self.active:
            QTimer.singleShot(0, self._prefetch)
            if self._hover_want is not None:
                self._hover_timer.start(0)
            if self.session is not None:  # requests lost in a crash/restart
                QTimer.singleShot(0, self._request_masks)
        st, text = self.status_text()
        self.statusChanged.emit(st, text)
        self._update_overlay()

    def _on_tick(self) -> None:
        """Repaint when Krita moved the view (zoom/pan/rotate) or to animate."""
        if self.overlay is None:
            return
        animating = self.client.state in (STARTING, LOADING) or self.bubble()[1] == "busy"
        xf = self.image_to_widget()
        k = kg.transform_key(xf) if xf is not None else None
        flashing = bool(self._message[0]) and time.monotonic() < self._message[2] + 0.2
        if k != self._last_xform and self._last_xform is not None:
            self._refresh_hover_request()
        self._check_preview_current()
        if k != self._last_xform or animating or flashing:
            self._last_xform = k
            self._update_overlay()
        if self.client.state in (STARTING, LOADING):
            self.statusChanged.emit(*self.status_text())

    def _check_preview_current(self) -> None:
        """A preview made with other settings, or on an image that changed
        since, is not what a click would select: drop it and make it again."""
        if self._mouse_wpos is None or (self._hover is None and self._hover_want is None):
            return
        h = self._hover
        stale = h is not None and h["settings"] != self._preview_settings()
        now = time.monotonic()
        if not stale and now - self._image_checked >= IMAGE_CHECK_S and self.image is not None:
            self._image_checked = now
            img = self._sync_image()
            stale = img is not None and h is not None and h["image_id"] != img.image_id
        if stale:
            log.info("preview is out of date: made again")
            self._remake_preview()

    def _remake_preview(self) -> None:
        self._hover_gen += 1  # (a result still on its way is out of date too)
        self._hover = None
        self._hover_sent_wpos = None
        self._hover_want = None
        if self._mouse_wpos is not None and self._press is None:
            ipt = self.widget_to_image(self._mouse_wpos)
            if ipt is not None and self._inside_image(ipt):
                self._hover_want = (ipt, QPointF(self._mouse_wpos))
                self._hover_timer.start(0)
        self._update_overlay()

    def _update_overlay(self) -> None:
        if self.overlay is not None:
            try:
                self.overlay.follow_canvas()
                self.overlay.update()
            except RuntimeError:
                self.overlay = None


_TOOL: MagicWandTool | None = None


def get_tool() -> MagicWandTool:
    global _TOOL
    if _TOOL is None:
        _TOOL = MagicWandTool()
    return _TOOL
