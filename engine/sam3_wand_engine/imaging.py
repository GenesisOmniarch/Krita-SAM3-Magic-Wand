"""Pure-numpy/scipy image helpers: resizing, mask post-processing, edge refinement.

Everything here works on plain numpy arrays so it can be unit-tested without
torch or a GPU.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage as ndi

# ---------------------------------------------------------------------------
# Resizing
# ---------------------------------------------------------------------------


def _src_coords(out_size: int, in_size: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Sample positions for bilinear resizing with ``align_corners=False``.

    Matches ``torch.nn.functional.interpolate(mode="bilinear", align_corners=False)``
    which is what SAM uses to bring low-res mask logits to image resolution.
    """
    scale = in_size / out_size
    pos = (np.arange(out_size, dtype=np.float64) + 0.5) * scale - 0.5
    pos = np.clip(pos, 0.0, in_size - 1)
    i0 = np.floor(pos).astype(np.intp)
    i1 = np.minimum(i0 + 1, in_size - 1)
    w = (pos - i0).astype(np.float32)
    return i0, i1, w


def resize_bilinear(src: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    """Bilinear resize of a 2-D float array (separable, memory friendly)."""
    src = np.asarray(src, dtype=np.float32)
    if src.shape == (out_h, out_w):
        return src.copy()
    return resize_bilinear_crop(src, out_h, out_w, 0, out_h, 0, out_w)


def resize_bilinear_crop(
    src: np.ndarray, out_h: int, out_w: int, y0: int, y1: int, x0: int, x1: int
) -> np.ndarray:
    """Rows ``y0:y1`` and columns ``x0:x1`` of ``resize_bilinear(src, out_h, out_w)``,
    computed without rendering the rest of the image."""
    src = np.asarray(src, dtype=np.float32)
    in_h, in_w = src.shape
    sy0, sy1, wy = _src_coords(out_h, in_h)
    sx0, sx1, wx = _src_coords(out_w, in_w)
    sy0, sy1, wy = sy0[y0:y1], sy1[y0:y1], wy[y0:y1]
    sx0, sx1, wx = sx0[x0:x1], sx1[x0:x1], wx[x0:x1]
    rows = src[sy0, :] * (1.0 - wy)[:, None] + src[sy1, :] * wy[:, None]  # (h, in_w)
    out = rows[:, sx0]
    out *= 1.0 - wx
    out += rows[:, sx1] * wx
    return out


def resize_nearest(src: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    """Nearest-neighbour resize for 2-D or 3-D (H, W, C) arrays."""
    in_h, in_w = src.shape[:2]
    if (in_h, in_w) == (out_h, out_w):
        return src
    yi = np.minimum(((np.arange(out_h) + 0.5) * (in_h / out_h)).astype(np.intp), in_h - 1)
    xi = np.minimum(((np.arange(out_w) + 0.5) * (in_w / out_w)).astype(np.intp), in_w - 1)
    return src[yi[:, None], xi[None, :]]


def resize_area(src: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    """Down-scale with box averaging (good quality for previews of RGB images)."""
    in_h, in_w = src.shape[:2]
    if (in_h, in_w) == (out_h, out_w):
        return src
    if out_h > in_h or out_w > in_w:
        return resize_nearest(src, out_h, out_w)
    work = src.astype(np.float32)
    # integral image along each axis, then sample bin edges
    ys = np.linspace(0, in_h, out_h + 1)
    xs = np.linspace(0, in_w, out_w + 1)
    yi = np.round(ys).astype(np.intp)
    xi = np.round(xs).astype(np.intp)
    yi[1:] = np.maximum(yi[1:], yi[:-1] + 1)
    xi[1:] = np.maximum(xi[1:], xi[:-1] + 1)
    yi = np.minimum(yi, in_h)
    xi = np.minimum(xi, in_w)
    cs = np.cumsum(work, axis=0)
    cs = np.concatenate([np.zeros_like(cs[:1]), cs], axis=0)
    rows = (cs[yi[1:]] - cs[yi[:-1]]) / np.maximum(yi[1:] - yi[:-1], 1).reshape(
        (-1,) + (1,) * (work.ndim - 1)
    )
    cs = np.cumsum(rows, axis=1)
    cs = np.concatenate([np.zeros_like(cs[:, :1]), cs], axis=1)
    out = (cs[:, xi[1:]] - cs[:, xi[:-1]]) / np.maximum(xi[1:] - xi[:-1], 1).reshape(
        (1, -1) + (1,) * (work.ndim - 2)
    )
    if np.issubdtype(src.dtype, np.integer):
        return np.clip(np.round(out), 0, np.iinfo(src.dtype).max).astype(src.dtype)
    return out.astype(src.dtype)


def fit_size(h: int, w: int, max_side: int | None) -> tuple[int, int, float]:
    """Size that fits inside ``max_side`` keeping aspect (never upscales)."""
    if not max_side or max(h, w) <= max_side:
        return h, w, 1.0
    s = max_side / float(max(h, w))
    return max(1, int(round(h * s))), max(1, int(round(w * s))), s


# ---------------------------------------------------------------------------
# Mask post-processing
# ---------------------------------------------------------------------------


@dataclass
class PostParams:
    """Post-processing applied to the composed selection.

    All lengths are in *full resolution* image pixels; they are scaled
    automatically when rendering a downscaled preview.
    """

    fill_holes: float = 0.0  # max hole area to fill (px^2); <0 = fill every hole
    min_island: float = 0.0  # remove disconnected parts smaller than this (px^2)
    grow: float = 0.0  # >0 grow, <0 shrink (px)
    dark_stop: float = 0.0  # luminance threshold, 0 disables the barrier
    smooth: float = 0.0  # boundary smoothing radius (px)
    antialias: bool = True
    edge_refine: float = 0.0  # guided-filter radius (px); 0 = off
    feather: float = 0.0  # feather radius (px)

    @classmethod
    def from_dict(cls, d: dict | None) -> "PostParams":
        d = d or {}
        p = cls()
        for k in ("fill_holes", "min_island", "grow", "dark_stop", "smooth", "edge_refine", "feather"):
            if k in d and d[k] is not None:
                setattr(p, k, float(d[k]))
        if "antialias" in d:
            p.antialias = bool(d["antialias"])
        return p


def fill_holes(mask: np.ndarray, max_area: float) -> np.ndarray:
    if max_area == 0 or not mask.any():
        return mask
    filled = ndi.binary_fill_holes(mask)
    if max_area < 0:
        return filled
    holes = filled & ~mask
    if not holes.any():
        return mask
    lab, n = ndi.label(holes)
    sizes = np.bincount(lab.ravel(), minlength=n + 1)
    small = sizes <= max_area
    small[0] = False
    return mask | small[lab]


def remove_islands(mask: np.ndarray, min_area: float) -> np.ndarray:
    if min_area <= 0 or not mask.any():
        return mask
    lab, n = ndi.label(mask)
    if n <= 1:
        return mask
    sizes = np.bincount(lab.ravel(), minlength=n + 1)
    keep = sizes >= min_area
    keep[0] = False
    if not keep.any():  # never delete everything: keep the largest part
        keep[np.argmax(sizes[1:]) + 1] = True
    return keep[lab]


def grow_shrink(mask: np.ndarray, amount: float) -> np.ndarray:
    """Grow (amount > 0) or shrink (amount < 0) by an exact Euclidean radius."""
    if amount == 0 or not mask.any():
        return mask
    if amount > 0:
        if mask.all():
            return mask
        dist = ndi.distance_transform_edt(~mask)
        return dist <= amount
    dist = ndi.distance_transform_edt(mask)
    return dist > -amount


def smooth_boundary(mask: np.ndarray, radius: float) -> np.ndarray:
    """Remove jaggies / small bumps: blur then re-threshold."""
    if radius <= 0 or not mask.any():
        return mask
    soft = ndi.gaussian_filter(mask.astype(np.float32), sigma=radius / 2.0)
    return soft >= 0.5


def box_filter(img: np.ndarray, r: int) -> np.ndarray:
    return ndi.uniform_filter(img, size=2 * r + 1, mode="reflect")


def guided_filter(guide: np.ndarray, src: np.ndarray, r: int, eps: float = 1e-3) -> np.ndarray:
    """Grey-scale guided filter (He et al.): makes ``src`` edges follow ``guide``."""
    I = guide.astype(np.float32)
    p = src.astype(np.float32)
    mean_I = box_filter(I, r)
    mean_p = box_filter(p, r)
    corr_Ip = box_filter(I * p, r)
    var_I = box_filter(I * I, r) - mean_I * mean_I
    a = (corr_Ip - mean_I * mean_p) / (var_I + eps)
    b = mean_p - a * mean_I
    return box_filter(a, r) * I + box_filter(b, r)


def luminance(rgb: np.ndarray) -> np.ndarray:
    rgb = rgb.astype(np.float32) / 255.0
    return rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114


def postprocess(
    mask: np.ndarray,
    params: PostParams,
    scale: float = 1.0,
    guide_rgb: np.ndarray | None = None,
) -> np.ndarray:
    """Hard mask -> uint8 alpha (0..255) with all refinements applied.

    ``scale`` is the ratio (render size / full size) so that pixel based
    parameters keep their visual meaning in previews.
    """
    m = mask.astype(bool)
    area_scale = scale * scale
    if params.fill_holes:
        fh = params.fill_holes if params.fill_holes < 0 else params.fill_holes * area_scale
        m = fill_holes(m, fh)
    if params.min_island > 0:
        m = remove_islands(m, params.min_island * area_scale)
    if params.smooth > 0:
        m = smooth_boundary(m, params.smooth * scale)
    if params.grow:
        grown = grow_shrink(m, params.grow * scale)
        if params.grow > 0 and params.dark_stop > 0 and guide_rgb is not None:
            # Keep the original, but only grow into connected, brighter pixels.
            allowed = grown & (luminance(guide_rgb) * 255 > params.dark_stop)
            grown = ndi.binary_propagation(m, mask=m | allowed)
        m = grown

    soft: np.ndarray
    if params.edge_refine > 0 and guide_rgb is not None and m.any() and not m.all():
        r = max(1, int(round(params.edge_refine * scale)))
        guide = luminance(guide_rgb)
        soft = guided_filter(guide, m.astype(np.float32), r, eps=1e-3)
        # only allow changes in a band around the original boundary
        band = grow_shrink(m, r * 2) & ~grow_shrink(m, -r * 2)
        soft = np.where(band, soft, m.astype(np.float32))
        soft = np.clip(soft, 0.0, 1.0)
    elif params.antialias and m.any() and not m.all():
        soft = ndi.gaussian_filter(m.astype(np.float32), sigma=0.6)
        # keep the interior/exterior exactly binary, only touch the edge
        soft = np.where(np.abs(soft - m) < 0.5, soft, m.astype(np.float32))
    else:
        soft = m.astype(np.float32)

    if params.feather > 0:
        soft = ndi.gaussian_filter(soft, sigma=max(params.feather * scale / 2.0, 0.3))

    return np.clip(np.round(soft * 255.0), 0, 255).astype(np.uint8)


def post_margin(params: PostParams, scale: float = 1.0) -> int:
    """How far (output pixels) post-processing can move the mask boundary;
    used to crop work to the region around the object."""
    m = 3.0
    m += max(params.grow, 0.0) * scale
    m += params.smooth * scale
    m += params.feather * scale * 1.5
    if params.edge_refine > 0:
        m += max(1, round(params.edge_refine * scale)) * 3
    return int(np.ceil(m))


def edge_of(mask: np.ndarray, width: int = 1) -> np.ndarray:
    """Boundary pixels of a boolean mask (inner edge)."""
    if not mask.any():
        return mask
    inner = ndi.binary_erosion(mask, iterations=width, border_value=0)
    return mask & ~inner


def bbox_of(mask: np.ndarray) -> list[int] | None:
    ys = np.flatnonzero(mask.any(axis=1))
    if ys.size == 0:
        return None
    xs = np.flatnonzero(mask.any(axis=0))
    return [int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1]


SEED_RADIUS = 2  # the reference colour of the colour wand: median of 5 x 5 pixels


def color_selection(rgb, obj, full_width, full_height, limit=None):
    """Seeded colour selection on the captured RGB pixels, before refinement."""
    h, w = rgb.shape[:2]
    tol = min(255, max(0, int(obj.get("tolerance", 20))))
    spread = min(100, max(0, int(obj.get("spread", 100)))) / 100
    boundary = obj["type"] == "boundary"
    if boundary:
        color = bytes.fromhex(obj.get("boundary", "#000000").lstrip("#"))
        if len(color) != 3:
            raise ValueError("Expected #RRGGBB boundary colour")
        target = np.frombuffer(color, np.uint8)

    points = list(obj.get("points") or [])
    box = obj.get("box")
    x0, y0, x1, y1 = 0, 0, w, h
    if box:
        x0 = max(0, int(box[0] * w / full_width))
        y0 = max(0, int(box[1] * h / full_height))
        x1 = min(w, int(np.ceil(box[2] * w / full_width)))
        y1 = min(h, int(np.ceil(box[3] * h / full_height)))
        points.insert(0, ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, 1))
    out = np.zeros((h, w), np.uint8)
    if x0 >= x1 or y0 >= y1:
        return out
    patch = rgb[y0:y1, x0:x1, :3]
    result = out[y0:y1, x0:x1]
    for x, y, label in points:
        ix, iy = int(x * w / full_width) - x0, int(y * h / full_height) - y0
        if not (0 <= ix < patch.shape[1] and 0 <= iy < patch.shape[0]):
            continue
        if boundary:
            ref = target
        else:
            # The colour under the pointer, taken from its neighbourhood: a
            # single pixel of a textured or noisy image can be far from the
            # colour around it, and then almost nothing would be selected,
            # while the pixel next to it selects the whole area.
            r = SEED_RADIUS
            win = patch[max(0, iy - r): iy + r + 1, max(0, ix - r): ix + r + 1].reshape(-1, 3)
            ref = np.median(win, axis=0).round().astype(np.int16)
        diff = np.abs(np.subtract(patch, ref, dtype=np.int16)).max(axis=2)
        valid = diff > tol if boundary else diff <= tol
        if obj.get("gap", 0) > 0:
            # Bridge short horizontal/vertical breaks without thickening the ink.
            ink = ~valid
            for axis, ratio in ((0, h / full_height), (1, w / full_width)):
                n = round(min(64, obj["gap"]) * ratio)
                if n:
                    thick = ndi.maximum_filter1d(ink, n + 1, axis=axis, mode="constant")
                    closed = ndi.minimum_filter1d(thick, n + 1, axis=axis, mode="constant", origin=-(n % 2))
                    valid &= ~closed
        if limit is not None:
            valid &= limit[y0:y1, x0:x1] > 0
        seed = np.zeros_like(valid)
        if boundary:
            seed[iy, ix] = True  # (a neighbourhood could reach across a thin line)
        else:
            r = SEED_RADIUS
            seed[max(0, iy - r): iy + r + 1, max(0, ix - r): ix + r + 1] = True
        seed &= valid
        if not seed.any():
            continue
        if boundary or obj.get("contiguous", True):
            valid = ndi.binary_propagation(seed, mask=valid)
        if label == 0:
            result[valid] = 0
        elif spread == 1 or (not boundary and tol == 0):
            result[valid] = 255
        else:
            # Full opacity through spread*tolerance, falling off to the threshold.
            if boundary:
                strength = (diff[valid] - tol) / max(1, (255 - tol) * (1 - spread))
            else:
                strength = (tol + 1 - diff[valid]) / (tol + 1 - spread * tol)
            result[valid] = np.maximum(result[valid], np.minimum(255, np.rint(255 * strength)))
    return out
