"""Image capture and change detection helpers (with the fake Krita)."""

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PyQt5.QtWidgets")

import fake_krita  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def app():
    a = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])
    fake_krita.install()
    yield a


def picture(h, w):
    ys, xs = np.mgrid[0:h, 0:w]
    img = np.zeros((h, w, 4), np.uint8)
    img[..., 0] = (xs * 255 // max(1, w - 1)).astype(np.uint8)
    img[..., 1] = (ys * 255 // max(1, h - 1)).astype(np.uint8)
    img[..., 2] = ((xs // 37 + ys // 23) % 2 * 200).astype(np.uint8)
    img[..., 3] = 255
    return img


def as_rgba(params, data):
    return np.frombuffer(data, np.uint8).reshape(params["height"], params["width"], 4)


def test_strip_downscale_matches_whole_image(monkeypatch):
    from sam3_magic_wand import kritaglue as kg
    from sam3_magic_wand.qt_compat import QImage, Qt

    img = picture(1000, 700)
    doc = fake_krita.Document(img)
    calls = []
    real = doc.projection

    def projection(x, y, w, h):
        calls.append(h)
        return real(x, y, w, h)

    doc.projection = projection
    monkeypatch.setattr(kg, "STRIP_ROWS", 128)
    params, data = kg.capture_image(doc, True, 300)
    assert (params["width"], params["height"], params["full_width"], params["full_height"]) == (210, 300, 700, 1000)
    assert len(data) == 210 * 300 * 4
    assert max(calls) <= 128 + 4 and len(calls) > 5  # read in strips, never the whole image
    whole = real(0, 0, 700, 1000).scaled(210, 300, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    ref = as_rgba(params, kg._rgba_bytes(whole.convertToFormat(QImage.Format.Format_RGBA8888)))
    got = as_rgba(params, data)
    diff = np.abs(got.astype(int) - ref.astype(int))
    assert diff.mean() < 2.0 and np.percentile(diff, 99) < 40


def test_layer_mode_large_rgba_and_gray(monkeypatch):
    from sam3_magic_wand import kritaglue as kg

    img = picture(400, 600)
    doc = fake_krita.Document(img)
    params, data = kg.capture_image(doc, False, 200)
    assert (params["width"], params["height"]) == (200, 133)
    got = as_rgba(params, data)
    assert abs(int(got[66, 0, 0]) - 0) < 10 and abs(int(got[66, 199, 0]) - 255) < 10  # red ramp kept (BGRA decoded)

    # a large grayscale layer stays the layer (it used to fall back to the merged image)
    gray = np.zeros((400, 600, 2), np.uint8)
    gray[..., 0] = 77
    gray[..., 1] = 255

    class GrayNode(fake_krita.Node):
        def colorModel(self):
            return "GRAYA"

        def projectionPixelData(self, x, y, w, h):
            return fake_krita.QtCore.QByteArray(gray[y : y + h, x : x + w].tobytes())

    doc.layer = GrayNode(doc, None)
    params, data = kg.capture_image(doc, False, 200)
    got = as_rgba(params, data)
    assert np.all(np.abs(got[..., :3].astype(int) - 77) <= 1)
    params, data = kg.capture_image(doc, False, 1000)  # small: raw gray+alpha
    assert params["channels"] == 2 and len(data) == 400 * 600 * 2


def test_signature_detects_edits_and_falls_back_when_slow(monkeypatch):
    from sam3_magic_wand import kritaglue as kg

    img = picture(300, 300)
    doc = fake_krita.Document(img)
    s1 = kg.image_signature(doc, True)
    assert kg.image_signature(doc, True) == s1
    doc.rgba[100:200, 100:200, :3] = 0
    s2 = kg.image_signature(doc, True)
    assert s2 != s1
    # a slow full thumbnail switches the document to Krita's cached layer thumbnails
    monkeypatch.setattr(kg, "SIGNATURE_BUDGET_S", -1.0)
    kg.image_signature(doc, True)
    assert kg.doc_key(doc) in kg._slow_signature_docs
    used = []
    doc.root.thumbnail = lambda w, h: used.append((w, h)) or doc.thumbnail(w, h)
    s3 = kg.image_signature(doc, True)
    assert used == [(256, 256)]
    doc.rgba[0:150, 0:150, :3] = 255
    assert kg.image_signature(doc, True) != s3
    kg._slow_signature_docs.discard(kg.doc_key(doc))
