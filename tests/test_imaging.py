import numpy as np
import pytest

from sam3_wand_engine.imaging import (
    PostParams,
    bbox_of,
    edge_of,
    fill_holes,
    fit_size,
    grow_shrink,
    postprocess,
    remove_islands,
    resize_area,
    resize_bilinear,
    resize_nearest,
)


def test_resize_bilinear_matches_torch_semantics():
    torch = pytest.importorskip("torch")
    src = np.random.RandomState(0).randn(7, 9).astype(np.float32)
    ours = resize_bilinear(src, 23, 31)
    ref = torch.nn.functional.interpolate(
        torch.from_numpy(src)[None, None], size=(23, 31), mode="bilinear", align_corners=False
    )[0, 0].numpy()
    np.testing.assert_allclose(ours, ref, atol=1e-5)


def test_resize_bilinear_constant_and_identity():
    src = np.full((4, 5), 3.0, np.float32)
    assert np.allclose(resize_bilinear(src, 40, 17), 3.0)
    x = np.arange(20, dtype=np.float32).reshape(4, 5)
    assert np.array_equal(resize_bilinear(x, 4, 5), x)


def test_resize_bilinear_hand_computed():
    # 1x2 -> 1x4 with align_corners=False: positions -0.25, 0.25, 0.75, 1.25
    src = np.array([[0.0, 4.0]], np.float32)
    out = resize_bilinear(src, 1, 4)
    np.testing.assert_allclose(out, [[0.0, 1.0, 3.0, 4.0]])


def test_resize_nearest_and_area():
    m = np.zeros((10, 10), bool)
    m[:5] = True
    small = resize_nearest(m, 2, 2)
    assert small.tolist() == [[True, True], [False, False]]
    rgb = np.zeros((4, 4, 3), np.uint8)
    rgb[:, :2] = 200
    a = resize_area(rgb, 2, 2)
    assert a.shape == (2, 2, 3)
    assert a[0, 0, 0] == 200 and a[0, 1, 0] == 0
    a2 = resize_area(rgb, 1, 1)
    assert a2[0, 0, 0] == 100


def test_fit_size():
    assert fit_size(100, 200, None) == (100, 200, 1.0)
    h, w, s = fit_size(1000, 2000, 500)
    assert (h, w) == (250, 500) and s == 0.25
    assert fit_size(10, 10, 500)[2] == 1.0


def ring():
    m = np.zeros((50, 50), bool)
    m[10:40, 10:40] = True
    m[20:30, 20:30] = False  # 100 px hole
    m[2:4, 45:47] = True  # 4 px island
    return m


def test_fill_holes_by_area():
    m = ring()
    assert fill_holes(m, 50).sum() == m.sum()  # hole too big
    assert fill_holes(m, 100).sum() == m.sum() + 100
    assert fill_holes(m, -1)[25, 25]


def test_remove_islands_keeps_largest():
    m = ring()
    out = remove_islands(m, 10)
    assert not out[3, 46] and out[15, 15]
    only_small = np.zeros((10, 10), bool)
    only_small[1, 1] = True
    assert remove_islands(only_small, 5).sum() == 1  # never removes everything


def test_grow_shrink():
    m = np.zeros((41, 41), bool)
    m[20, 20] = True
    grown = grow_shrink(m, 5)
    assert grown[20, 25] and not grown[20, 26] and grown[20 + 3, 20 + 4]
    assert grow_shrink(grown, -3).sum() < grown.sum()
    assert grow_shrink(m, 0) is m


def test_postprocess_defaults_binary_inside_soft_edge():
    m = np.zeros((40, 40), bool)
    m[10:30, 10:30] = True
    a = postprocess(m, PostParams())
    assert a.dtype == np.uint8
    assert a[20, 20] == 255 and a[0, 0] == 0
    edge_vals = a[10, 15], a[9, 15]
    assert 0 < edge_vals[0] < 255 or 0 < edge_vals[1] < 255  # antialiased edge
    hard = postprocess(m, PostParams(antialias=False))
    assert set(np.unique(hard)) == {0, 255}


def test_postprocess_feather_scale_and_edge_refine():
    m = np.zeros((60, 60), bool)
    m[20:40, 20:40] = True
    f = postprocess(m, PostParams(feather=10, antialias=False))
    assert 0 < f[20, 15] < 128 and f[30, 30] > 200
    # same parameter at half scale has half the effect in pixels
    g = postprocess(m, PostParams(grow=4, antialias=False), scale=0.5)
    assert g.astype(bool).sum() > m.sum()
    rgb = np.zeros((60, 60, 3), np.uint8)
    rgb[18:42, 18:42] = 255  # object edge in the image is 2 px outside the mask
    r = postprocess(m, PostParams(edge_refine=4), guide_rgb=rgb)
    assert r[30, 30] > 200 and r[5, 5] == 0
    assert r[30, 19] > 20  # guided filter pulls the mask towards the image edge


def test_edge_and_bbox():
    m = np.zeros((10, 10), bool)
    m[2:6, 3:8] = True
    e = edge_of(m)
    assert e[2, 3] and not e[3, 4]
    assert bbox_of(m) == [3, 2, 8, 6]
    assert bbox_of(np.zeros((3, 3), bool)) is None


def test_params_from_dict():
    p = PostParams.from_dict({"grow": "3", "antialias": False, "feather": None})
    assert p.grow == 3.0 and p.antialias is False and p.feather == 0.0


def test_stop_growth_at_dark_lines():
    rgb = np.full((30, 30, 3), 255, np.uint8)
    rgb[:, 15] = 20
    seed = np.zeros((30, 30), bool)
    seed[15, 12] = True
    p = PostParams.from_dict({"antialias": False, "grow": 8, "dark_stop": 32})
    a = postprocess(seed, p, guide_rgb=rgb)
    assert a[15, 14] and not a[:, 15:].any()
    p.dark_stop = 0
    assert postprocess(seed, p, guide_rgb=rgb)[15, 18]


@pytest.mark.parametrize("gap", [1, 2, 3])
def test_boundary_gap_does_not_leak_or_thicken_lines(gap):
    from sam3_wand_engine.imaging import color_selection

    rgb = np.full((20, 20, 3), 255, np.uint8)
    rgb[10] = 0
    rgb[10, 8:8 + gap] = 255
    obj = {"type": "boundary", "points": [[5, 5, 1]], "gap": gap - 1}
    assert color_selection(rgb, obj, 20, 20)[14, 5]
    obj["gap"] = gap
    m = color_selection(rgb, obj, 20, 20)
    assert m[:10].all() and not m[10:].any()


def test_spread_in_boundary_mode_and_gap_in_color_mode():
    from sam3_wand_engine.imaging import color_selection

    rgb = np.full((20, 20, 3), 255, np.uint8)
    rgb[10] = 0
    rgb[10, 8] = 255
    rgb[2, 3] = 120
    obj = {"type": "color", "points": [[5, 5, 1]], "gap": 1}
    assert not color_selection(rgb, obj, 20, 20)[14, 5]
    obj.update(type="boundary", spread=0)
    a = color_selection(rgb, obj, 20, 20)
    assert 0 < a[2, 3] < a[5, 5] == 255


def test_colour_wand_does_not_depend_on_one_odd_pixel():
    # a textured area: the colour under the pointer is taken from around it,
    # so a single off-colour pixel does not select (almost) nothing
    from sam3_wand_engine.imaging import color_selection

    rng = np.random.default_rng(1)
    a = np.zeros((200, 300, 3)) + (170, 130, 90)
    a[:, 200:] = (90, 120, 170)
    rgb = np.clip(a + rng.normal(0, 8, a.shape), 0, 255).astype(np.uint8)
    rgb[100, 100] = (230, 190, 150)  # an odd pixel right under the pointer
    covered = []
    for x in range(97, 104):
        obj = {"type": "color", "points": [[x, 100, 1]], "tolerance": 20, "spread": 100, "contiguous": True}
        m = color_selection(rgb, obj, 300, 200) > 0
        assert not m[:, 200:].any()  # not the other colour
        covered.append(m[:, :200].mean())
    assert min(covered) > 0.9, covered
