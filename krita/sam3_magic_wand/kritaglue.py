"""Thin helpers around Krita's Python API (libkis) and its widgets.

Kept separate from the tool logic so the tests can drive the tool with a
small fake ``krita`` module.
"""

from __future__ import annotations

import logging
import re
import zlib

from .qt_compat import QByteArray, QImage, QRectF, Qt, QtWidgets, QTransform, class_name, image_bytes

log = logging.getLogger(__name__)

# Krita's canvas widgets (OpenGL and software rendering)
CANVAS_CLASSES = ("KisOpenGLCanvas2", "KisQPainterCanvas")
# the contiguous selection tool = Krita's own magic wand
WAND_TOOL_ID = "KisToolSelectContiguous"
_TOOL_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9/]*$")


def krita_instance():
    from krita import Krita

    return Krita.instance()


def looks_like_tool_action(name: str) -> bool:
    """Tool activation actions are named after the tool id (CamelCase, e.g.
    ``KritaShape/KisToolBrush``, ``KisToolSelectRectangular``, ``PanTool``);
    ordinary actions are lower_case_with_underscores."""
    return bool(name) and "Tool" in name and bool(_TOOL_ID_RE.match(name))


def is_canvas_widget(w) -> bool:
    return class_name(w) in CANVAS_CLASSES


def find_canvas_widget(window):
    """The canvas widget of the window's active view."""
    try:
        qwin = window.qwindow()
    except Exception:
        return None
    if qwin is None:
        return None
    root = qwin
    mdi = qwin.findChild(QtWidgets.QMdiArea)
    if mdi is not None and mdi.activeSubWindow() is not None:
        root = mdi.activeSubWindow()
    fallback = None
    for w in root.findChildren(QtWidgets.QWidget):
        cn = class_name(w)
        if cn in CANVAS_CLASSES and w.isVisible():
            return w
        if fallback is None and cn.startswith("Kis") and "Canvas" in cn and w.isVisible() and isinstance(
            w, getattr(QtWidgets, "QOpenGLWidget", ())
        ):
            fallback = w
    return fallback


def image_to_widget_transform(view):
    """QTransform from image pixels to canvas widget coordinates.

    Includes zoom, pan, rotation and mirroring (needs Krita 5.2+)."""
    f2c = view.flakeToCanvasTransform()
    f2i = view.flakeToImageTransform()
    inv = f2i.inverted()
    i2f = inv[0] if isinstance(inv, tuple) else inv
    return i2f * f2c


def transform_key(t: QTransform) -> tuple:
    return (round(t.m11(), 6), round(t.m12(), 6), round(t.m21(), 6), round(t.m22(), 6), round(t.dx(), 3), round(t.dy(), 3))


def doc_key(doc) -> str:
    try:
        return doc.rootNode().uniqueId().toString()
    except Exception:
        return str(getattr(doc, "fileName", lambda: id(doc))())


def selection_bounds(sel):
    if sel is None:
        return None
    try:
        return (sel.x(), sel.y(), sel.width(), sel.height())
    except Exception:
        return None


def make_selection(payload: bytes, x: int, y: int, w: int, h: int):
    from krita import Selection

    s = Selection()
    s.setPixelData(QByteArray(bytes(payload)), int(x), int(y), int(w), int(h))
    return s


def empty_selection():
    from krita import Selection

    return Selection()


def is_empty_selection(sel) -> bool:
    if sel is None:
        return True
    try:
        return sel.width() <= 0 or sel.height() <= 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# image capture
# ---------------------------------------------------------------------------


def _layer_mode_ok(node) -> bool:
    try:
        return node is not None and node.colorDepth() == "U8" and node.colorModel() in ("RGBA", "GRAYA")
    except Exception:
        return False


def image_signature(doc, merged: bool) -> str:
    """Cheap fingerprint of what the model would see (a small thumbnail):
    when it changes, the image is captured and sent again."""
    try:
        if not merged:
            node = doc.activeNode()
            img = node.thumbnail(96, 96) if node is not None else doc.thumbnail(96, 96)
            src = doc_key(doc) + ":" + (node.uniqueId().toString() if node is not None else "")
        else:
            img = doc.thumbnail(96, 96)
            src = doc_key(doc) + ":merged"
        img = img.convertToFormat(QImage.Format.Format_RGBA8888)
        crc = zlib.crc32(image_bytes(img))
    except Exception as exc:
        log.debug("thumbnail failed: %s", exc)
        crc = 0
        src = doc_key(doc)
    return f"{src}:{doc.width()}x{doc.height()}:{crc:08x}"


def capture_image(doc, merged: bool, max_side: int):
    """Pixels for the model -> ``(params, payload)`` for the ``add_image`` call.

    ``merged``: what is visible (all layers); otherwise the active layer.
    Images larger than ``max_side`` are down-scaled (SAM works at ~1k px
    internally; results are still produced at full resolution)."""
    W, H = int(doc.width()), int(doc.height())
    if W <= 0 or H <= 0:
        raise ValueError("empty document")
    img = None
    if not merged:
        node = doc.activeNode()
        if _layer_mode_ok(node):
            data = bytes(node.projectionPixelData(0, 0, W, H))
            if node.colorModel() == "GRAYA":
                if not max_side or max(W, H) <= max_side:
                    return {"width": W, "height": H, "channels": 2}, data
                # too large: fall through to the (down-scaled) projection
            else:
                # Krita keeps 8-bit RGBA as BGRA in memory = QImage ARGB32 (little endian)
                if not max_side or max(W, H) <= max_side:
                    return {"width": W, "height": H, "channels": 4, "order": "bgra"}, data
                img = QImage(data, W, H, W * 4, QImage.Format.Format_ARGB32).copy()
    if img is None:
        img = doc.projection(0, 0, W, H)
    if img is None or img.isNull():
        raise ValueError("could not read the image")
    params = {"full_width": W, "full_height": H}
    if max_side and max(W, H) > max_side:
        s = max_side / float(max(W, H))
        img = img.scaled(
            max(1, round(W * s)),
            max(1, round(H * s)),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = img.width(), img.height()
    data = image_bytes(img)
    if img.bytesPerLine() != w * 4:  # never for RGBA8888, but be safe
        bpl = img.bytesPerLine()
        data = b"".join(data[y * bpl : y * bpl + w * 4] for y in range(h))
    params.update({"width": w, "height": h, "channels": 4})
    return params, data


def alpha_qimage(data: bytes, w: int, h: int, offset: int = 0) -> QImage:
    """uint8 plane -> QImage (Format_Alpha8, detached copy)."""
    stride = (w + 3) & ~3
    plane = memoryview(data)[offset : offset + w * h]
    if stride != w:
        pad = b"\x00" * (stride - w)
        buf = b"".join(bytes(plane[y * w : (y + 1) * w]) + pad for y in range(h))
    else:
        buf = bytes(plane)
    img = QImage(buf, w, h, stride, QImage.Format.Format_Alpha8)
    return img.copy()


def rect_f(x, y, w, h) -> QRectF:
    return QRectF(float(x), float(y), float(w), float(h))
