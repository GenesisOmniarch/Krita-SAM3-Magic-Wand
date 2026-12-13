"""GIMP 3 specific I/O: read pixels, write the result as a selection."""

from __future__ import annotations

import gi

gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
from gi.repository import Gegl, Gimp  # noqa: E402

PIXEL_FORMAT = "R'G'B'A u8"
MASK_FORMAT = "Y u8"


def channel_op(op: str):
    return {
        "replace": Gimp.ChannelOps.REPLACE,
        "add": Gimp.ChannelOps.ADD,
        "subtract": Gimp.ChannelOps.SUBTRACT,
        "intersect": Gimp.ChannelOps.INTERSECT,
    }[op]


def _ints(result) -> list[int]:
    """Numbers of a PyGObject multi-value return, dropping the leading status."""
    if not isinstance(result, tuple):
        return [result]
    vals = list(result)
    if vals and isinstance(vals[0], bool) and len(vals) > 2:
        vals = vals[1:]
    return vals


def drawable_offsets(drawable) -> tuple[int, int]:
    v = _ints(drawable.get_offsets())
    return int(v[-2]), int(v[-1])


def selection_bounds(image):
    """(non_empty, x0, y0, x1, y1) of the current selection."""
    v = list(Gimp.Selection.bounds(image))
    x0, y0, x1, y1 = [int(a) for a in v[-4:]]
    non_empty = bool(v[-5])
    return non_empty, x0, y0, x1, y1


def read_drawable(drawable) -> tuple[bytes, int, int]:
    w, h = drawable.get_width(), drawable.get_height()
    buf = drawable.get_buffer()
    data = buf.get(Gegl.Rectangle.new(0, 0, w, h), 1.0, PIXEL_FORMAT, Gegl.AbyssPolicy.CLAMP)
    return bytes(data), w, h


def read_pixels(image, drawable, sample_merged: bool):
    """Returns (rgba bytes, width, height, offset_x, offset_y)."""
    if sample_merged or drawable is None:
        layer = Gimp.Layer.new_from_visible(image, image, "sam3-wand-sample")
        try:
            data, w, h = read_drawable(layer)
        finally:
            layer.delete()
        return data, w, h, 0, 0
    data, w, h = read_drawable(drawable)
    ox, oy = drawable_offsets(drawable)
    return data, w, h, ox, oy


def apply_mask(image, mask: bytes, w: int, h: int, ox: int, oy: int, op: str, save_channel: bool, name: str = "SAM3 selection"):
    """Combine a uint8 mask (w x h, placed at ox, oy) with the image selection."""
    iw, ih = image.get_width(), image.get_height()
    if len(mask) != w * h:
        raise ValueError(f"mask has {len(mask)} bytes, expected {w * h}")
    x0, y0 = max(0, ox), max(0, oy)
    x1, y1 = min(iw, ox + w), min(ih, oy + h)

    image.undo_group_start()
    try:
        channel = Gimp.Channel.new(image, name, iw, ih, 50.0, Gegl.Color.new("red"))
        image.insert_channel(channel, None, 0)
        buf = channel.get_buffer()
        if (x0, y0, x1, y1) != (0, 0, iw, ih):
            buf.set(Gegl.Rectangle.new(0, 0, iw, ih), MASK_FORMAT, bytes(iw * ih))
        if x1 > x0 and y1 > y0:
            if (x0, y0, x1 - x0, y1 - y0) == (ox, oy, w, h):
                data = mask
            else:  # crop the part that lies inside the image
                mv = memoryview(mask)
                cx0, cx1 = x0 - ox, x1 - ox
                data = b"".join(mv[(y - oy) * w + cx0 : (y - oy) * w + cx1] for y in range(y0, y1))
            buf.set(Gegl.Rectangle.new(x0, y0, x1 - x0, y1 - y0), MASK_FORMAT, data)
        buf.flush()
        channel.update(0, 0, iw, ih)
        image.select_item(channel_op(op), channel)
        if save_channel:
            channel.set_visible(False)
        else:
            image.remove_channel(channel)
    finally:
        image.undo_group_end()
    Gimp.displays_flush()


class GimpHost:
    """Host adapter used by :class:`sam3wand.ui.WandDialog`."""

    def __init__(self, image, drawable):
        self.image = image
        self.drawable = drawable
        self._offset = (0, 0)
        name = image.get_name() if hasattr(image, "get_name") else "image"
        self.title = name or "image"

    def load_pixels(self, sample_merged: bool):
        data, w, h, ox, oy = read_pixels(self.image, self.drawable, sample_merged)
        self._offset = (ox, oy)
        return data, w, h

    def apply_mask(self, mask: bytes, w: int, h: int, op: str, save_channel: bool) -> None:
        ox, oy = self._offset
        apply_mask(self.image, mask, w, h, ox, oy, op, save_channel)


def path_points(image):
    """Anchors of the selected path: first stroke positive, others negative.

    Returns a list of [x, y, label] in image coordinates.
    """
    getter = getattr(image, "get_selected_paths", None) or getattr(image, "get_selected_vectors", None)
    paths = list(getter()) if getter else []
    if not paths:
        return None
    path = paths[0]
    pts = []
    for n, sid in enumerate(path.get_strokes()):
        res = path.stroke_get_points(sid)
        ctrl = next((r for r in res if isinstance(r, (list, tuple))), []) if isinstance(res, tuple) else res
        ctrl = list(ctrl)
        label = 1 if n == 0 else 0
        # bezier strokes are stored as (in-handle, anchor, out-handle) triplets
        for i in range(0, len(ctrl) - 5, 6):
            pts.append([float(ctrl[i + 2]), float(ctrl[i + 3]), label])
    return pts
