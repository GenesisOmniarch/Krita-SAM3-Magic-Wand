"""Selection service: everything between the wire protocol and the model.

The client (Krita plug-in) owns the *selection document*: an ordered list of
objects, each combined with the running selection by an operation
(add / subtract / intersect).  The service is stateless from the client's
point of view - every request carries the full prompt of an object - but it
caches everything expensive:

* image embeddings live inside the engine sessions (one per image);
* mask logits per object and prompt (so undo/redo and slider changes never
  re-run the model);
* concept (text / exemplar) results per prompt.

All engine calls and all cache mutations happen on one worker thread.
"""

from __future__ import annotations

import logging
import threading
import time
import traceback
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import numpy as np
from scipy import ndimage as ndi

from . import __version__
from .engines.base import ConceptPrompt, Engine, PointPrompt
from .imaging import (
    PostParams,
    bbox_of,
    color_selection,
    edge_of,
    fit_size,
    post_margin,
    postprocess,
    resize_area,
    resize_bilinear,
    resize_bilinear_crop,
    resize_nearest,
)
from .protocol import API_VERSION, encode_plane

log = logging.getLogger(__name__)

OPS = ("add", "subtract", "intersect", "replace", "xor")


class RequestError(ValueError):
    """Bad request from the client (code 400)."""


class NotFound(KeyError):
    """Unknown image (code 404): the client should send it again."""


# ---------------------------------------------------------------------------
# cache records
# ---------------------------------------------------------------------------


def _points_key(points: list, box: Optional[list]) -> tuple:
    pts = tuple((round(float(p[0]), 2), round(float(p[1]), 2), int(p[2])) for p in points)
    bx = tuple(round(float(v), 2) for v in box) if box else None
    return (pts, bx)


def _concept_key(text: Optional[str], boxes: list) -> tuple:
    t = (text or "").strip().lower()
    bx = tuple(tuple(round(float(v), 1) for v in b[:4]) + (int(b[4]) if len(b) > 4 else 1,) for b in boxes)
    return (t, bx)


@dataclass
class PointsObject:
    engine_id: int
    engine_key: Optional[tuple] = None  # prompt currently held by the engine
    cache: "OrderedDict[tuple, np.ndarray]" = field(default_factory=OrderedDict)


@dataclass
class ConceptResult:
    shape: tuple[int, int]
    packed: list[np.ndarray]
    scores: list[float]
    bboxes: list[list[int]]
    rendered: dict = field(default_factory=dict)  # (h, w) -> list[bool arrays]

    def masks_at(self, h: int, w: int) -> list[np.ndarray]:
        key = (h, w)
        if key not in self.rendered:
            full_h, full_w = self.shape
            out = []
            for p in self.packed:
                m = np.unpackbits(p, count=full_h * full_w).reshape(full_h, full_w).astype(bool)
                out.append(resize_nearest(m, h, w) if (h, w) != (full_h, full_w) else m)
            self.rendered = {key: out}  # keep only one size around
        return self.rendered[key]


@dataclass
class ImageEntry:
    id: str
    rgb: np.ndarray  # what the model sees; may be smaller than the image
    handle: Any = None
    full_hw: Optional[tuple] = None  # (height, width) of the real image
    docs: dict = field(default_factory=dict)  # doc -> {client_obj_id: PointsObject}
    concepts: "OrderedDict[tuple, ConceptResult]" = field(default_factory=OrderedDict)
    seed_boxes: "OrderedDict[tuple, Optional[list]]" = field(default_factory=OrderedDict)
    previews: dict = field(default_factory=dict)
    last_used: float = field(default_factory=time.time)

    @property
    def height(self) -> int:
        return int(self.full_hw[0] if self.full_hw else self.rgb.shape[0])

    @property
    def width(self) -> int:
        return int(self.full_hw[1] if self.full_hw else self.rgb.shape[1])

    @property
    def in_scale(self) -> tuple[float, float]:
        """(sx, sy): image pixel coordinates -> model input pixel coordinates."""
        return self.rgb.shape[1] / float(self.width), self.rgb.shape[0] / float(self.height)

    def preview_rgb(self, h: int, w: int) -> np.ndarray:
        if (h, w) == self.rgb.shape[:2]:
            return self.rgb
        if (h, w) not in self.previews:
            self.previews = {(h, w): resize_area(self.rgb, h, w)}
        return self.previews[(h, w)]


# ---------------------------------------------------------------------------
# service
# ---------------------------------------------------------------------------


class Service:
    MAX_LOGIT_CACHE = 16
    MAX_CONCEPT_CACHE = 12

    def __init__(self, engine_factory: Callable[[], Engine], max_images: int = 4):
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sam3-worker")
        self._engine: Optional[Engine] = None
        self._engine_error: Optional[str] = None
        self._engine_ready = threading.Event()
        self._images: "OrderedDict[str, ImageEntry]" = OrderedDict()
        self._max_images = max_images
        self._next_engine_id = 1
        self._load_started = time.time()
        self._executor.submit(self._load_engine, engine_factory)

    # -- lifecycle ------------------------------------------------------------

    def _load_engine(self, factory: Callable[[], Engine]) -> None:
        try:
            self._engine = factory()
            log.info("engine ready: %s (%.1fs)", self._engine.info(), time.time() - self._load_started)
        except BaseException as exc:  # report through /health
            self._engine_error = f"{type(exc).__name__}: {exc}"
            log.error("engine failed to load:\n%s", traceback.format_exc())
        finally:
            self._engine_ready.set()

    def wait_ready(self, timeout: Optional[float] = None) -> bool:
        return self._engine_ready.wait(timeout)

    def shutdown(self) -> None:
        def _close_all():
            for e in list(self._images.values()):
                self._close_entry(e)
            self._images.clear()

        try:
            self._executor.submit(_close_all).result(timeout=10)
        except Exception:
            pass
        self._executor.shutdown(wait=False)

    def _run(self, fn: Callable, *args):
        if not self._engine_ready.is_set():
            self._engine_ready.wait()
        if self._engine is None:
            raise RuntimeError(f"model not available: {self._engine_error}")
        return self._executor.submit(fn, *args).result()

    def health(self) -> dict:
        if not self._engine_ready.is_set():
            status = "loading"
        elif self._engine is None:
            status = "error"
        else:
            status = "ok"
        d = {
            "status": status,
            "version": __version__,
            "api": API_VERSION,
            "images": len(self._images),
        }
        if self._engine is not None:
            d.update(self._engine.info())
        if self._engine_error:
            d["error"] = self._engine_error
        if status == "loading":
            d["loading_seconds"] = round(time.time() - self._load_started, 1)
        return d

    # -- images ---------------------------------------------------------------

    def has_image(self, image_id: str) -> bool:
        return image_id in self._images

    def add_image(self, image_id: str, rgb: np.ndarray, full_size: Optional[tuple] = None) -> dict:
        """Register an image.  ``full_size`` = (width, height) of the real
        image when ``rgb`` is a down-scaled copy; prompts and results always
        use the real image's pixel coordinates."""
        return self._run(self._add_image, image_id, rgb, full_size)

    def _add_image(self, image_id: str, rgb: np.ndarray, full_size: Optional[tuple] = None) -> dict:
        if image_id in self._images:
            self._images.move_to_end(image_id)
            return {"image_id": image_id, "cached": True}
        while len(self._images) >= self._max_images:
            _, old = self._images.popitem(last=False)
            self._close_entry(old)
        full_hw = None
        if full_size is not None:
            fw, fh = int(full_size[0]), int(full_size[1])
            if fw <= 0 or fh <= 0:
                raise RequestError("bad full_size")
            if (fh, fw) != rgb.shape[:2]:
                full_hw = (fh, fw)
        e = self._images[image_id] = ImageEntry(id=image_id, rgb=rgb, full_hw=full_hw)
        return {"image_id": image_id, "cached": False, "width": e.width, "height": e.height}

    def release(self, image_id: str) -> dict:
        return self._run(self._release, image_id)

    def _release(self, image_id: str) -> dict:
        e = self._images.pop(image_id, None)
        if e is not None:
            self._close_entry(e)
        return {"released": e is not None}

    def prepare(self, image_id: str) -> dict:
        """Compute the image embedding ahead of the first click."""
        return self._run(self._prepare, image_id)

    def _prepare(self, image_id: str) -> dict:
        t0 = time.perf_counter()
        e = self._entry(image_id)
        assert self._engine is not None
        self._engine.prepare(e.handle)
        return {"image_id": image_id, "timing_ms": round((time.perf_counter() - t0) * 1000.0, 1)}

    def _close_entry(self, e: ImageEntry) -> None:
        if e.handle is not None and self._engine is not None:
            try:
                self._engine.close(e.handle)
            except Exception as exc:
                log.warning("closing image failed: %s", exc)
        e.handle = None

    def _entry(self, image_id: str) -> ImageEntry:
        e = self._images.get(image_id)
        if e is None:
            raise NotFound(image_id)
        self._images.move_to_end(image_id)
        e.last_used = time.time()
        if e.handle is None:
            assert self._engine is not None
            e.handle = self._engine.open(e.rgb)
        return e

    # -- objects --------------------------------------------------------------

    def _new_engine_id(self) -> int:
        i = self._next_engine_id
        self._next_engine_id += 1
        return i

    def _points_logits(self, e: ImageEntry, doc: str, oid: int, o: dict) -> Optional[np.ndarray]:
        points = o.get("points") or []
        box = o.get("box")
        if not points and not box:
            return None
        for p in points:
            if len(p) < 3 or int(p[2]) not in (0, 1):
                raise RequestError("points must be [x, y, label] with label 0 or 1")
        if box is not None and len(box) != 4:
            raise RequestError("box must be [x0, y0, x1, y1]")
        objs = e.docs.setdefault(doc, {})
        key = _points_key(points, box)
        po = objs.get(oid)
        if po is None:
            po = objs[oid] = PointsObject(engine_id=self._new_engine_id())
        if key in po.cache:
            po.cache.move_to_end(key)
            return po.cache[key]

        assert self._engine is not None
        refine = False
        if po.engine_key is not None:
            old_pts, old_box = po.engine_key
            new_pts, new_box = key
            refine = old_box == new_box and len(new_pts) > len(old_pts) and new_pts[: len(old_pts)] == old_pts
            if not refine:
                # different prompt history: start the object from scratch so the
                # result does not depend on the order of edits (undo, moved points)
                self._engine.remove_object(e.handle, po.engine_id)
                po.engine_id = self._new_engine_id()
        sx, sy = e.in_scale
        prompt = PointPrompt(
            points=np.asarray([p[:2] for p in points], np.float32).reshape(-1, 2) * np.float32([sx, sy]),
            labels=np.asarray([int(p[2]) for p in points], np.int32),
            box=np.asarray(box, np.float32) * np.float32([sx, sy, sx, sy]) if box else None,
        )
        # float16 halves the cache size; logits only matter to ~0.01 precision
        logits = np.asarray(self._engine.predict_points(e.handle, po.engine_id, prompt, refine), np.float16)
        po.engine_key = key
        po.cache[key] = logits
        while len(po.cache) > self.MAX_LOGIT_CACHE:
            po.cache.popitem(last=False)
        return logits

    def _drop_objects(self, e: ImageEntry, doc: str, keep: set) -> None:
        objs = e.docs.get(doc)
        if not objs:
            return
        for oid in [k for k in objs if k not in keep]:
            po = objs.pop(oid)
            if po.engine_key is not None and self._engine is not None:
                self._engine.remove_object(e.handle, po.engine_id)
        if not objs:
            e.docs.pop(doc, None)

    def _seed_box(self, e: ImageEntry, x: float, y: float) -> Optional[list]:
        """Bounding box of the object under a click, used as an exemplar box
        for "select all similar" (concept prompts need boxes, not points)."""
        key = (round(float(x), 1), round(float(y), 1))
        if key in e.seed_boxes:
            return e.seed_boxes[key]
        logits = self._points_logits(e, "_seed", 1, {"points": [[x, y, 1]]})
        self._drop_objects(e, "_seed", set())
        bb = None
        if logits is not None:
            lh, lw = logits.shape
            lb = bbox_of(np.asarray(logits) > 0)
            if lb:
                sx, sy = e.width / float(lw), e.height / float(lh)
                bb = [lb[0] * sx, lb[1] * sy, lb[2] * sx, lb[3] * sy]
        e.seed_boxes[key] = bb
        while len(e.seed_boxes) > 64:
            e.seed_boxes.popitem(last=False)
        return bb

    def _concept(self, e: ImageEntry, o: dict) -> ConceptResult:
        text = o.get("text")
        boxes = list(o.get("boxes") or [])
        for b in boxes:
            if len(b) not in (4, 5):
                raise RequestError("concept boxes must be [x0, y0, x1, y1(, label)]")
        for p in o.get("seed_points") or []:
            if len(p) < 2:
                raise RequestError("seed_points must be [x, y(, label)]")
            bb = self._seed_box(e, p[0], p[1])
            if bb:
                boxes.append(list(bb) + [int(p[2]) if len(p) > 2 else 1])
        key = _concept_key(text, boxes)
        if key in e.concepts:
            e.concepts.move_to_end(key)
            return e.concepts[key]
        assert self._engine is not None
        sx, sy = e.in_scale
        prompt = ConceptPrompt(
            text=text,
            boxes=np.asarray([b[:4] for b in boxes], np.float32).reshape(-1, 4) * np.float32([sx, sy, sx, sy]),
            box_labels=np.asarray([int(b[4]) if len(b) > 4 else 1 for b in boxes], np.int32),
        )
        insts = self._engine.predict_concept(e.handle, prompt) if (key[0] or boxes) else []
        masks = [np.asarray(i.mask, bool) for i in insts]
        for m in masks:
            if m.shape != e.rgb.shape[:2]:
                raise RuntimeError(f"engine returned a {m.shape} mask for a {e.rgb.shape[:2]} image")
        bboxes = []
        for m in masks:
            bb = bbox_of(m) or [0, 0, 0, 0]
            # model pixels -> image pixels (bbox is [x0, y0, x1, y1], exclusive end)
            bboxes.append(
                [int(np.floor(bb[0] / sx)), int(np.floor(bb[1] / sy)), int(np.ceil(bb[2] / sx)), int(np.ceil(bb[3] / sy))]
            )
        res = ConceptResult(
            shape=e.rgb.shape[:2],
            packed=[np.packbits(m.reshape(-1)) for m in masks],
            scores=[float(i.score) for i in insts],
            bboxes=bboxes,
        )
        e.concepts[key] = res
        while len(e.concepts) > self.MAX_CONCEPT_CACHE:
            e.concepts.popitem(last=False)
        return res

    # -- compose --------------------------------------------------------------

    def compose(self, req: dict) -> dict:
        return self._run(self._compose, req)

    def _compose(self, req: dict) -> dict:
        t0 = time.perf_counter()
        if "image_id" not in req:
            raise RequestError("image_id is required")
        e = self._entry(str(req["image_id"]))
        doc = str(req.get("doc") or "default")
        objects = req.get("objects") or []
        if not isinstance(objects, list):
            raise RequestError("objects must be a list")
        post = PostParams.from_dict(req.get("post"))
        out_cfg = req.get("output") or {}
        mode = out_cfg.get("mode", "preview")
        if mode not in ("preview", "full"):
            raise RequestError("output.mode must be 'preview' or 'full'")
        max_side = int(out_cfg.get("max_side", 1024)) if mode == "preview" else None
        oh, ow, scale = fit_size(e.height, e.width, max_side)
        active_id = req.get("active_id")
        base = req.get("base")  # optional existing selection to combine with

        sel = np.zeros((oh, ow), bool)
        if base is not None:
            from .protocol import decode_plane

            b = decode_plane(base)
            sel = resize_nearest(b >= 128, oh, ow) if b.shape != (oh, ow) else b >= 128
        active_mask = None
        infos = []
        seen: set = set()
        for o in objects:
            try:
                oid = int(o["id"])
            except (KeyError, TypeError, ValueError):
                raise RequestError("every object needs an integer id")
            seen.add(oid)
            op = o.get("op", "add")
            if op not in OPS:
                raise RequestError(f"unknown op {op!r}")
            kind = o.get("type", "points")
            info: dict = {"id": oid, "type": kind}
            if kind == "points":
                logits = self._points_logits(e, doc, oid, o)
                if logits is None:
                    m = np.zeros((oh, ow), bool)
                else:
                    thr = float(o.get("threshold", 0.0))
                    m = resize_bilinear(logits, oh, ow) > thr
            elif kind == "concept":
                cres = self._concept(e, o)
                min_score = float(o.get("min_score", 0.5))
                exclude = {int(i) for i in (o.get("exclude") or [])}
                include = o.get("include")
                include = {int(i) for i in include} if include is not None else None
                masks = cres.masks_at(oh, ow)
                m = np.zeros((oh, ow), bool)
                inst_info = []
                for i, (mm, sc, bb) in enumerate(zip(masks, cres.scores, cres.bboxes)):
                    on = (sc >= min_score and i not in exclude) or (include is not None and i in include)
                    if on:
                        m |= mm
                    inst_info.append({"index": i, "score": round(sc, 4), "bbox": bb, "selected": bool(on)})
                info["instances"] = inst_info
            else:
                raise RequestError(f"unknown object type {kind!r}")

            if op == "add":
                sel |= m
            elif op == "subtract":
                sel &= ~m
            elif op == "intersect":
                sel &= m
            elif op == "xor":
                sel ^= m
            elif op == "replace":
                sel = m.copy()
            area = int(m.sum())
            info["area"] = int(round(area / (scale * scale)))
            info["bbox"] = self._full_bbox(bbox_of(m), scale, e)
            infos.append(info)
            if active_id is not None and oid == int(active_id):
                active_mask = m

        self._drop_objects(e, doc, seen)
        if req.get("ephemeral"):
            self._drop_objects(e, doc, set())

        guide = e.preview_rgb(oh, ow) if post.edge_refine > 0 or (post.grow > 0 and post.dark_stop > 0) else None
        alpha = postprocess(sel, post, scale=scale, guide_rgb=guide)
        align = 4 if mode == "preview" else 1
        result = {
            "image_id": e.id,
            "mode": mode,
            "width": ow,
            "height": oh,
            "scale": scale,
            "full_width": e.width,
            "full_height": e.height,
            "selection": encode_plane(alpha, align),
            "objects": infos,
            "empty": bool(alpha.max() == 0) if alpha.size else True,
        }
        hard = alpha >= 128
        sb = bbox_of(hard)
        result["bbox"] = self._full_bbox(sb, scale, e)
        if mode == "preview":
            result["edge"] = encode_plane(edge_of(hard).astype(np.uint8) * 255, align)
            if active_mask is not None:
                result["active"] = encode_plane(active_mask.astype(np.uint8) * 255, align)
        result["timing_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
        return result

    @staticmethod
    def _full_bbox(bb, scale: float, e: ImageEntry):
        if not bb:
            return None
        x0, y0, x1, y1 = [int(round(v / scale)) for v in bb]
        return [max(0, x0), max(0, y0), min(e.width, x1), min(e.height, y1)]

    # -- single object masks (used by the Krita plug-in) -----------------------

    def object_mask(self, req: dict, boundary_mask: bytes = b"") -> tuple[dict, bytes]:
        """Mask of one selection object, cropped to where it is non-zero.

        Request::

            {"image_id", "doc", "object": {...one object as in compose...},
             "live_ids": [ids of objects still in the document] (optional),
             "post": {...PostParams...},
             "output": {"mode": "full" | "preview", "max_side": 1024, "edge": bool},
             "ephemeral": bool}

        Returns ``(result, payload)``; the payload is the uint8 alpha of the
        ``width`` x ``height`` crop at ``x, y`` (output pixels; output pixels =
        image pixels x ``scale``), followed by an equally sized edge plane when
        ``output.edge`` is true.
        """
        return self._run(self._object_mask, req, boundary_mask)

    def _object_mask(self, req: dict, boundary_mask: bytes) -> tuple[dict, bytes]:
        t0 = time.perf_counter()
        if "image_id" not in req:
            raise RequestError("image_id is required")
        e = self._entry(str(req["image_id"]))
        doc = str(req.get("doc") or "default")
        o = req.get("object")
        if not isinstance(o, dict):
            raise RequestError("object is required")
        try:
            oid = int(o["id"])
        except (KeyError, TypeError, ValueError):
            raise RequestError("object needs an integer id")
        post = PostParams.from_dict(req.get("post"))
        out_cfg = req.get("output") or {}
        mode = out_cfg.get("mode", "full")
        if mode not in ("preview", "full"):
            raise RequestError("output.mode must be 'preview' or 'full'")
        max_side = int(out_cfg.get("max_side", 1024)) if mode == "preview" else None
        oh, ow, scale = fit_size(e.height, e.width, max_side)
        live = req.get("live_ids")
        if live is not None:
            self._drop_objects(e, doc, {int(i) for i in live} | {oid})

        margin = post_margin(post, scale)
        kind = o.get("type", "points")
        info: dict = {"id": oid, "type": kind}
        crop = None  # (bool mask, x0, y0)
        color_alpha = None
        if kind in ("color", "boundary"):
            limit = None
            if boundary_mask:
                h, w = e.rgb.shape[:2]
                if len(boundary_mask) != w * h:
                    raise RequestError("selection boundary must match the captured image")
                limit = np.frombuffer(boundary_mask, np.uint8).reshape(h, w)
            plane = color_selection(e.rgb, o, e.width, e.height, limit)
            color_alpha = resize_nearest(plane, oh, ow)
            bounds = bbox_of(color_alpha > 0)
            if bounds:
                x0, y0 = max(0, bounds[0] - margin), max(0, bounds[1] - margin)
                color_alpha = color_alpha[y0:bounds[3] + margin, x0:bounds[2] + margin]
                crop = (color_alpha > 0, x0, y0)
        elif kind == "points":
            logits = self._points_logits(e, doc, oid, o)
            if logits is not None:
                crop = self._threshold_crop(logits, float(o.get("threshold", 0.0)), oh, ow, margin)
        elif kind == "concept":
            cres = self._concept(e, o)
            min_score = float(o.get("min_score", 0.5))
            exclude = {int(i) for i in (o.get("exclude") or [])}
            include = {int(i) for i in (o.get("include") or [])}
            chosen = []
            inst_info = []
            for i, (sc, bb) in enumerate(zip(cres.scores, cres.bboxes)):
                on = (sc >= min_score and i not in exclude) or i in include
                if on:
                    chosen.append(i)
                inst_info.append({"index": i, "score": round(sc, 4), "bbox": bb, "selected": bool(on)})
            info["instances"] = inst_info
            if chosen:
                masks = cres.masks_at(oh, ow)
                x0 = max(0, int(min(cres.bboxes[i][0] for i in chosen) * scale) - margin - 1)
                y0 = max(0, int(min(cres.bboxes[i][1] for i in chosen) * scale) - margin - 1)
                x1 = min(ow, int(np.ceil(max(cres.bboxes[i][2] for i in chosen) * scale)) + margin + 1)
                y1 = min(oh, int(np.ceil(max(cres.bboxes[i][3] for i in chosen) * scale)) + margin + 1)
                m = np.zeros((y1 - y0, x1 - x0), bool)
                for i in chosen:
                    m |= masks[i][y0:y1, x0:x1]
                crop = (m, x0, y0)
        else:
            raise RequestError(f"unknown object type {kind!r}")
        if req.get("ephemeral"):
            self._drop_objects(e, doc, set())

        want_edge = bool(out_cfg.get("edge", mode == "preview"))
        alpha = None
        if crop is not None and crop[0].any():
            m, x0, y0 = crop
            guide = None
            if post.edge_refine > 0 or (post.grow > 0 and post.dark_stop > 0):
                guide = e.preview_rgb(oh, ow)[y0 : y0 + m.shape[0], x0 : x0 + m.shape[1]]
            a = postprocess(m, post, scale=scale, guide_rgb=guide)
            if color_alpha is not None and o.get("spread", 100) < 100:
                a[m] = (a[m].astype(np.uint16) * color_alpha[m] + 127) // 255
            bb = bbox_of(a > 0)
            if bb:
                alpha = np.ascontiguousarray(a[bb[1] : bb[3], bb[0] : bb[2]])
                ax, ay = x0 + bb[0], y0 + bb[1]
        result = {
            "id": oid,
            "mode": mode,
            "scale": scale,
            "out_width": ow,
            "out_height": oh,
            "full_width": e.width,
            "full_height": e.height,
            "info": info,
        }
        if alpha is None:
            result.update({"empty": True, "x": 0, "y": 0, "width": 0, "height": 0, "area": 0, "bbox": None})
            payload = b""
        else:
            h, w = alpha.shape
            hard = alpha >= 128
            result.update(
                {
                    "empty": False,
                    "x": int(ax),
                    "y": int(ay),
                    "width": int(w),
                    "height": int(h),
                    "area": int(round(int(hard.sum()) / (scale * scale))),
                    "bbox": self._full_bbox([ax, ay, ax + w, ay + h], scale, e),
                }
            )
            payload = alpha.tobytes()
            if want_edge:
                # the outline of the area that is selected at all (as far as
                # Krita's marching ants go), around the outside only: rings
                # around every small hole of a textured area would turn the
                # preview into noise, while the area is almost all selected
                payload += (edge_of(ndi.binary_fill_holes(alpha > 0)).astype(np.uint8) * 255).tobytes()
        result["edge"] = want_edge and alpha is not None
        result["timing_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
        return result, payload

    @staticmethod
    def _threshold_crop(logits: np.ndarray, thr: float, oh: int, ow: int, margin: int):
        """Threshold ``logits`` resized to (oh, ow), only around the object."""
        lg = np.asarray(logits, dtype=np.float32)
        lh, lw = lg.shape
        lb = bbox_of(lg > thr)
        if lb is None:
            return None
        sy, sx = oh / float(lh), ow / float(lw)
        # a bilinear sample is positive only within one source pixel of a
        # positive source pixel: expand by that, plus the post-processing margin
        y0 = max(0, int(np.floor((lb[1] - 1) * sy)) - margin - 1)
        y1 = min(oh, int(np.ceil((lb[3] + 1) * sy)) + margin + 1)
        x0 = max(0, int(np.floor((lb[0] - 1) * sx)) - margin - 1)
        x1 = min(ow, int(np.ceil((lb[2] + 1) * sx)) + margin + 1)
        m = resize_bilinear_crop(lg, oh, ow, y0, y1, x0, x1) > thr
        return m, x0, y0

    # -- hit test -------------------------------------------------------------

    def hittest(self, req: dict) -> dict:
        return self._run(self._hittest, req)

    def _hittest(self, req: dict) -> dict:
        e = self._entry(str(req["image_id"]))
        sx, sy = e.in_scale
        x, y = float(req["x"]) * sx, float(req["y"]) * sy
        mh, mw = e.rgb.shape[:2]
        xi = int(min(max(x, 0), mw - 1))
        yi = int(min(max(y, 0), mh - 1))
        cres = self._concept(e, req.get("concept") or {})
        hits = []
        for i, p in enumerate(cres.packed):
            bit = yi * mw + xi
            if (p[bit >> 3] >> (7 - (bit & 7))) & 1:
                hits.append({"index": i, "score": round(cres.scores[i], 4)})
        return {"hits": hits}
