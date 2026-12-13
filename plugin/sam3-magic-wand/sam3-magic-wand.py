#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GIMP SAM3 Magic Wand - object-aware selections with SAM 3.1 (sam3.1_multiplex.pt).

GIMP 3.x plug-in.  The heavy lifting is done by a local inference server
(``python -m sam3_wand_server``) running in its own Python environment with
PyTorch + CUDA; this plug-in only talks HTTP, so GIMP's bundled Python needs
nothing beyond the standard library.

Procedures (menu Select ▸ SAM3):
  * SAM3 Magic Wand…           interactive click / box / text selection
  * Select by Description…    every instance of a text concept
  * Refine Selection to Object rough selection -> exact object
  * Select from Path Points   path anchors as positive / negative clicks
"""

import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gi  # noqa: E402

gi.require_version("Gimp", "3.0")
gi.require_version("GimpUi", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, GObject, Gimp, GimpUi, Gtk  # noqa: E402

from sam3wand.client import Sam3Client, ServerError, load_config, unpad_plane  # noqa: E402
from sam3wand.i18n import _, translate_progress  # noqa: E402

PROC_WAND = "plug-in-sam3-magic-wand"
PROC_TEXT = "plug-in-sam3-select-by-description"
PROC_REFINE = "plug-in-sam3-refine-selection"
PROC_PATH = "plug-in-sam3-select-from-path"

MENU = "<Image>/Select/SAM3"
AUTHOR = "GIMP SAM3 Magic Wand contributors"
YEAR = "2026"

ALL_DRAWABLE_MODES = (
    Gimp.ProcedureSensitivityMask.DRAWABLE
    | Gimp.ProcedureSensitivityMask.DRAWABLES
    | Gimp.ProcedureSensitivityMask.NO_DRAWABLES
)


def _ok(procedure):
    return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())


def _cancel(procedure):
    return procedure.new_return_values(Gimp.PDBStatusType.CANCEL, GLib.Error())


def _fail(procedure, msg):
    return procedure.new_return_values(Gimp.PDBStatusType.EXECUTION_ERROR, GLib.Error.new_literal(GLib.quark_from_string("sam3"), msg, 0))


def _op_choice():
    choice = Gimp.Choice.new()
    for i, (nick, label) in enumerate(
        (("replace", "Replace"), ("add", "Add"), ("subtract", "Subtract"), ("intersect", "Intersect"))
    ):
        choice.add(nick, i, _(label), "")
    return choice


def _add_common_args(procedure):
    procedure.add_choice_argument(
        "operation",
        _("Operation"),
        _("How to combine with the current selection"),
        _op_choice(),
        "replace",
        GObject.ParamFlags.READWRITE,
    )
    procedure.add_boolean_argument(
        "sample-merged",
        _("Sample merged"),
        _("Use all visible layers instead of the active layer"),
        True,
        GObject.ParamFlags.READWRITE,
    )


def _first_drawable(image, drawables):
    if drawables:
        return drawables[0]
    sel = image.get_selected_drawables()
    return sel[0] if sel else None


def _connect(cfg):
    """Client ready for use, with GIMP progress feedback while the server starts."""
    client = Sam3Client.from_config(cfg)
    Gimp.progress_init(_("Connecting to SAM3 server…"))

    def progress(msg):
        Gimp.progress_set_text(translate_progress(msg))
        Gimp.progress_pulse()

    client.ensure_server(cfg, progress=progress)
    return client


def _run_oneshot(image, drawable, objects, op, sample_merged, cfg):
    """Upload, compose one document at full resolution and apply it."""
    from sam3wand import gimp_host

    client = _connect(cfg)
    Gimp.progress_set_text(_("Uploading image…"))
    data, w, h, ox, oy = gimp_host.read_pixels(image, drawable, sample_merged)
    iid = client.ensure_image(w, h, 4, data)
    # prompts are given in image coordinates: move them into drawable space
    for o in objects:
        if o.get("points"):
            o["points"] = [[p[0] - ox, p[1] - oy, p[2]] for p in o["points"]]
        if o.get("box"):
            b = o["box"]
            o["box"] = [b[0] - ox, b[1] - oy, b[2] - ox, b[3] - oy]
        if o.get("boxes"):
            o["boxes"] = [[b[0] - ox, b[1] - oy, b[2] - ox, b[3] - oy] + list(b[4:]) for b in o["boxes"]]
    Gimp.progress_set_text(_("Segmenting…"))
    res = client.compose(
        {
            "image_id": iid,
            "doc": "oneshot",
            "objects": objects,
            "post": {"antialias": True},
            "output": {"mode": "full"},
            "ephemeral": True,
        }
    )
    Gimp.progress_update(1.0)
    gimp_host.apply_mask(image, unpad_plane(res["selection"]), res["width"], res["height"], ox, oy, op, False)
    return res


class Sam3MagicWand(Gimp.PlugIn):
    # -- registration ----------------------------------------------------------

    def do_query_procedures(self):
        return [PROC_WAND, PROC_TEXT, PROC_REFINE, PROC_PATH]

    def do_set_i18n(self, name):
        return False

    def do_create_procedure(self, name):
        if name == PROC_WAND:
            p = Gimp.ImageProcedure.new(self, name, Gimp.PDBProcType.PLUGIN, self.run_wand, None)
            p.set_menu_label(_("SAM3 Magic Wand…"))
            p.set_documentation(
                _("Object-aware magic wand powered by SAM 3.1"),
                "Click on an object to select it. Add clicks to include (left) or exclude "
                "(right / Alt) parts, drag a box, or type a description to select every "
                "matching object. Uses the sam3.1_multiplex.pt checkpoint through a local server.",
                name,
            )
        elif name == PROC_TEXT:
            p = Gimp.ImageProcedure.new(self, name, Gimp.PDBProcType.PLUGIN, self.run_text, None)
            p.set_menu_label(_("Select by Description…"))
            p.set_documentation(
                "Select every instance of a concept described by text (SAM 3.1)",
                "Open-vocabulary selection: e.g. 'person', 'red car', 'sky'.",
                name,
            )
            p.add_string_argument(
                "text",
                _("Description"),
                _("Objects to select, in English (e.g. 'cat', 'person in red')"),
                "",
                GObject.ParamFlags.READWRITE,
            )
            p.add_double_argument(
                "min-score",
                _("Min. score"),
                _("Minimum confidence of an instance"),
                0.0,
                1.0,
                0.5,
                GObject.ParamFlags.READWRITE,
            )
            _add_common_args(p)
        elif name == PROC_REFINE:
            p = Gimp.ImageProcedure.new(self, name, Gimp.PDBProcType.PLUGIN, self.run_refine, None)
            p.set_menu_label(_("Refine Selection to Object"))
            p.set_documentation(
                "Turn a rough selection (rectangle, ellipse, lasso) into an exact object selection",
                "The bounding box of the current selection is used as a SAM box prompt.",
                name,
            )
            _add_common_args(p)
        elif name == PROC_PATH:
            p = Gimp.ImageProcedure.new(self, name, Gimp.PDBProcType.PLUGIN, self.run_path, None)
            p.set_menu_label(_("Select from Path Points"))
            p.set_documentation(
                "Select an object using the anchors of the active path as clicks",
                "Anchors of the first stroke are positive clicks, anchors of further strokes "
                "are negative (exclude) clicks.",
                name,
            )
            _add_common_args(p)
        else:
            return None
        p.set_image_types("*")
        p.set_sensitivity_mask(ALL_DRAWABLE_MODES)
        p.add_menu_path(MENU)
        p.set_attribution(AUTHOR, AUTHOR, YEAR)
        return p

    # -- procedures -------------------------------------------------------------------

    def run_wand(self, procedure, run_mode, image, drawables, config, data):
        if run_mode != Gimp.RunMode.INTERACTIVE:
            return _fail(procedure, "SAM3 Magic Wand is interactive; use the other SAM3 procedures from scripts")
        GimpUi.init("sam3-magic-wand")
        from sam3wand.gimp_host import GimpHost
        from sam3wand.ui import WandDialog

        def make_dialog(title):
            d = GimpUi.Dialog(title=title, role="sam3-magic-wand")
            try:
                GimpUi.window_set_transient(d)
            except Exception:
                pass
            return d

        cfg = load_config()
        try:
            host = GimpHost(image, _first_drawable(image, drawables))
            dlg = WandDialog(host, Sam3Client.from_config(cfg), cfg, dialog_factory=make_dialog)
            applied = dlg.run()
        except Exception as exc:
            traceback.print_exc()
            return _fail(procedure, f"SAM3 Magic Wand: {exc}")
        return _ok(procedure) if applied else _cancel(procedure)

    def _interactive_args(self, procedure, config, run_mode, title):
        if run_mode != Gimp.RunMode.INTERACTIVE:
            return True
        GimpUi.init("sam3-magic-wand")
        dialog = GimpUi.ProcedureDialog.new(procedure, config, title)
        dialog.fill(None)
        ok = dialog.run()
        dialog.destroy()
        return ok

    def run_text(self, procedure, run_mode, image, drawables, config, data):
        if not self._interactive_args(procedure, config, run_mode, _("Select by Description…")):
            return _cancel(procedure)
        text = (config.get_property("text") or "").strip()
        if not text:
            return _fail(procedure, _("No text given"))
        objects = [
            {
                "id": 1,
                "type": "concept",
                "op": "add",
                "text": text,
                "boxes": [],
                "min_score": float(config.get_property("min-score")),
            }
        ]
        return self._oneshot(procedure, image, drawables, config, objects)

    def run_refine(self, procedure, run_mode, image, drawables, config, data):
        from sam3wand.gimp_host import selection_bounds

        non_empty, x0, y0, x1, y1 = selection_bounds(image)
        if not non_empty:
            return _fail(procedure, _("The selection is empty"))
        objects = [{"id": 1, "type": "points", "op": "add", "points": [], "box": [x0, y0, x1, y1]}]
        return self._oneshot(procedure, image, drawables, config, objects)

    def run_path(self, procedure, run_mode, image, drawables, config, data):
        from sam3wand.gimp_host import path_points

        pts = path_points(image)
        if pts is None:
            return _fail(procedure, _("No active path"))
        if not any(p[2] == 1 for p in pts):
            return _fail(procedure, _("The active path has no points"))
        objects = [{"id": 1, "type": "points", "op": "add", "points": pts, "box": None}]
        return self._oneshot(procedure, image, drawables, config, objects)

    def _oneshot(self, procedure, image, drawables, config, objects):
        op = config.get_property("operation") or "replace"
        merged = bool(config.get_property("sample-merged"))
        try:
            _run_oneshot(image, _first_drawable(image, drawables), objects, op, merged, load_config())
        except ServerError as exc:
            return _fail(procedure, f"SAM3: {exc}")
        except Exception as exc:
            traceback.print_exc()
            return _fail(procedure, f"SAM3: {exc}")
        finally:
            Gimp.progress_end()
        return _ok(procedure)


Gimp.main(Sam3MagicWand.__gtype__, sys.argv)
