import numpy as np
import pytest

from sam3_wand_server.engines.mock import MockEngine
from sam3_wand_server.protocol import decode_plane, image_id
from sam3_wand_server.service import NotFound, RequestError, Service


def scene():
    """Grey background, red square (left), blue square (right), small red square."""
    img = np.full((120, 200, 3), 128, np.uint8)
    img[20:80, 20:80] = (220, 40, 40)
    img[20:80, 120:180] = (40, 70, 220)
    img[95:110, 95:110] = (220, 40, 40)
    return img


@pytest.fixture
def svc():
    engine = MockEngine()
    s = Service(lambda: engine, max_images=2)
    s.wait_ready(5)
    s.engine = engine
    rgb = scene()
    iid = image_id(200, 120, 3, rgb.tobytes())
    s.add_image(iid, rgb)
    s.iid = iid
    yield s
    s.shutdown()


def compose(svc, objects, **kw):
    req = {"image_id": svc.iid, "objects": objects, "output": {"mode": "full"}, "post": {"antialias": False}}
    req.update(kw)
    res = svc.compose(req)
    return res, decode_plane(res["selection"]) >= 128


def test_health(svc):
    h = svc.health()
    assert h["status"] == "ok" and h["engine"] == "mock-colour-wand"


def test_click_selects_object(svc):
    res, m = compose(svc, [{"id": 1, "points": [[50, 50, 1]]}])
    assert m[50, 50] and not m[50, 150] and not m[5, 5]
    assert res["bbox"] == [20, 20, 80, 80]
    assert res["objects"][0]["area"] == 60 * 60


def test_add_subtract_intersect(svc):
    objs = [
        {"id": 1, "points": [[50, 50, 1]]},
        {"id": 2, "op": "add", "points": [[150, 50, 1]]},
    ]
    _, m = compose(svc, objs)
    assert m[50, 50] and m[50, 150]
    objs.append({"id": 3, "op": "subtract", "points": [[150, 50, 1]]})
    _, m = compose(svc, objs)
    assert m[50, 50] and not m[50, 150]
    objs = [{"id": 1, "points": [[50, 50, 1]]}, {"id": 4, "op": "intersect", "box": [0, 0, 50, 120], "points": []}]
    _, m = compose(svc, objs)
    # mock box prompt = colour region at the box centre (red square) clipped to the box
    assert m[50, 30] and not m[50, 60] and not m[5, 5]


def test_logit_cache_and_refine_vs_recreate(svc):
    e = svc.engine
    compose(svc, [{"id": 1, "points": [[50, 50, 1]]}])
    n = len([c for c in e.calls if c[0] == "points"])
    compose(svc, [{"id": 1, "points": [[50, 50, 1]], "threshold": 2.0}])  # slider change: cached
    assert len([c for c in e.calls if c[0] == "points"]) == n
    compose(svc, [{"id": 1, "points": [[50, 50, 1], [150, 50, 1]]}])  # append -> refine
    assert e.calls[-1] == ("points", e.calls[-1][1], 2, True)
    first_engine_id = e.calls[-1][1]
    compose(svc, [{"id": 1, "points": [[150, 50, 1]]}])  # not an append -> recreate
    assert ("remove", first_engine_id) in e.calls
    assert e.calls[-1][1] != first_engine_id and e.calls[-1][3] is False
    # undo to a known prompt is served from cache without touching the engine
    k = len(e.calls)
    _, m = compose(svc, [{"id": 1, "points": [[50, 50, 1], [150, 50, 1]]}])
    assert len(e.calls) == k and m[50, 50] and m[50, 150]


def test_negative_point_and_threshold(svc):
    _, m = compose(svc, [{"id": 1, "points": [[50, 50, 1], [150, 50, 1], [150, 50, 0]]}])
    assert m[50, 50] and not m[50, 150]
    # mock logits are signed distances: a high threshold erodes the object
    _, m2 = compose(svc, [{"id": 1, "points": [[50, 50, 1]], "threshold": 10}])
    assert m2[50, 50] and not m2[22, 50]


def test_stale_objects_removed_per_doc(svc):
    e = svc.engine
    compose(svc, [{"id": 1, "points": [[50, 50, 1]]}], doc="A")
    compose(svc, [{"id": 1, "points": [[150, 50, 1]]}], doc="B")
    ids = [c[1] for c in e.calls if c[0] == "points"]
    compose(svc, [], doc="A")
    assert ("remove", ids[0]) in e.calls and ("remove", ids[1]) not in e.calls
    compose(svc, [{"id": 7, "points": [[50, 50, 1]]}], doc="C", ephemeral=True)
    last = [c[1] for c in e.calls if c[0] == "points"][-1]
    assert ("remove", last) in e.calls


def test_concept_text_box_and_instance_toggle(svc):
    obj = {"id": 1, "type": "concept", "text": "red", "boxes": [], "min_score": 0.0}
    res, m = compose(svc, [obj])
    insts = res["objects"][0]["instances"]
    assert len(insts) == 2 and all(i["selected"] for i in insts)
    assert m[50, 50] and m[100, 100] and not m[50, 150]
    big = next(i["index"] for i in insts if i["bbox"] == [20, 20, 80, 80])
    res, m = compose(svc, [dict(obj, exclude=[big])])
    assert not m[50, 50] and m[100, 100]
    # min_score filters, include overrides
    res, m = compose(svc, [dict(obj, min_score=1.1, include=[big])])
    assert m[50, 50] and not m[100, 100]
    # exemplar box: blue square
    res, m = compose(svc, [{"id": 2, "type": "concept", "boxes": [[130, 30, 170, 70, 1]], "min_score": 0}])
    assert m[50, 150] and not m[50, 50]
    hits = svc.hittest({"image_id": svc.iid, "x": 100, "y": 100, "concept": {"text": "red", "boxes": []}})["hits"]
    assert len(hits) == 1 and hits[0]["index"] != big
    concept_calls = [c for c in svc.engine.calls if c[0] == "concept"]
    assert len(concept_calls) == 2  # cached per prompt


def test_preview_mode_planes(svc):
    res = svc.compose(
        {
            "image_id": svc.iid,
            "objects": [{"id": 1, "points": [[50, 50, 1]]}],
            "output": {"mode": "preview", "max_side": 100},
            "active_id": 1,
            "post": {"grow": 4},
        }
    )
    assert (res["width"], res["height"]) == (100, 60) and res["scale"] == 0.5
    for k in ("selection", "edge", "active"):
        assert res[k]["stride"] % 4 == 0
        assert decode_plane(res[k]).shape == (60, 100)
    edge = decode_plane(res["edge"])
    assert edge.max() == 255 and edge.sum() < decode_plane(res["selection"]).sum()
    # bbox in full-res coordinates, grown by ~4 px
    assert res["bbox"][0] in (15, 16, 17)


def test_errors(svc):
    with pytest.raises(NotFound):
        svc.compose({"image_id": "0" * 40, "objects": []})
    with pytest.raises(RequestError):
        svc.compose({"image_id": svc.iid, "objects": [{"id": 1, "op": "xor", "points": [[1, 1, 1]]}]})
    with pytest.raises(RequestError):
        svc.compose({"image_id": svc.iid, "objects": [{"points": [[1, 1, 1]]}]})
    with pytest.raises(RequestError):
        svc.compose({"image_id": svc.iid, "objects": [{"id": 1, "points": [[1, 1, 5]]}]})


def test_lru_eviction_closes(svc):
    for k in range(3):
        rgb = np.full((10, 10, 3), k, np.uint8)
        svc.add_image(image_id(10, 10, 3, rgb.tobytes()), rgb)
    assert not svc.has_image(svc.iid)


def test_engine_failure_reported():
    def boom():
        raise RuntimeError("no CUDA")

    s = Service(boom)
    s.wait_ready(5)
    h = s.health()
    assert h["status"] == "error" and "no CUDA" in h["error"]
    with pytest.raises(RuntimeError):
        s.compose({"image_id": "x"})
    s.shutdown()
