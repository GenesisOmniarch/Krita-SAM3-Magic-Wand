"""SAM 3.1 (Object Multiplex) engine using ``sam3.1_multiplex.pt``.

The official ``facebookresearch/sam3`` package is used through its public
``build_sam3_multiplex_video_predictor`` / ``handle_request`` API.  A still
image is treated as a one-frame video (``resource_path=[PIL.Image]``), which
the predictor detects as *image only* mode.

Two predictor sessions are kept per image because a text/exemplar
("concept") prompt resets the session it is sent to:

* ``interactive`` - SAM-style click/box prompts, one tracker object per
  selection object.
* ``concept``     - open vocabulary prompts that return every instance.

To offer a threshold ("sensitivity") control like a magic wand's, the raw
mask logits are needed rather than the binarised output. They are captured
with a thin wrapper around the tracker's ``add_new_points``; if that ever
fails (e.g. the internals change) the engine falls back to the binary masks
returned by the public API.
"""

from __future__ import annotations

import importlib.util
import inspect
from functools import wraps
import logging
import os
from typing import Any, Optional, Sequence

import numpy as np

from .base import ConceptPrompt, Engine, Instance, PointPrompt

log = logging.getLogger(__name__)

# Logit magnitude used when only a binary mask is available.
_BINARY_LOGIT = 8.0
# The tracker returns logits bilinearly upsampled from a ~288 px map to the
# full image size; keeping them at full size would cost ~100 MB per prompt for
# a 24 MP photo, so they are stored at most this large (lossless in practice).
MAX_LOGIT_SIDE = 1536
# The predictor drops sessions that are idle for longer than this; the plug-in
# keeps the model resident for the whole Krita session, so make it ~forever.
SESSION_EXPIRATION_SEC = 30 * 24 * 3600
# Object id used to warm up the image embedding (never a client object id).
_WARMUP_OBJ_ID = 2_000_000_000


def _adapt_init_state(model) -> None:
    """Sam3BasePredictor forwards a video-only flag even for still images.

    Some SAM 3.1 multiplex builds lack this keyword. Adapt only this engine's
    model, preserving native support and all errors raised inside init_state.
    """
    original = getattr(model, "init_state", None)
    if original is None:
        return
    try:
        params = inspect.signature(original).parameters
    except (ValueError, TypeError):
        return
    if "offload_state_to_cpu" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return

    @wraps(original)
    def init_state(*args, **kwargs):
        if kwargs.get("offload_state_to_cpu") is False:
            del kwargs["offload_state_to_cpu"]
        return original(*args, **kwargs)

    model.init_state = init_state


def _has_fa3() -> bool:
    return importlib.util.find_spec("flash_attn_interface") is not None


def find_default_checkpoint() -> Optional[str]:
    """Look for ``sam3.1_multiplex.pt`` in the usual places."""
    env = os.environ.get("SAM3_CHECKPOINT")
    if env:
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(os.getcwd(), "sam3.1_multiplex.pt"),
        os.path.join(os.getcwd(), "models", "sam3.1_multiplex.pt"),
        os.path.join(here, "..", "..", "models", "sam3.1_multiplex.pt"),
        os.path.join(here, "..", "..", "..", "models", "sam3.1_multiplex.pt"),
        os.path.expanduser("~/.cache/sam3-magic-wand/sam3.1_multiplex.pt"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return os.path.abspath(c)
    return None


class _Handle:
    def __init__(self, pil_image, height: int, width: int):
        self.pil = pil_image
        self.height = height
        self.width = width
        self.interactive_sid: Optional[str] = None
        self.concept_sid: Optional[str] = None
        self.live_obj_ids: set[int] = set()


class Sam31Engine(Engine):
    name = "sam3.1-multiplex"

    def __init__(
        self,
        checkpoint: Optional[str] = None,
        bpe_path: Optional[str] = None,
        max_objects: int = 64,
        use_fa3: Optional[bool] = None,
        compile: bool = False,
        concept_threshold: float = 0.3,
    ):
        import torch

        if not torch.cuda.is_available():
            raise RuntimeError(
                "SAM 3.1 (sam3.1_multiplex.pt) needs an NVIDIA GPU with CUDA. "
                "No CUDA device was found by PyTorch."
            )
        from sam3.model_builder import build_sam3_multiplex_video_predictor

        self._torch = torch
        if checkpoint is None:
            checkpoint = find_default_checkpoint()
        if checkpoint is None:
            log.warning(
                "sam3.1_multiplex.pt not found locally; trying to download it from "
                "Hugging Face (facebook/sam3.1, requires an accepted licence and `hf auth login`)."
            )
        elif not os.path.isfile(checkpoint):
            raise FileNotFoundError(f"checkpoint not found: {checkpoint}")
        if use_fa3 is None:
            use_fa3 = _has_fa3()
        log.info("loading SAM 3.1 multiplex from %s (fa3=%s)", checkpoint or "HF", use_fa3)

        self.predictor = build_sam3_multiplex_video_predictor(
            checkpoint_path=checkpoint,
            bpe_path=bpe_path,
            max_num_objects=max_objects,
            use_fa3=use_fa3,
            compile=compile,
            warm_up=False,
            async_loading_frames=False,
            session_expiration_sec=SESSION_EXPIRATION_SEC,
        )
        self.checkpoint = checkpoint
        self.device = f"cuda:{torch.cuda.current_device()} ({torch.cuda.get_device_name()})"
        model = self.predictor.model
        _adapt_init_state(model)
        # allow lower-confidence instances through; the client filters by score
        if hasattr(model, "image_only_det_thresh"):
            model.image_only_det_thresh = float(concept_threshold)
        self._captured: dict[int, Any] = {}
        self._install_logit_hook()

    # -- logits capture -------------------------------------------------------

    def _install_logit_hook(self) -> None:
        try:
            tracker_model = self.predictor.model.tracker.model
            original = tracker_model.add_new_points
        except AttributeError:
            log.warning("could not hook tracker.add_new_points; using binary masks")
            return
        captured = self._captured

        def add_new_points_hook(*args, **kwargs):
            result = original(*args, **kwargs)
            try:
                _frame, obj_ids, low_res, video_res = result
                obj_id = kwargs.get("obj_id", args[2] if len(args) > 2 else None)
                idx = list(obj_ids).index(obj_id)
                src = low_res if low_res is not None else video_res
                logits = src[idx].float().squeeze()
                if logits.dim() != 2:
                    raise ValueError(f"unexpected logits shape {tuple(src.shape)}")
                h, w = logits.shape
                s = min(1.0, MAX_LOGIT_SIDE / float(max(h, w)))
                if s < 1.0:
                    logits = self._torch.nn.functional.interpolate(
                        logits[None, None],
                        size=(max(1, round(h * s)), max(1, round(w * s))),
                        mode="bilinear",
                        align_corners=False,
                        antialias=True,
                    )[0, 0]
                captured[int(obj_id)] = logits.detach().cpu().numpy().astype(np.float32)
            except Exception as exc:  # never break the model call
                log.debug("logit capture failed: %s", exc)
            return result

        # instance attribute shadows the class method (nn.Module allows plain attrs)
        object.__setattr__(tracker_model, "add_new_points", add_new_points_hook)

    # -- helpers --------------------------------------------------------------

    def _request(self, **req):
        with self._torch.autocast(device_type="cuda", dtype=self._torch.bfloat16):
            return self.predictor.handle_request(request=req)

    def _start_session(self, handle: _Handle) -> str:
        return self._request(type="start_session", resource_path=[handle.pil])["session_id"]

    # -- Engine API -----------------------------------------------------------

    def open(self, rgb: np.ndarray) -> _Handle:
        from PIL import Image

        h, w = rgb.shape[:2]
        return _Handle(Image.fromarray(np.ascontiguousarray(rgb[..., :3])), h, w)

    def close(self, handle: _Handle) -> None:
        for sid in (handle.interactive_sid, handle.concept_sid):
            if sid:
                try:
                    self._request(type="close_session", session_id=sid)
                except Exception as exc:
                    log.debug("close_session failed: %s", exc)
        handle.interactive_sid = handle.concept_sid = None

    def prepare(self, handle: _Handle) -> None:
        """Run one throw-away click so that the image embedding is computed
        (and cached by the session) before the user's first real click."""
        try:
            prompt = PointPrompt(
                points=np.asarray([[handle.width / 2.0, handle.height / 2.0]], np.float32),
                labels=np.asarray([1], np.int32),
            )
            self.predict_points(handle, _WARMUP_OBJ_ID, prompt, False)
            self.remove_object(handle, _WARMUP_OBJ_ID)
        except Exception as exc:  # warm-up is only an optimisation
            log.debug("warm-up failed: %s", exc)

    def _session_request(self, handle: _Handle, which: str, **req):
        """``add_prompt`` on the image's interactive or concept session; the
        session is (re)started when missing or when the predictor lost it."""
        attr = "interactive_sid" if which == "interactive" else "concept_sid"
        for attempt in (0, 1):
            if getattr(handle, attr) is None:
                setattr(handle, attr, self._start_session(handle))
                if which == "interactive":
                    handle.live_obj_ids.clear()
            try:
                return self._request(session_id=getattr(handle, attr), **req)
            except Exception as exc:
                if attempt or "session" not in str(exc).lower():
                    raise
                log.warning("SAM session lost (%s); starting a new one", exc)
                setattr(handle, attr, None)

    def predict_points(self, handle: _Handle, obj_id: int, prompt: PointPrompt, refine: bool):
        torch = self._torch
        w, h = float(handle.width), float(handle.height)

        pts: list[list[float]] = []
        labels: list[int] = []
        if prompt.box is not None:
            # SAM convention: a box is two corner points labelled 2 (top-left) and 3
            x0, y0, x1, y1 = [float(v) for v in prompt.box]
            pts += [[min(x0, x1) / w, min(y0, y1) / h], [max(x0, x1) / w, max(y0, y1) / h]]
            labels += [2, 3]
        for (x, y), lab in zip(prompt.points.tolist(), prompt.labels.tolist()):
            pts.append([min(max(x / w, 0.0), 1.0), min(max(y / h, 0.0), 1.0)])
            labels.append(int(lab))

        self._captured.pop(obj_id, None)
        # the full prompt is sent every time (clear_old_points=True), so a
        # restarted session gives the same result
        resp = self._session_request(
            handle,
            "interactive",
            type="add_prompt",
            frame_index=0,
            points=torch.tensor(pts, dtype=torch.float32),
            point_labels=torch.tensor(labels, dtype=torch.int32),
            obj_id=int(obj_id),
            clear_old_points=True,
            rel_coordinates=True,
        )
        logits = self._captured.pop(obj_id, None)
        out = resp.get("outputs")
        if logits is None and out is None:
            # the predictor refuses new objects past max_num_objects and returns
            # no outputs at all; make that visible instead of an empty mask
            self._reset_interactive(handle)
            raise RuntimeError(
                "SAM 3.1 refused the object (object limit reached); the session was reset, try again"
            )
        handle.live_obj_ids.add(int(obj_id))
        if logits is not None:
            return logits
        # fallback: binary mask from the public output
        out = out or {}
        ids = list(np.asarray(out.get("out_obj_ids", [])).tolist())
        if obj_id in ids:
            m = np.asarray(out["out_binary_masks"][ids.index(obj_id)], dtype=bool)
            return np.where(m, _BINARY_LOGIT, -_BINARY_LOGIT).astype(np.float32)
        return np.full((handle.height, handle.width), -_BINARY_LOGIT, np.float32)

    def remove_object(self, handle: _Handle, obj_id: int) -> None:
        if handle.interactive_sid is None or obj_id not in handle.live_obj_ids:
            return
        handle.live_obj_ids.discard(obj_id)
        try:
            self._request(
                type="remove_object",
                session_id=handle.interactive_sid,
                frame_index=0,
                obj_id=int(obj_id),
                is_user_action=False,
            )
        except Exception as exc:
            log.warning("remove_object(%s) failed, restarting session: %s", obj_id, exc)
            self._reset_interactive(handle)

    def _reset_interactive(self, handle: _Handle) -> None:
        if handle.interactive_sid:
            try:
                self._request(type="close_session", session_id=handle.interactive_sid)
            except Exception:
                pass
        handle.interactive_sid = None
        handle.live_obj_ids.clear()

    def predict_concept(self, handle: _Handle, prompt: ConceptPrompt) -> Sequence[Instance]:
        torch = self._torch
        w, h = float(handle.width), float(handle.height)
        req: dict[str, Any] = dict(type="add_prompt", frame_index=0)
        text = (prompt.text or "").strip()
        if text:
            req["text"] = text
        if len(prompt.boxes):
            b = np.asarray(prompt.boxes, dtype=np.float32)
            x0 = np.clip(np.minimum(b[:, 0], b[:, 2]) / w, 0, 1)
            y0 = np.clip(np.minimum(b[:, 1], b[:, 3]) / h, 0, 1)
            x1 = np.clip(np.maximum(b[:, 0], b[:, 2]) / w, 0, 1)
            y1 = np.clip(np.maximum(b[:, 1], b[:, 3]) / h, 0, 1)
            xywh = np.stack([x0, y0, x1 - x0, y1 - y0], axis=1)
            req["bounding_boxes"] = torch.tensor(xywh, dtype=torch.float32)
            req["bounding_box_labels"] = torch.tensor(
                np.asarray(prompt.box_labels, dtype=np.int32), dtype=torch.int32
            )
        if "text" not in req and "bounding_boxes" not in req:
            return []
        out = self._session_request(handle, "concept", **req).get("outputs") or {}
        masks = np.asarray(out.get("out_binary_masks", np.zeros((0, 1, 1), bool)), dtype=bool)
        probs = np.asarray(out.get("out_probs", np.ones(len(masks))), dtype=np.float32)
        result = [Instance(mask=m, score=float(s)) for m, s in zip(masks, probs) if m.any()]
        result.sort(key=lambda i: -i.score)
        return result

    def info(self) -> dict:
        d = super().info()
        d["checkpoint"] = self.checkpoint
        return d
