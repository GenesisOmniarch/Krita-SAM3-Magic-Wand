"""Glue test for the SAM 3.1 engine without a GPU.

``torch`` and ``sam3.model_builder`` are replaced by small fakes that mimic the
parts of the official API the engine uses (``handle_request`` and the
tracker's ``add_new_points`` return value).  This checks request formats,
coordinate normalisation, the logit capture hook and the fallbacks.
"""

import contextlib
import sys
import types

import numpy as np
import pytest


class FakeTensor:
    def __init__(self, a):
        self.a = np.asarray(a)

    shape = property(lambda self: self.a.shape)

    def float(self):
        return FakeTensor(self.a.astype(np.float32))

    def squeeze(self):
        return FakeTensor(self.a.squeeze())

    def dim(self):
        return self.a.ndim

    def detach(self):
        return self

    def cpu(self):
        return self

    def numpy(self):
        return self.a

    def __getitem__(self, k):
        return FakeTensor(self.a[k])

    def tolist(self):
        return self.a.tolist()


def make_fake_torch():
    torch = types.ModuleType("torch")
    torch.float32, torch.int32, torch.bfloat16 = "float32", "int32", "bfloat16"
    torch.tensor = lambda data, dtype=None: FakeTensor(np.asarray(data, dtype=np.float32 if dtype == "float32" else np.int32))
    torch.autocast = lambda **kw: contextlib.nullcontext()
    torch.cuda = types.SimpleNamespace(is_available=lambda: True, current_device=lambda: 0, get_device_name=lambda: "FakeGPU")

    def interpolate(x, size, **kw):
        a = x.a
        h, w = a.shape[-2:]
        yi = (np.arange(size[0]) * h // size[0]).astype(int)
        xi = (np.arange(size[1]) * w // size[1]).astype(int)
        return FakeTensor(a[..., yi[:, None], xi[None, :]])

    torch.nn = types.SimpleNamespace(functional=types.SimpleNamespace(interpolate=interpolate))
    return torch


class FakeTrackerModel:
    def __init__(self, owner):
        self.owner = owner

    def add_new_points(self, inference_state, frame_idx, obj_id, points, labels, clear_old_points, rel_coordinates=True, use_prev_mem_frame=False):
        H, W = self.owner.hw
        ys, xs = np.mgrid[0:H, 0:W]
        # logits: positive inside a disc around the first positive point
        pts = points.a
        lab = labels.a
        first = pts[lab == 1][0] if (lab == 1).any() else pts[0]
        cx, cy = first[0] * W, first[1] * H
        logits = 5.0 - np.hypot(xs - cx, ys - cy) / 2.0
        video = FakeTensor(logits[None, None].astype(np.float32))
        return frame_idx, [obj_id], None, video


class FakePredictor:
    def __init__(self, hw=(40, 60), break_hook=False):
        self.hw = hw
        self.requests = []
        self.model = types.SimpleNamespace(
            tracker=types.SimpleNamespace(model=FakeTrackerModel(self)), image_only_det_thresh=0.5
        )
        self.model.init_state = self.init_state
        self.break_hook = break_hook
        self._n = 0

    def init_state(self, resource_path, offload_video_to_cpu=False, async_loading_frames=False):
        assert not offload_video_to_cpu and not async_loading_frames
        self.resource = resource_path

    def handle_request(self, request):
        self.requests.append(request)
        t = request["type"]
        if t == "start_session":
            assert isinstance(request["resource_path"], list) and len(request["resource_path"]) == 1
            # Sam3BasePredictor forwards this even when omitted by the caller.
            self.model.init_state(resource_path=request["resource_path"], offload_state_to_cpu=False,
                                  offload_video_to_cpu=False, async_loading_frames=False)
            self._n += 1
            return {"session_id": f"s{self._n}"}
        if t == "add_prompt" and request.get("points") is not None:
            obj_id = request["obj_id"]
            tm = self.model.tracker.model
            if self.break_hook:  # emulate internals the hook cannot read
                _f, ids, _l, video = FakeTrackerModel.add_new_points(
                    tm, None, 0, obj_id, request["points"], request["point_labels"], True
                )
            else:
                _f, ids, _l, video = tm.add_new_points(
                    inference_state=None,
                    frame_idx=0,
                    obj_id=obj_id,
                    points=request["points"],
                    labels=request["point_labels"],
                    clear_old_points=True,
                )
            m = video.a[0, 0] > 0
            return {"frame_index": 0, "outputs": {"out_obj_ids": np.array([obj_id]), "out_binary_masks": m[None]}}
        if t == "add_prompt":
            H, W = self.hw
            m1 = np.zeros((H, W), bool)
            m1[:10, :10] = True
            m2 = np.zeros((H, W), bool)
            m2[20:, 30:] = True
            return {"frame_index": 0, "outputs": {"out_binary_masks": np.stack([m1, m2]), "out_probs": np.array([0.4, 0.9])}}
        return {"is_success": True}


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", make_fake_torch())
    created = {}

    def build(**kw):
        created["kwargs"] = kw
        created["pred"] = FakePredictor()
        return created["pred"]

    mb = types.ModuleType("sam3.model_builder")
    mb.build_sam3_multiplex_video_predictor = build
    monkeypatch.setitem(sys.modules, "sam3", types.ModuleType("sam3"))
    monkeypatch.setitem(sys.modules, "sam3.model_builder", mb)
    import importlib

    import sam3_wand_engine.engines.sam31 as mod

    importlib.reload(mod)
    eng = mod.Sam31Engine(checkpoint=None, use_fa3=False, concept_threshold=0.25)
    eng._created = created
    return eng


def test_builder_args_and_threshold(engine):
    kw = engine._created["kwargs"]
    assert kw["checkpoint_path"] is None and kw["use_fa3"] is False and kw["async_loading_frames"] is False
    assert engine._created["pred"].model.image_only_det_thresh == 0.25


def test_points_box_normalisation_and_logit_capture(engine):
    from sam3_wand_engine.engines.base import PointPrompt

    rgb = np.zeros((40, 60, 3), np.uint8)
    h = engine.open(rgb)
    prompt = PointPrompt(
        points=np.array([[30, 20], [59, 39]], np.float32),
        labels=np.array([1, 0], np.int32),
        box=np.array([50, 30, 10, 5], np.float32),  # reversed corners are normalised
    )
    logits = engine.predict_points(h, 7, prompt, refine=False)
    req = engine._created["pred"].requests[-1]
    assert req["obj_id"] == 7 and req["rel_coordinates"] is True and req["clear_old_points"] is True
    pts = req["points"].a
    np.testing.assert_allclose(pts[0], [10 / 60, 5 / 40])
    np.testing.assert_allclose(pts[1], [50 / 60, 30 / 40])
    np.testing.assert_allclose(pts[2], [0.5, 0.5])
    assert req["point_labels"].a.tolist() == [2, 3, 1, 0]
    # captured real logits (not the +-8 binary fallback)
    assert logits.shape == (40, 60) and logits.max() > 4.9 and logits.min() < -8.5
    engine.remove_object(h, 7)
    assert engine._created["pred"].requests[-1]["type"] == "remove_object"
    engine.close(h)
    assert engine._created["pred"].requests[-1]["type"] == "close_session"


def test_large_logits_are_downsampled(engine, monkeypatch):
    import sam3_wand_engine.engines.sam31 as mod
    from sam3_wand_engine.engines.base import PointPrompt

    monkeypatch.setattr(mod, "MAX_LOGIT_SIDE", 30)
    engine._created["pred"].hw = (40, 60)
    h = engine.open(np.zeros((40, 60, 3), np.uint8))
    out = engine.predict_points(h, 1, PointPrompt(np.array([[30, 20]], np.float32), np.array([1], np.int32)), False)
    assert out.shape == (20, 30)


def test_binary_fallback_when_hook_cannot_capture(engine):
    from sam3_wand_engine.engines.base import PointPrompt

    engine._created["pred"].break_hook = True
    h = engine.open(np.zeros((40, 60, 3), np.uint8))
    out = engine.predict_points(h, 3, PointPrompt(np.array([[30, 20]], np.float32), np.array([1], np.int32)), False)
    assert set(np.unique(out)) == {-8.0, 8.0}


def test_concept_request_format_and_sorting(engine):
    from sam3_wand_engine.engines.base import ConceptPrompt

    h = engine.open(np.zeros((40, 60, 3), np.uint8))
    insts = engine.predict_concept(
        h, ConceptPrompt(text=" dog ", boxes=np.array([[6, 4, 30, 20]], np.float32), box_labels=np.array([1], np.int32))
    )
    req = engine._created["pred"].requests[-1]
    assert req["text"] == "dog"
    np.testing.assert_allclose(req["bounding_boxes"].a, [[0.1, 0.1, 0.4, 0.4]], atol=1e-6)
    assert req["bounding_box_labels"].a.tolist() == [1]
    assert [round(i.score, 2) for i in insts] == [0.9, 0.4]
    # concept and interactive prompts use separate sessions
    assert h.concept_sid and h.interactive_sid is None


def test_lost_session_is_restarted(engine):
    from sam3_wand_engine.engines.base import PointPrompt

    pred = engine._created["pred"]
    h = engine.open(np.zeros((40, 60, 3), np.uint8))
    prompt = PointPrompt(np.array([[30, 20]], np.float32), np.array([1], np.int32))
    engine.predict_points(h, 1, prompt, False)
    old_sid = h.interactive_sid
    original = pred.handle_request

    def expiring(request):
        if request.get("session_id") == old_sid:
            raise RuntimeError(f"Cannot find session {old_sid}; it might have expired")
        return original(request)

    pred.handle_request = expiring
    out = engine.predict_points(h, 1, prompt, False)
    assert out.shape == (40, 60) and h.interactive_sid != old_sid
    assert engine._created["kwargs"]["session_expiration_sec"] >= 24 * 3600


def test_prepare_warms_up_and_cleans_up(engine):
    pred = engine._created["pred"]
    h = engine.open(np.zeros((40, 60, 3), np.uint8))
    engine.prepare(h)
    types_ = [r["type"] for r in pred.requests]
    assert types_[-3:] == ["start_session", "add_prompt", "remove_object"]
    assert not h.live_obj_ids


def test_object_limit_is_reported_not_silent(engine):
    """At max_num_objects the multiplex predictor returns ``outputs=None``
    without calling the tracker; that must surface as an error."""
    from sam3_wand_engine.engines.base import PointPrompt

    pred = engine._created["pred"]
    real = pred.handle_request

    def refusing(request):
        if request["type"] == "add_prompt" and request.get("points") is not None:
            pred.requests.append(request)
            return {"frame_index": 0, "outputs": None}
        return real(request)

    pred.handle_request = refusing
    h = engine.open(np.zeros((40, 60, 3), np.uint8))
    with pytest.raises(RuntimeError, match="object limit"):
        engine.predict_points(h, 5, PointPrompt(np.array([[30, 20]], np.float32), np.array([1], np.int32)), False)
    assert 5 not in h.live_obj_ids and h.interactive_sid is None
    pred.handle_request = real
    out = engine.predict_points(h, 5, PointPrompt(np.array([[30, 20]], np.float32), np.array([1], np.int32)), False)
    assert out.max() > 0


def test_offload_compatibility_is_instance_local(engine):
    from sam3_wand_engine.engines.sam31 import _adapt_init_state

    handle = engine.open(np.zeros((40, 60, 3), np.uint8))
    engine.prepare(handle)
    assert handle.interactive_sid and engine.predictor.resource == [handle.pil]
    with pytest.raises(TypeError, match="offload_state_to_cpu"):
        engine.predictor.model.init_state([], offload_state_to_cpu=True)
    for fn in (lambda offload_state_to_cpu: offload_state_to_cpu, lambda **kw: kw):
        model = types.SimpleNamespace(init_state=fn)
        _adapt_init_state(model)
        assert model.init_state is fn
