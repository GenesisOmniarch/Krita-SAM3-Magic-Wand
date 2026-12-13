"""Thin helpers around Krita's Python API (libkis) and its widgets.

Kept separate from the tool logic so the tests can drive the tool with a
small fake ``krita`` module.
"""

from __future__ import annotations

import logging
import re
import time
import zlib

from .qt_compat import QByteArray, QImage, QPainter, QRectF, Qt, QtWidgets, QTransform, class_name, image_bytes

log = logging.getLogger(__name__)

# Krita's canvas widgets (OpenGL and software rendering)
CANVAS_CLASSES = ("KisOpenGLCanvas2", "KisQPainterCanvas")
SAM3_BUTTON_ID = "sam3_magic_wand_button"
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


def _invalidate_outline(sel) -> None:
    """Make Krita recompute the selection's marching ants.

    Selection.setPixelData writes pixels without touching the outline cache,
    which a new selection starts with as *valid and empty*, and the boolean
    ops keep it so: Krita then has the selection but draws no ants.  The
    invert filter is the one libkis call that invalidates the cache; run
    twice it leaves the pixels as they were.  It only takes that path for a
    selection bound to the image (one that came from the document)."""
    sel.invert()
    sel.invert()


def set_document_selection(doc, sel, krita=None) -> int:
    """Document.setSelection that keeps the marching ants right.
    Returns the number of undo steps it took (1, or 2 when the image had no
    selection yet)."""
    if is_empty_selection(sel):
        doc.setSelection(None)
        return 1
    steps = 0
    current = doc.selection()
    if is_empty_selection(current):
        # Nothing bound to the image yet, and a selection that is not bound
        # cannot be made to recompute its outline (Krita 6 also keeps a copy
        # of what is set, so fixing ``sel`` afterwards shows nothing).  Set it
        # once to get a selection bound to the image, then replace that below.
        doc.setSelection(sel)
        steps = 1
        current = doc.selection()
        if is_empty_selection(current):
            return steps
    # a copy of the image's selection is bound to the image: rebuild ours in
    # it so the invert filter invalidates its outline, then set it
    tmp = current.duplicate()
    tmp.clear()
    tmp.add(sel)
    _invalidate_outline(tmp)
    doc.setSelection(tmp)
    return steps + 1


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


SIGNATURE_BUDGET_S = 0.05  # a document whose full thumbnail is slower than this ...
_slow_signature_docs: set = set()  # ... is fingerprinted from Krita's cached layer thumbnails
STRIP_ROWS = 1024  # rows read at a time when a large image is down-scaled


def image_signature(doc, merged: bool, labels=None) -> str:
    """Cheap fingerprint of what the model would see (a small thumbnail):
    when it changes, the image is captured and sent again.

    ``Document.thumbnail`` renders a scaled copy of the whole image, which can
    take a while on very large documents; those fall back to the layer
    thumbnails Krita keeps cached (coarser, but practically free)."""
    key = doc_key(doc)
    try:
        node = doc.activeNode() if not merged else None
        src = key + ":" + (node.uniqueId().toString() if node is not None else "merged")
        if key in _slow_signature_docs:
            owner = node if node is not None else doc.rootNode()
            img = owner.thumbnail(256, 256)
        else:
            t0 = time.perf_counter()
            img = node.thumbnail(96, 96) if node is not None else doc.thumbnail(96, 96)
            if time.perf_counter() - t0 > SIGNATURE_BUDGET_S:
                _slow_signature_docs.add(key)
        img = img.convertToFormat(QImage.Format.Format_RGBA8888)
        crc = zlib.crc32(image_bytes(img))
    except Exception as exc:
        log.debug("thumbnail failed: %s", exc)
        crc = 0
        src = key
    if labels is not None:
        src += ":" + str(sorted(labels)) + ":" + str(_label_tree(doc.rootNode()))
    return f"{src}:{doc.width()}x{doc.height()}:{crc:08x}"


def _rgba_bytes(img: QImage) -> bytes:
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = img.width(), img.height()
    data = image_bytes(img)
    bpl = img.bytesPerLine()
    if bpl != w * 4:  # never for RGBA8888, but be safe
        data = b"".join(data[y * bpl : y * bpl + w * 4] for y in range(h))
    return data


def _gray_qimage(gray: bytes, w: int, h: int) -> QImage:
    stride = (w + 3) & ~3
    if stride != w:
        pad = b"\x00" * (stride - w)
        gray = b"".join(gray[y * w : (y + 1) * w] + pad for y in range(h))
    return QImage(gray, w, h, stride, QImage.Format.Format_Grayscale8).copy()


def _scaled_in_strips(read_strip, W: int, H: int, w: int, h: int) -> bytes:
    """RGBA bytes of the W x H image down-scaled to w x h, reading it
    ``STRIP_ROWS`` source rows at a time, so that a huge document never has
    to exist as one full-size QImage.  ``read_strip(y, rows)`` -> QImage."""
    k = max(1, int(STRIP_ROWS * h / H))  # output rows per strip
    parts = []
    for j0 in range(0, h, k):
        j1 = min(h, j0 + k)
        y0 = int(j0 * H / h)
        y1 = min(H, max(y0 + 1, -(-j1 * H // h)))
        strip = read_strip(y0, y1 - y0)
        if strip is None or strip.isNull():
            raise ValueError("could not read the image")
        strip = strip.scaled(
            w, j1 - j0, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        parts.append(_rgba_bytes(strip))
    return b"".join(parts)


def _layer_strip_reader(node, W: int, gray: bool):
    if gray:
        return lambda y, n: _gray_qimage(bytes(node.projectionPixelData(0, y, W, n))[0::2], W, n)
    return lambda y, n: QImage(bytes(node.projectionPixelData(0, y, W, n)), W, n, W * 4, QImage.Format.Format_ARGB32).copy()


def selection_plane(sel, width, height, w, h):
    """One mask byte per captured pixel, including for scaled-down images."""
    if (width, height) == (w, h):
        return bytes(sel.pixelData(0, 0, w, h))

    def read(y, rows):
        return _gray_qimage(bytes(sel.pixelData(0, y, width, rows)), width, rows)

    return _scaled_in_strips(read, width, height, w, h)[::4]


def _label_tree(group):
    return [(n.uniqueId().toString(), n.colorLabel(), n.visible(),
             _label_tree(n) if n.type() == "grouplayer" else None)
            for n in group.childNodes() if n.type().endswith("layer")]


def _filter_layers(group, labels):
    """Keep matching layers and ancestor groups, leaving attached masks intact."""
    found = False
    for node in group.childNodes():
        if not node.type().endswith("layer") or not node.visible():
            continue
        keep = node.colorLabel() in labels
        if not keep and node.type() == "grouplayer":
            keep = _filter_layers(node, labels)
        if not keep:
            node.setVisible(False)
        found |= keep
    return found


def capture_image(doc, merged: bool, max_side: int, labels=None):
    """Pixels for the model -> ``(params, payload)`` for the ``add_image`` call.

    ``merged``: what is visible (all layers); otherwise the active layer.
    Images larger than ``max_side`` are down-scaled (SAM works at ~1k px
    internally; results are still produced at full resolution)."""
    if labels is not None:
        # Use Krita's compositor on a private copy, never toggle the user's
        # layers or add undo entries. Only built when this reference changes.
        from .i18n import _
        copy = doc.clone()
        if copy is None:
            raise ValueError(_("Could not copy layers"))
        try:
            copy.setBatchmode(True)
            if not _filter_layers(copy.rootNode(), labels):
                raise ValueError(_("No visible layers match the color labels"))
            copy.refreshProjection()
            copy.waitForDone()
            return capture_image(copy, True, max_side)
        finally:
            copy.setModified(False)
            copy.close()
    W, H = int(doc.width()), int(doc.height())
    if W <= 0 or H <= 0:
        raise ValueError("empty document")
    small = not max_side or max(W, H) <= max_side
    read_strip = None
    if not merged:
        node = doc.activeNode()
        if _layer_mode_ok(node):
            gray = node.colorModel() == "GRAYA"
            if small:
                data = bytes(node.projectionPixelData(0, 0, W, H))
                if gray:
                    return {"width": W, "height": H, "channels": 2}, data
                # Krita keeps 8-bit RGBA as BGRA in memory = QImage ARGB32 (little endian)
                return {"width": W, "height": H, "channels": 4, "order": "bgra"}, data
            read_strip = _layer_strip_reader(node, W, gray)
    if read_strip is None:

        def read_strip(y, n):
            return doc.projection(0, y, W, n)

    params = {"full_width": W, "full_height": H}
    if small:
        img = read_strip(0, H)
        if img is None or img.isNull():
            raise ValueError("could not read the image")
        w, h, data = W, H, _rgba_bytes(img)
    else:
        s = max_side / float(max(W, H))
        w, h = max(1, round(W * s)), max(1, round(H * s))
        data = _scaled_in_strips(read_strip, W, H, w, h)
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


def clip_alpha(alpha: QImage, sel, x: int, y: int) -> QImage:
    """``alpha`` (placed at x, y) limited to the selection ``sel``, as
    Selection.intersect does to the result."""
    w, h = alpha.width(), alpha.height()
    limit = alpha_qimage(bytes(sel.pixelData(int(x), int(y), w, h)), w, h)
    out = alpha.copy()
    p = QPainter(out)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    p.drawImage(0, 0, limit)
    p.end()
    return out


def rect_f(x, y, w, h) -> QRectF:
    return QRectF(float(x), float(y), float(w), float(h))
