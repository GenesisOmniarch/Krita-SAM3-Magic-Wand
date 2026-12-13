"""Interactive SAM3 Magic Wand dialog (GTK 3).

The dialog only talks to two things:

* a :class:`~sam3wand.client.Sam3Client` (the inference server), and
* a *host* object that knows the image and how to apply a mask.  Inside
  GIMP that is :class:`sam3wand.gimp_host.GimpHost`; tests use a fake host.

Host interface::

    host.title                     -> str
    host.load_pixels(sample_merged) -> (bytes RGBA, width, height)
    host.apply_mask(mask_bytes, width, height, op, save_channel) -> None
"""

from __future__ import annotations

import threading
import traceback
import uuid

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_foreign("cairo")
import cairo  # noqa: E402
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

from .client import Sam3Client, decode_plane, load_ui_state, save_ui_state, unpad_plane  # noqa: E402
from .document import SelectionDocument  # noqa: E402
from .i18n import _, translate_progress  # noqa: E402

DRAG_THRESHOLD = 4.0
BASE_MAX_SIDE = 2048

SEL_RGBA = (0.15, 0.55, 1.0, 0.33)
ACTIVE_ADD_RGBA = (1.0, 0.65, 0.1, 0.30)
ACTIVE_SUB_RGBA = (1.0, 0.15, 0.15, 0.35)
EDGE_RGBA = (1.0, 0.95, 0.1, 1.0)
POS_RGB = (0.1, 0.85, 0.25)
NEG_RGB = (0.95, 0.15, 0.15)

OP_LABELS = [("add", "Add"), ("subtract", "Subtract"), ("intersect", "Intersect")]
APPLY_LABELS = [("replace", "Replace"), ("add", "Add"), ("subtract", "Subtract"), ("intersect", "Intersect")]


def _a8_surface(plane: dict):
    """Encoded server plane -> (cairo A8 surface, backing buffer)."""
    w, h = plane["width"], plane["height"]
    stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_A8, w)
    raw = decode_plane(plane)
    if plane["stride"] == stride:
        buf = bytearray(raw)
    else:  # repack rows to cairo's stride
        src = unpad_plane(plane, raw)
        buf = bytearray(stride * h)
        for y in range(h):
            buf[y * stride : y * stride + w] = src[y * w : (y + 1) * w]
    return cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_A8, w, h, stride), buf


# ---------------------------------------------------------------------------
# background request runner
# ---------------------------------------------------------------------------


class LatestOnlyWorker:
    """Runs ``fn(request)`` on a thread; only the newest pending request runs."""

    def __init__(self, fn, on_done):
        self._fn = fn
        self._on_done = on_done
        self._lock = threading.Lock()
        self._pending = None
        self._busy = False

    @property
    def busy(self) -> bool:
        return self._busy

    def submit(self, req) -> None:
        with self._lock:
            self._pending = req
            if self._busy:
                return
            self._busy = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while True:
            with self._lock:
                req, self._pending = self._pending, None
                if req is None:
                    self._busy = False
                    return
            try:
                res, err = self._fn(req), None
            except Exception as exc:  # delivered to the UI
                res, err = None, exc
                traceback.print_exc()
            GLib.idle_add(self._deliver, req, res, err)

    def _deliver(self, req, res, err):
        stale = self._pending is not None
        self._on_done(req, res, err, stale)
        return False


# ---------------------------------------------------------------------------
# canvas
# ---------------------------------------------------------------------------


class Canvas(Gtk.DrawingArea):
    def __init__(self, owner: "WandDialog"):
        super().__init__()
        self.owner = owner
        self.set_size_request(480, 360)
        self.set_can_focus(True)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.base = None  # GdkPixbuf at reduced size
        self.img_w = self.img_h = 1
        self.scale = 1.0  # display px per image px
        self.ox = self.oy = 0.0
        self.fit_mode = True
        self.sel = self.edge = self.active = None  # (surface, buffer, scale)
        self.active_op = "add"
        self._press = None  # (x, y, button, state)
        self._drag_rect = None
        self._pan = None
        self._hover = None
        self.connect("draw", self._on_draw)
        self.connect("button-press-event", self._on_press)
        self.connect("button-release-event", self._on_release)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("scroll-event", self._on_scroll)
        self.connect("size-allocate", lambda *a: self.fit_mode and self.fit())
        self.connect("realize", self._on_realize)
        self.connect("leave-notify-event", self._on_leave)

    # -- image / overlays ----------------------------------------------------------

    def set_image(self, rgba: bytes, w: int, h: int) -> None:
        self.img_w, self.img_h = w, h
        pb = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(rgba), GdkPixbuf.Colorspace.RGB, True, 8, w, h, w * 4)
        s = min(1.0, BASE_MAX_SIDE / float(max(w, h)))
        if s < 1.0:
            pb = pb.scale_simple(max(1, round(w * s)), max(1, round(h * s)), GdkPixbuf.InterpType.BILINEAR)
        else:
            pb = pb.copy()  # own the pixels; ``rgba`` may be released
        self.base = pb
        self.clear_overlays()
        self.fit()

    def clear_overlays(self) -> None:
        self.sel = self.edge = self.active = None
        self.queue_draw()

    def set_overlays(self, result: dict, active_op: str) -> None:
        def mk(key):
            if key not in result:
                return None
            surf, buf = _a8_surface(result[key])
            return surf, buf, result[key]["width"] / float(self.img_w)

        self.sel, self.edge, self.active = mk("selection"), mk("edge"), mk("active")
        self.active_op = active_op
        self.queue_draw()

    # -- view transform --------------------------------------------------------------

    def fit(self) -> None:
        alloc = self.get_allocation()
        if alloc.width <= 1 or alloc.height <= 1:
            return
        pad = 8
        self.scale = min((alloc.width - 2 * pad) / self.img_w, (alloc.height - 2 * pad) / self.img_h)
        self.scale = max(self.scale, 1e-4)
        self.ox = (alloc.width - self.img_w * self.scale) / 2.0
        self.oy = (alloc.height - self.img_h * self.scale) / 2.0
        self.fit_mode = True
        self.queue_draw()

    def zoom_at(self, factor: float, wx: float, wy: float) -> None:
        ix, iy = self.to_image(wx, wy)
        self.scale = min(max(self.scale * factor, 0.01), 64.0)
        self.ox = wx - ix * self.scale
        self.oy = wy - iy * self.scale
        self.fit_mode = False
        self.queue_draw()

    def to_image(self, wx: float, wy: float) -> tuple[float, float]:
        return (wx - self.ox) / self.scale, (wy - self.oy) / self.scale

    def to_widget(self, ix: float, iy: float) -> tuple[float, float]:
        return ix * self.scale + self.ox, iy * self.scale + self.oy

    def inside(self, ix: float, iy: float) -> bool:
        return 0 <= ix < self.img_w and 0 <= iy < self.img_h

    # -- drawing -------------------------------------------------------------------------

    def _on_realize(self, *_):
        win = self.get_window()
        if win is not None:
            try:
                win.set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "crosshair"))
            except Exception:
                pass

    def _paint_mask(self, cr, layer, rgba, nearest=False) -> None:
        if layer is None:
            return
        surf, _buf, s = layer
        cr.save()
        cr.translate(self.ox, self.oy)
        cr.scale(self.scale / s, self.scale / s)
        cr.set_source_rgba(*rgba)
        pat = cairo.SurfacePattern(surf)
        pat.set_filter(cairo.FILTER_NEAREST if nearest else cairo.FILTER_GOOD)
        cr.mask(pat)
        cr.restore()

    def _on_draw(self, _w, cr) -> bool:
        alloc = self.get_allocation()
        cr.set_source_rgb(0.16, 0.16, 0.17)
        cr.paint()
        if self.base is None:
            return False
        # checkerboard under transparent pixels
        x0, y0 = self.to_widget(0, 0)
        x1, y1 = self.to_widget(self.img_w, self.img_h)
        cr.save()
        cr.rectangle(x0, y0, x1 - x0, y1 - y0)
        cr.clip()
        cr.set_source_rgb(0.6, 0.6, 0.6)
        cr.paint()
        cr.set_source_rgb(0.4, 0.4, 0.4)
        step = 12
        for yy in range(int(max(y0, 0)) // step * step, int(min(y1, alloc.height)) + step, step):
            for xx in range(int(max(x0, 0)) // step * step, int(min(x1, alloc.width)) + step, step):
                if (xx // step + yy // step) % 2:
                    cr.rectangle(xx, yy, step, step)
        cr.fill()
        # image
        bs = self.base.get_width() / float(self.img_w)
        cr.translate(self.ox, self.oy)
        cr.scale(self.scale / bs, self.scale / bs)
        Gdk.cairo_set_source_pixbuf(cr, self.base, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_NEAREST if self.scale / bs > 2 else cairo.FILTER_GOOD)
        cr.paint()
        cr.restore()

        self._paint_mask(cr, self.sel, SEL_RGBA)
        if self.active is not None:
            self._paint_mask(cr, self.active, ACTIVE_SUB_RGBA if self.active_op == "subtract" else ACTIVE_ADD_RGBA)
        self._paint_mask(cr, self.edge, EDGE_RGBA, nearest=True)
        self._draw_prompts(cr)
        if self._drag_rect is not None:
            ax, ay, bx, by, neg = self._drag_rect
            cr.set_line_width(1.5)
            cr.set_dash([6, 4])
            cr.set_source_rgb(*(NEG_RGB if neg else (1, 1, 1)))
            cr.rectangle(min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay))
            cr.stroke()
            cr.set_dash([])
        return False

    def _draw_prompts(self, cr) -> None:
        doc = self.owner.doc
        for o in doc.objects:
            is_active = o["id"] == doc.active_id
            if o["type"] == "points":
                if o.get("box"):
                    bx0, by0 = self.to_widget(o["box"][0], o["box"][1])
                    bx1, by1 = self.to_widget(o["box"][2], o["box"][3])
                    cr.set_line_width(2.0 if is_active else 1.0)
                    cr.set_dash([5, 3])
                    cr.set_source_rgba(1, 1, 1, 0.95 if is_active else 0.5)
                    cr.rectangle(min(bx0, bx1), min(by0, by1), abs(bx1 - bx0), abs(by1 - by0))
                    cr.stroke()
                    cr.set_dash([])
                for x, y, lab in o["points"]:
                    wx, wy = self.to_widget(x, y)
                    r = 6.0 if is_active else 4.0
                    cr.arc(wx, wy, r + 1.5, 0, 6.2832)
                    cr.set_source_rgba(1, 1, 1, 0.95 if is_active else 0.6)
                    cr.fill()
                    cr.arc(wx, wy, r, 0, 6.2832)
                    cr.set_source_rgb(*(POS_RGB if lab == 1 else NEG_RGB))
                    cr.fill()
                    cr.set_source_rgb(1, 1, 1)
                    cr.set_line_width(1.6)
                    cr.move_to(wx - r * 0.55, wy)
                    cr.line_to(wx + r * 0.55, wy)
                    if lab == 1:
                        cr.move_to(wx, wy - r * 0.55)
                        cr.line_to(wx, wy + r * 0.55)
                    cr.stroke()
            else:
                for b in o["boxes"]:
                    bx0, by0 = self.to_widget(b[0], b[1])
                    bx1, by1 = self.to_widget(b[2], b[3])
                    cr.set_line_width(2.0 if is_active else 1.0)
                    cr.set_source_rgb(*((0.2, 0.9, 1.0) if b[4] == 1 else (1.0, 0.3, 0.8)))
                    cr.rectangle(min(bx0, bx1), min(by0, by1), abs(bx1 - bx0), abs(by1 - by0))
                    cr.stroke()
                if is_active:
                    for inst in self.owner.instances_of(o["id"]):
                        bb = inst.get("bbox")
                        if not bb:
                            continue
                        bx0, by0 = self.to_widget(bb[0], bb[1])
                        bx1, by1 = self.to_widget(bb[2], bb[3])
                        cr.set_line_width(1.0)
                        if inst["selected"]:
                            cr.set_dash([])
                            cr.set_source_rgba(1, 1, 1, 0.8)
                        else:
                            cr.set_dash([3, 3])
                            cr.set_source_rgba(0.7, 0.7, 0.7, 0.7)
                        cr.rectangle(bx0, by0, bx1 - bx0, by1 - by0)
                        cr.stroke()
                        cr.set_dash([])
                        cr.move_to(bx0 + 2, by0 + 11)
                        cr.set_font_size(10)
                        cr.show_text(f"{inst['score']:.2f}")

    # -- input ----------------------------------------------------------------------------

    def _on_leave(self, *_):
        self.owner.set_coords(None)

    def _on_press(self, _w, ev) -> bool:
        self.grab_focus()
        if ev.type != Gdk.EventType.BUTTON_PRESS:
            return True
        if ev.button == 2 or (ev.button == 1 and self.owner.space_down):
            self._pan = (ev.x, ev.y, self.ox, self.oy)
            return True
        if ev.button in (1, 3):
            self._press = (ev.x, ev.y, ev.button, ev.state)
        return True

    def _on_motion(self, _w, ev) -> bool:
        ix, iy = self.to_image(ev.x, ev.y)
        self.owner.set_coords((ix, iy) if self.inside(ix, iy) else None)
        if self._pan is not None:
            x0, y0, ox, oy = self._pan
            self.ox, self.oy = ox + ev.x - x0, oy + ev.y - y0
            self.fit_mode = False
            self.queue_draw()
            return True
        if self._press is not None:
            px, py, button, state = self._press
            if self._drag_rect is not None or abs(ev.x - px) + abs(ev.y - py) > DRAG_THRESHOLD:
                neg = button == 3 or bool(state & Gdk.ModifierType.MOD1_MASK)
                self._drag_rect = (px, py, ev.x, ev.y, neg)
                self.queue_draw()
        return True

    def _on_release(self, _w, ev) -> bool:
        if self._pan is not None:
            self._pan = None
            return True
        if self._press is None:
            return True
        px, py, button, state = self._press
        self._press = None
        if self._drag_rect is not None:
            ax, ay, bx, by, _neg = self._drag_rect
            self._drag_rect = None
            i0 = self.to_image(min(ax, bx), min(ay, by))
            i1 = self.to_image(max(ax, bx), max(ay, by))
            box = [
                min(max(i0[0], 0), self.img_w),
                min(max(i0[1], 0), self.img_h),
                min(max(i1[0], 0), self.img_w),
                min(max(i1[1], 0), self.img_h),
            ]
            if box[2] - box[0] >= 2 and box[3] - box[1] >= 2:
                self.owner.on_canvas_box(box, button, state)
            self.queue_draw()
            return True
        ix, iy = self.to_image(px, py)
        if self.inside(ix, iy):
            self.owner.on_canvas_click(ix, iy, button, state)
        return True

    def _on_scroll(self, _w, ev) -> bool:
        dy = 0.0
        if ev.direction == Gdk.ScrollDirection.UP:
            dy = -1.0
        elif ev.direction == Gdk.ScrollDirection.DOWN:
            dy = 1.0
        elif ev.direction == Gdk.ScrollDirection.SMOOTH:
            ok, _dx, sdy = ev.get_scroll_deltas()
            dy = sdy if ok else 0.0
        if dy:
            self.zoom_at(1.2 ** (-dy), ev.x, ev.y)
        return True


# ---------------------------------------------------------------------------
# dialog
# ---------------------------------------------------------------------------


class WandDialog:
    def __init__(self, host, client: Sam3Client, cfg: dict, dialog_factory=None):
        self.host = host
        self.client = client
        self.cfg = cfg
        self.doc = SelectionDocument()
        self.doc_id = "dlg-" + uuid.uuid4().hex[:12]
        self.image_id: str | None = None
        self.ready = False
        self.space_down = False
        self.result_ok = False
        self._last_result: dict | None = None
        self._applying = False
        self._closing = False
        self._updating_ui = False
        self._drop_thread = None
        self.ui_state = load_ui_state()
        self._worker = LatestOnlyWorker(self.client.compose, self._on_compose_done)

        factory = dialog_factory or (lambda title: Gtk.Dialog(title=title))
        self.dialog = factory(_("SAM3 Magic Wand") + " — " + host.title)
        self.dialog.set_default_size(*self.ui_state.get("window_size", [1180, 780]))
        self.dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        self.apply_btn = self.dialog.add_button(_("Apply"), Gtk.ResponseType.APPLY)
        self.ok_btn = self.dialog.add_button(_("OK"), Gtk.ResponseType.OK)
        self.dialog.set_default_response(Gtk.ResponseType.OK)
        self.dialog.connect("response", self._on_response)
        self.dialog.connect("delete-event", self._on_delete)
        self.dialog.connect("key-press-event", self._on_key)
        self.dialog.connect("key-release-event", self._on_key_release)
        self._build()
        self._set_interactive(False)

    # -- construction ------------------------------------------------------------------

    def _build(self) -> None:
        area = self.dialog.get_content_area()
        area.set_spacing(0)
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        area.pack_start(paned, True, True, 0)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.canvas = Canvas(self)
        frame = Gtk.Frame()
        frame.add(self.canvas)
        left.pack_start(frame, True, True, 0)
        status = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        status.set_border_width(4)
        self.spinner = Gtk.Spinner()
        status.pack_start(self.spinner, False, False, 0)
        self.status_lbl = Gtk.Label(label=_("Connecting to SAM3 server…"), xalign=0)
        self.status_lbl.set_ellipsize(3)  # PANGO_ELLIPSIZE_END
        status.pack_start(self.status_lbl, True, True, 0)
        self.coord_lbl = Gtk.Label(label="", xalign=1)
        self.coord_lbl.set_width_chars(14)
        status.pack_start(self.coord_lbl, False, False, 0)
        fit_btn = Gtk.Button(label=_("Fit"))
        fit_btn.connect("clicked", lambda *_: self.canvas.fit())
        status.pack_start(fit_btn, False, False, 0)
        left.pack_start(status, False, False, 0)
        paned.pack1(left, True, False)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        side.set_border_width(8)
        side.set_size_request(300, -1)
        scroller.add(side)
        paned.pack2(scroller, False, False)
        self._side = side

        # tool mode
        tool_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.tool_obj = Gtk.RadioButton.new_with_label_from_widget(None, _("Object (click / box)"))
        self.tool_sim = Gtk.RadioButton.new_with_label_from_widget(self.tool_obj, _("Similar (exemplar box)"))
        tool_box.pack_start(self.tool_obj, False, False, 0)
        tool_box.pack_start(self.tool_sim, False, False, 0)
        side.pack_start(self._section(_("Tool"), tool_box), False, False, 0)

        # text prompt
        tb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.text_entry = Gtk.Entry()
        self.text_entry.set_placeholder_text(_("e.g. person, red car, sky"))
        self.text_entry.connect("activate", lambda *_: self._on_find())
        row.pack_start(self.text_entry, True, True, 0)
        find = Gtk.Button(label=_("Find"))
        find.connect("clicked", lambda *_: self._on_find())
        row.pack_start(find, False, False, 0)
        tb.pack_start(row, False, False, 0)
        self.text_op = self._combo(OP_LABELS, "add")
        tb.pack_start(self.text_op, False, False, 0)
        side.pack_start(self._section(_("Select all"), tb), False, False, 0)

        # objects list
        ob = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_min_content_height(120)
        self.obj_list = Gtk.ListBox()
        self.obj_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.obj_list.connect("row-selected", self._on_row_selected)
        sw.add(self.obj_list)
        ob.pack_start(sw, True, True, 0)
        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        for label, cb in (
            (_("New object"), self._on_new_object),
            (_("Delete"), self._on_delete_object),
            ("↶", self._on_undo),
            ("↷", self._on_redo),
            (_("Clear"), self._on_clear),
        ):
            b = Gtk.Button(label=label)
            b.connect("clicked", lambda _b, f=cb: f())
            btns.pack_start(b, True, True, 0)
        ob.pack_start(btns, False, False, 0)

        # active object properties
        grid = Gtk.Grid(column_spacing=6, row_spacing=4)
        grid.attach(Gtk.Label(label=_("Operation"), xalign=0), 0, 0, 1, 1)
        self.obj_op = self._combo(OP_LABELS, "add")
        self.obj_op.connect("changed", self._on_obj_op)
        grid.attach(self.obj_op, 1, 0, 1, 1)
        self.sens_lbl = Gtk.Label(label=_("Sensitivity"), xalign=0)
        grid.attach(self.sens_lbl, 0, 1, 1, 1)
        self.sens = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -1.0, 1.0, 0.05)
        self.sens.set_hexpand(True)
        self.sens.set_digits(2)
        self.sens.add_mark(0.0, Gtk.PositionType.BOTTOM, None)
        self.sens.connect("value-changed", self._on_sens)
        grid.attach(self.sens, 1, 1, 1, 1)
        self.score_lbl = Gtk.Label(label=_("Min. score"), xalign=0)
        grid.attach(self.score_lbl, 0, 2, 1, 1)
        self.score = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.0, 0.01)
        self.score.set_digits(2)
        self.score.connect("value-changed", self._on_score)
        grid.attach(self.score, 1, 2, 1, 1)
        self.inst_lbl = Gtk.Label(label="", xalign=0)
        self.inst_lbl.set_line_wrap(True)
        grid.attach(self.inst_lbl, 0, 3, 2, 1)
        ob.pack_start(grid, False, False, 0)
        side.pack_start(self._section(_("Objects"), ob), True, True, 0)

        # refinement
        st = self.ui_state.get("post", {})
        rg = Gtk.Grid(column_spacing=6, row_spacing=4)
        self.fill_chk = Gtk.CheckButton(label=_("Fill holes"))
        self.fill_chk.set_active(st.get("fill_on", False))
        self.fill_spin = self._spin(0, 1e7, 50, st.get("fill_area", 0))
        self.fill_spin.set_tooltip_text("max. hole area in px² (0 = all)")
        self.isl_chk = Gtk.CheckButton(label=_("Remove islands"))
        self.isl_chk.set_active(st.get("isl_on", False))
        self.isl_spin = self._spin(0, 1e7, 50, st.get("isl_area", 200))
        self.isl_spin.set_tooltip_text("min. area in px²")
        self.grow_spin = self._spin(-500, 500, 1, st.get("grow", 0))
        self.smooth_spin = self._spin(0, 100, 1, st.get("smooth", 0))
        self.edge_spin = self._spin(0, 64, 1, st.get("edge_refine", 0))
        self.feather_spin = self._spin(0, 500, 1, st.get("feather", 0))
        self.aa_chk = Gtk.CheckButton(label=_("Antialiasing"))
        self.aa_chk.set_active(st.get("antialias", True))
        rows = [
            (self.fill_chk, self.fill_spin),
            (self.isl_chk, self.isl_spin),
            (Gtk.Label(label=_("Grow / shrink"), xalign=0), self.grow_spin),
            (Gtk.Label(label=_("Smooth"), xalign=0), self.smooth_spin),
            (Gtk.Label(label=_("Edge refine"), xalign=0), self.edge_spin),
            (Gtk.Label(label=_("Feather"), xalign=0), self.feather_spin),
            (self.aa_chk, None),
        ]
        for i, (a, b) in enumerate(rows):
            rg.attach(a, 0, i, 1 if b else 2, 1)
            if b:
                b.set_hexpand(True)
                rg.attach(b, 1, i, 1, 1)
        for w in (self.fill_chk, self.isl_chk, self.aa_chk):
            w.connect("toggled", lambda *_: self.request_preview())
        for w in (self.fill_spin, self.isl_spin, self.grow_spin, self.smooth_spin, self.edge_spin, self.feather_spin):
            w.connect("value-changed", lambda *_: self.request_preview())
        exp = Gtk.Expander(label=_("Refinement"))
        exp.set_expanded(self.ui_state.get("refine_expanded", False))
        exp.add(rg)
        self.refine_exp = exp
        side.pack_start(exp, False, False, 0)

        # apply settings
        ab = Gtk.Grid(column_spacing=6, row_spacing=4)
        ab.attach(Gtk.Label(label=_("Operation"), xalign=0), 0, 0, 1, 1)
        self.apply_op = self._combo(APPLY_LABELS, self.ui_state.get("apply_op", "replace"))
        self.apply_op.set_hexpand(True)
        ab.attach(self.apply_op, 1, 0, 1, 1)
        self.chan_chk = Gtk.CheckButton(label=_("Also save as channel"))
        self.chan_chk.set_active(self.ui_state.get("save_channel", False))
        ab.attach(self.chan_chk, 0, 1, 2, 1)
        self.merged_chk = Gtk.CheckButton(label=_("Sample merged"))
        self.merged_chk.set_tooltip_text(_("Use all visible layers instead of the active layer"))
        self.merged_chk.set_active(self.ui_state.get("sample_merged", True))
        self.merged_chk.connect("toggled", lambda *_: self._load_image())
        ab.attach(self.merged_chk, 0, 2, 2, 1)
        side.pack_start(self._section(_("Apply to GIMP selection"), ab), False, False, 0)

        hint = Gtk.Label(
            label=_("Click: add point · Right/Alt-click: exclude · Shift: new (add) · Ctrl: new (subtract) · Drag: box")
            + "\nN / Esc: " + _("New object") + " · Ctrl+Z / Ctrl+Y · Del · Backspace · Space+drag / wheel",
            xalign=0,
        )
        hint.set_line_wrap(True)
        hint.get_style_context().add_class("dim-label")
        side.pack_start(hint, False, False, 0)
        self._refresh_object_panel()

    def _section(self, title: str, child) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        lbl = Gtk.Label(xalign=0)
        lbl.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>")
        box.pack_start(lbl, False, False, 0)
        box.pack_start(child, True, True, 0)
        return box

    def _combo(self, items, active) -> Gtk.ComboBoxText:
        c = Gtk.ComboBoxText()
        for key, label in items:
            c.append(key, _(label))
        c.set_active_id(active)
        return c

    def _spin(self, lo, hi, step, value) -> Gtk.SpinButton:
        s = Gtk.SpinButton.new_with_range(lo, hi, step)
        s.set_value(value)
        return s

    # -- lifecycle -------------------------------------------------------------------------

    def run(self) -> bool:
        self.dialog.show_all()
        self._load_image()
        Gtk.main()
        if self._drop_thread is not None:  # let the clean-up request finish
            self._drop_thread.join(timeout=2.0)
        self.dialog.destroy()
        return self.result_ok

    def _set_interactive(self, on: bool) -> None:
        self.ready = on
        self.ok_btn.set_sensitive(on)
        self.apply_btn.set_sensitive(on)
        self._side.set_sensitive(on)

    def _busy(self, on: bool, text: str | None = None) -> None:
        (self.spinner.start if on else self.spinner.stop)()
        if text is not None:
            self.status_lbl.set_text(text)

    def _load_image(self) -> None:
        self._set_interactive(False)
        self._busy(True, _("Connecting to SAM3 server…"))
        try:
            rgba, w, h = self.host.load_pixels(self.merged_chk.get_active())
        except Exception as exc:
            self._error(str(exc))
            return
        self.canvas.set_image(rgba, w, h)
        self._img = (rgba, w, h)

        def work():
            try:
                self.client.ensure_server(
                    self.cfg,
                    progress=lambda m: GLib.idle_add(self.status_lbl.set_text, translate_progress(m)),
                    cancelled=lambda: self._closing,
                )
                GLib.idle_add(self.status_lbl.set_text, _("Uploading image…"))
                iid = self.client.ensure_image(w, h, 4, rgba)
                GLib.idle_add(self._on_image_ready, iid)
            except Exception as exc:
                GLib.idle_add(self._error, str(exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_image_ready(self, iid: str) -> bool:
        if self._closing:
            return False
        if self.image_id and self.image_id != iid:
            self.doc.clear()
        self.image_id = iid
        self._set_interactive(True)
        self._busy(False, _("Ready") + " — " + _("Click: add point · Right/Alt-click: exclude · Shift: new (add) · Ctrl: new (subtract) · Drag: box"))
        self._refresh_object_panel()
        self.request_preview()
        return False

    def _error(self, msg: str) -> bool:
        self._busy(False, "⚠ " + msg)
        self.status_lbl.set_tooltip_text(msg)
        return False

    def _save_state(self) -> None:
        w, h = self.dialog.get_size()
        self.ui_state.update(
            window_size=[w, h],
            post=self._post_state(),
            apply_op=self.apply_op.get_active_id(),
            save_channel=self.chan_chk.get_active(),
            sample_merged=self.merged_chk.get_active(),
            refine_expanded=self.refine_exp.get_expanded(),
        )
        save_ui_state(self.ui_state)

    def _finish(self, ok: bool) -> None:
        if self._closing:
            return
        self._closing = True
        self.result_ok = ok
        self._save_state()
        if self.image_id:
            iid, doc_id = self.image_id, self.doc_id

            def drop():  # free the per-dialog objects on the server
                try:
                    self.client.compose(
                        {"image_id": iid, "doc": doc_id, "objects": [], "ephemeral": True, "output": {"mode": "preview", "max_side": 8}}
                    )
                except Exception:
                    pass

            self._drop_thread = threading.Thread(target=drop, daemon=True)
            self._drop_thread.start()
        self.dialog.hide()
        Gtk.main_quit()

    def _on_delete(self, *_):
        self._finish(False)
        return True

    def _on_response(self, _d, response) -> None:
        if response in (Gtk.ResponseType.OK, Gtk.ResponseType.APPLY):
            self._apply(close=response == Gtk.ResponseType.OK)
        elif response in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.DELETE_EVENT, Gtk.ResponseType.CLOSE):
            self._finish(False)

    # -- server round trips ------------------------------------------------------------------

    def _post_state(self) -> dict:
        return {
            "fill_on": self.fill_chk.get_active(),
            "fill_area": self.fill_spin.get_value(),
            "isl_on": self.isl_chk.get_active(),
            "isl_area": self.isl_spin.get_value(),
            "grow": self.grow_spin.get_value(),
            "smooth": self.smooth_spin.get_value(),
            "edge_refine": self.edge_spin.get_value(),
            "feather": self.feather_spin.get_value(),
            "antialias": self.aa_chk.get_active(),
        }

    def post_params(self) -> dict:
        s = self._post_state()
        return {
            "fill_holes": (s["fill_area"] or -1) if s["fill_on"] else 0,
            "min_island": s["isl_area"] if s["isl_on"] else 0,
            "grow": s["grow"],
            "smooth": s["smooth"],
            "edge_refine": s["edge_refine"],
            "feather": s["feather"],
            "antialias": s["antialias"],
        }

    def build_request(self, mode: str = "preview") -> dict:
        req = {
            "image_id": self.image_id,
            "doc": self.doc_id,
            "objects": self.doc.to_objects(),
            "post": self.post_params(),
            "output": {"mode": mode},
        }
        if mode == "preview":
            req["output"]["max_side"] = int(self.cfg.get("preview_max_side") or 1280)
            req["active_id"] = self.doc.active_id
        return req

    def request_preview(self) -> None:
        if not self.ready or self._updating_ui:
            return
        self._busy(True, _("Segmenting…"))
        self._worker.submit(self.build_request("preview"))

    def _on_compose_done(self, req, res, err, stale) -> None:
        if self._closing:
            return
        if err is not None:
            self._busy(stale, "⚠ " + _("Server error") + ": " + str(err))
            return
        if stale:
            return
        self._last_result = res
        active = self.doc.active
        self.canvas.set_overlays(res, active["op"] if active else "add")
        self._refresh_object_panel(update_list=False)
        self._busy(False, self._summary(res))

    def _summary(self, res: dict) -> str:
        n = len(self.doc.objects)
        if res.get("empty", True):
            txt = _("Nothing selected")
        else:
            bb = res.get("bbox") or [0, 0, 0, 0]
            txt = f"{_('selected')}: {bb[2] - bb[0]}×{bb[3] - bb[1]} px"
        return f"{txt} · {_('Objects')}: {n} · {res.get('timing_ms', 0):.0f} ms"

    def instances_of(self, oid: int) -> list:
        if not self._last_result:
            return []
        for info in self._last_result.get("objects", []):
            if info["id"] == oid:
                return info.get("instances", [])
        return []

    # -- canvas interaction ---------------------------------------------------------------------

    def set_coords(self, xy) -> None:
        self.coord_lbl.set_text("" if xy is None else f"{int(xy[0])}, {int(xy[1])}")

    @staticmethod
    def _mod_op(state) -> str | None:
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if shift and ctrl:
            return "intersect"
        if shift:
            return "add"
        if ctrl:
            return "subtract"
        return None

    def on_canvas_click(self, x: float, y: float, button: int, state) -> None:
        if not self.ready:
            return
        new_op = self._mod_op(state)
        negative = button == 3 or bool(state & Gdk.ModifierType.MOD1_MASK)
        active = self.doc.active
        if self.tool_sim.get_active() and new_op is None and active is not None and active["type"] == "concept":
            self._toggle_instance_at(active, x, y)
            return
        if new_op is not None:
            self.doc.new_points_object(new_op, (x, y), 0 if negative else 1)
        else:
            if negative and (active is None or active["type"] != "points"):
                return  # an exclusion click needs an object to exclude from
            self.doc.add_point(x, y, 0 if negative else 1)
        self._changed()

    def on_canvas_box(self, box, button: int, state) -> None:
        if not self.ready:
            return
        new_op = self._mod_op(state)
        negative = button == 3 or bool(state & Gdk.ModifierType.MOD1_MASK)
        if self.tool_sim.get_active():
            if new_op is not None:
                self.doc.new_concept_object(new_op, box=box, box_label=0 if negative else 1)
            else:
                self.doc.add_exemplar(box, 0 if negative else 1)
        else:
            if new_op is not None:
                self.doc.new_points_object(new_op, box=box)
            else:
                self.doc.set_box(box)
        self._changed()

    def _toggle_instance_at(self, obj: dict, x: float, y: float) -> None:
        req = {
            "image_id": self.image_id,
            "x": x,
            "y": y,
            "concept": {"text": obj.get("text"), "boxes": obj["boxes"]},
        }
        oid = obj["id"]

        def work():
            try:
                hits = self.client.hittest(req).get("hits", [])
            except Exception as exc:
                GLib.idle_add(self._error, str(exc))
                return
            GLib.idle_add(self._apply_toggle, oid, hits)

        threading.Thread(target=work, daemon=True).start()

    def _apply_toggle(self, oid: int, hits: list) -> bool:
        if not hits:
            return False
        idx = hits[0]["index"]
        selected = any(i["index"] == idx and i["selected"] for i in self.instances_of(oid))
        self.doc.toggle_instance(oid, idx, selected)
        self._changed()
        return False

    def _changed(self) -> None:
        self._refresh_object_panel()
        self.canvas.queue_draw()
        self.request_preview()

    # -- side panel callbacks ---------------------------------------------------------------------

    def _on_find(self) -> None:
        text = self.text_entry.get_text().strip()
        if not text or not self.ready:
            return
        self.doc.new_concept_object(self.text_op.get_active_id() or "add", text=text)
        self._changed()

    def _on_new_object(self) -> None:
        self.doc.deactivate()
        self._changed()

    def _on_delete_object(self) -> None:
        if self.doc.active_id is not None:
            self.doc.delete(self.doc.active_id)
            self._changed()

    def _on_undo(self) -> None:
        if self.doc.undo():
            self._changed()

    def _on_redo(self) -> None:
        if self.doc.redo():
            self._changed()

    def _on_clear(self) -> None:
        self.doc.clear()
        self._changed()

    def _on_row_selected(self, _lb, row) -> None:
        if self._updating_ui:
            return
        if row is None:
            self.doc.set_active(None)
        else:
            idx = row.get_index()
            if 0 <= idx < len(self.doc.objects):
                self.doc.set_active(self.doc.objects[idx]["id"])
        self._refresh_object_panel(update_list=False)
        self.canvas.queue_draw()
        self.request_preview()

    def _on_obj_op(self, combo) -> None:
        if self._updating_ui or self.doc.active is None:
            return
        self.doc.set_op(self.doc.active_id, combo.get_active_id())
        self._changed()

    def _on_sens(self, scale) -> None:
        if self._updating_ui or self.doc.active is None:
            return
        self.doc.set_field(self.doc.active_id, "sensitivity", round(scale.get_value(), 3), record=False)
        self.request_preview()

    def _on_score(self, scale) -> None:
        if self._updating_ui or self.doc.active is None:
            return
        self.doc.set_field(self.doc.active_id, "min_score", round(scale.get_value(), 3), record=False)
        self.request_preview()

    def _refresh_object_panel(self, update_list: bool = True) -> None:
        self._updating_ui = True
        try:
            if update_list:
                for child in self.obj_list.get_children():
                    self.obj_list.remove(child)
                for o in self.doc.objects:
                    lbl = Gtk.Label(label=self.doc.describe(o), xalign=0)
                    lbl.set_margin_start(4)
                    self.obj_list.add(lbl)
                self.obj_list.show_all()
            active = self.doc.active
            if active is None:
                self.obj_list.unselect_all()
            else:
                idx = next(i for i, o in enumerate(self.doc.objects) if o["id"] == active["id"])
                row = self.obj_list.get_row_at_index(idx)
                if row is not None:
                    self.obj_list.select_row(row)
            is_pts = active is not None and active["type"] == "points"
            is_con = active is not None and active["type"] == "concept"
            self.obj_op.set_sensitive(active is not None)
            if active is not None:
                self.obj_op.set_active_id(active["op"])
            for w in (self.sens, self.sens_lbl):
                w.set_visible(is_pts)
            for w in (self.score, self.score_lbl, self.inst_lbl):
                w.set_visible(is_con)
            if is_pts:
                self.sens.set_value(active.get("sensitivity", 0.0))
            if is_con:
                self.score.set_value(active.get("min_score", 0.5))
                insts = self.instances_of(active["id"])
                n_sel = sum(1 for i in insts if i["selected"])
                self.inst_lbl.set_text(f"{n_sel} / {len(insts)} {_('instances')} — {_('Click an instance to toggle it')}")
        finally:
            self._updating_ui = False

    # -- keyboard ---------------------------------------------------------------------------------------

    def _on_key(self, _w, ev) -> bool:
        focus = self.dialog.get_focus()
        editing = isinstance(focus, (Gtk.Entry, Gtk.SpinButton))
        key = Gdk.keyval_name(ev.keyval) or ""
        ctrl = bool(ev.state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(ev.state & Gdk.ModifierType.SHIFT_MASK)
        if key == "Escape":
            self._on_new_object()
            return True  # never cancel the whole dialog by accident
        if editing:
            return False
        if key == "space":
            self.space_down = True
            return True
        if ctrl and key.lower() == "z":
            (self._on_redo if shift else self._on_undo)()
            return True
        if ctrl and key.lower() == "y":
            self._on_redo()
            return True
        if key in ("Delete", "KP_Delete"):
            self._on_delete_object()
            return True
        if key == "BackSpace":
            if self.doc.remove_last_prompt():
                self._changed()
            return True
        if key.lower() == "n" and not ctrl:
            self._on_new_object()
            return True
        if key in ("plus", "KP_Add", "equal"):
            a = self.canvas.get_allocation()
            self.canvas.zoom_at(1.25, a.width / 2, a.height / 2)
            return True
        if key in ("minus", "KP_Subtract"):
            a = self.canvas.get_allocation()
            self.canvas.zoom_at(0.8, a.width / 2, a.height / 2)
            return True
        if key in ("0", "KP_0"):
            self.canvas.fit()
            return True
        return False

    def _on_key_release(self, _w, ev) -> bool:
        if Gdk.keyval_name(ev.keyval) == "space":
            self.space_down = False
        return False

    # -- apply ---------------------------------------------------------------------------------------------

    def _apply(self, close: bool) -> None:
        if not self.ready or self._applying:
            return
        self._applying = True
        self._set_interactive(False)
        self._busy(True, _("Applying…"))
        req = self.build_request("full")

        def work():
            try:
                res = self.client.compose(req)
                GLib.idle_add(self._apply_done, res, None, close)
            except Exception as exc:
                GLib.idle_add(self._apply_done, None, exc, close)

        threading.Thread(target=work, daemon=True).start()

    def _apply_done(self, res, err, close: bool) -> bool:
        self._applying = False
        if err is not None:
            self._set_interactive(True)
            self._error(_("Server error") + ": " + str(err))
            return False
        try:
            mask = unpad_plane(res["selection"])
            self.host.apply_mask(
                mask,
                res["width"],
                res["height"],
                self.apply_op.get_active_id() or "replace",
                self.chan_chk.get_active(),
            )
        except Exception as exc:
            traceback.print_exc()
            self._set_interactive(True)
            self._error(str(exc))
            return False
        if close:
            self._finish(True)
        else:
            self.result_ok = True
            self._set_interactive(True)
            self._busy(False, _("Ready"))
        return False
