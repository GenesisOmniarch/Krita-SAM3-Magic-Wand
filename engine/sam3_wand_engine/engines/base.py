"""Engine interface: the only place that knows about a segmentation model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Sequence

import numpy as np


@dataclass
class PointPrompt:
    """Interactive (SAM-style) prompt for one object, in image pixel coordinates."""

    points: np.ndarray  # (N, 2) float32  x, y
    labels: np.ndarray  # (N,) int32       1 = positive, 0 = negative
    box: Optional[np.ndarray] = None  # (4,) float32 x0, y0, x1, y1


@dataclass
class ConceptPrompt:
    """Open-vocabulary prompt: text and/or exemplar boxes (pixel x0, y0, x1, y1)."""

    text: Optional[str]
    boxes: np.ndarray  # (M, 4) float32
    box_labels: np.ndarray  # (M,) int32 1 = positive exemplar, 0 = negative


@dataclass
class Instance:
    mask: np.ndarray  # (H, W) bool, full resolution
    score: float


class Engine:
    """Segmentation backend.

    All methods are called from a single worker thread, so implementations
    do not need to be thread safe.
    """

    name = "base"
    device = "cpu"

    def open(self, rgb: np.ndarray) -> Any:
        """Prepare an image (H, W, 3 uint8); returns an opaque handle."""
        raise NotImplementedError

    def close(self, handle: Any) -> None:
        pass

    def prepare(self, handle: Any) -> None:
        """Optionally compute the image embedding before the first prompt."""
        pass

    def predict_points(
        self,
        handle: Any,
        obj_id: int,
        prompt: PointPrompt,
        refine: bool,
    ) -> np.ndarray:
        """Segment one object; returns mask *logits* (any resolution, float32).

        The logits cover the whole image and are resized bilinearly to the
        image size by the caller; ``> 0`` means inside.  ``refine`` is True when
        ``prompt`` only appends clicks to the previous prompt of ``obj_id``.
        """
        raise NotImplementedError

    def remove_object(self, handle: Any, obj_id: int) -> None:
        pass

    def predict_concept(self, handle: Any, prompt: ConceptPrompt) -> Sequence[Instance]:
        """Find every instance of a concept (text and/or exemplar boxes)."""
        raise NotImplementedError

    def info(self) -> dict:
        return {"engine": self.name, "device": self.device}
