"""CPU-only stand-in engine (no model).

Used by the test-suite and for trying the Krita plug-in without a GPU. It behaves
like a classic colour-based magic wand: a positive click grows a region of
similar colour, a negative click removes the region connected to it. A
concept prompt with a box selects every region similar in colour to the box
contents; a text prompt is matched against a few colour names.
"""

from __future__ import annotations

from typing import Sequence

import numpy as np
from scipy import ndimage as ndi

from .base import ConceptPrompt, Engine, Instance, PointPrompt

_COLOURS = {
    "red": (220, 40, 40),
    "green": (40, 180, 60),
    "blue": (40, 70, 220),
    "yellow": (230, 210, 40),
    "white": (245, 245, 245),
    "black": (10, 10, 10),
}


class _Img:
    def __init__(self, rgb: np.ndarray):
        self.rgb = rgb[..., :3].astype(np.int16)
        self.h, self.w = rgb.shape[:2]


class MockEngine(Engine):
    name = "mock-colour-wand"
    device = "cpu"

    def __init__(self, tolerance: float = 40.0):
        self.tolerance = tolerance
        self.calls: list[tuple] = []  # for tests

    def open(self, rgb: np.ndarray) -> _Img:
        self.calls.append(("open", rgb.shape))
        return _Img(rgb)

    def _region(self, img: _Img, x: float, y: float) -> np.ndarray:
        xi = int(min(max(round(x), 0), img.w - 1))
        yi = int(min(max(round(y), 0), img.h - 1))
        seed = img.rgb[yi, xi]
        similar = np.abs(img.rgb - seed).max(axis=-1) <= self.tolerance
        lab, _ = ndi.label(similar)
        return lab == lab[yi, xi]

    def predict_points(self, handle: _Img, obj_id: int, prompt: PointPrompt, refine: bool):
        self.calls.append(("points", obj_id, len(prompt.points), refine))
        mask = np.zeros((handle.h, handle.w), bool)
        if prompt.box is not None:
            x0, y0, x1, y1 = [int(round(v)) for v in prompt.box]
            x0, x1 = sorted((max(0, x0), min(handle.w, x1)))
            y0, y1 = sorted((max(0, y0), min(handle.h, y1)))
            inside = np.zeros_like(mask)
            inside[y0:y1, x0:x1] = True
            region = self._region(handle, (x0 + x1) / 2, (y0 + y1) / 2)
            mask |= region & inside
        for (x, y), lab in zip(prompt.points.tolist(), prompt.labels.tolist()):
            if lab == 1:
                mask |= self._region(handle, x, y)
        for (x, y), lab in zip(prompt.points.tolist(), prompt.labels.tolist()):
            if lab == 0:
                mask &= ~self._region(handle, x, y)
        # signed distance gives smooth "logits" so the threshold slider works
        inside_d = ndi.distance_transform_edt(mask)
        outside_d = ndi.distance_transform_edt(~mask)
        logits = np.where(mask, inside_d, -outside_d).astype(np.float32)
        return np.clip(logits, -20, 20)

    def remove_object(self, handle, obj_id: int) -> None:
        self.calls.append(("remove", obj_id))

    def predict_concept(self, handle: _Img, prompt: ConceptPrompt) -> Sequence[Instance]:
        self.calls.append(("concept", prompt.text, len(prompt.boxes)))
        refs: list[np.ndarray] = []
        for box, lab in zip(np.asarray(prompt.boxes).tolist(), np.asarray(prompt.box_labels).tolist()):
            if lab != 1:
                continue
            x0, y0, x1, y1 = [int(round(v)) for v in box]
            x0, x1 = sorted((max(0, x0), min(handle.w, x1)))
            y0, y1 = sorted((max(0, y0), min(handle.h, y1)))
            if x1 > x0 and y1 > y0:
                refs.append(np.median(handle.rgb[y0:y1, x0:x1].reshape(-1, 3), axis=0))
        text = (prompt.text or "").lower()
        for name, col in _COLOURS.items():
            if name in text:
                refs.append(np.array(col))
        out: list[Instance] = []
        for ref in refs:
            dist = np.abs(handle.rgb - ref.astype(np.int16)).max(axis=-1)
            similar = dist <= self.tolerance * 1.5
            lab, n = ndi.label(similar)
            if n == 0:
                continue
            sizes = np.bincount(lab.ravel(), minlength=n + 1)
            for i in np.argsort(-sizes[1:])[:20] + 1:
                if sizes[i] < 16:
                    continue
                m = lab == i
                score = float(1.0 - min(dist[m].mean() / 255.0 * 4, 0.9))
                out.append(Instance(mask=m, score=score))
        out.sort(key=lambda i: -i.score)
        return out
