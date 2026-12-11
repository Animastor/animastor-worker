# Run: python3 -m pytest -q tests/   or   python3 tests/test_facecheck.py   (no ComfyUI, no GPU)
# Needs numpy, Pillow and OpenCV (opencv-python-headless, as in requirements.txt). The YuNet
# model and 12 portraits / frames of IMAGE_REFERENCES spikes 1–2 (scaled to 384 px) are in
# tests/fixtures; the model is MIT (fixtures/face_detection_yunet.LICENSE).
import json
import os
import sys
import tempfile
import types

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
NODE_DIR = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures")
MODEL = os.path.join(FIX, "face_detection_yunet_2023mar.onnx")
sys.path.insert(0, NODE_DIR)

_OUT = tempfile.mkdtemp(prefix="animastor-iref-test-")
_MODELS = tempfile.mkdtemp(prefix="animastor-iref-models-")


def _get_save_image_path(prefix, out_dir, w=0, h=0):
    sub = os.path.dirname(prefix)
    full = os.path.join(out_dir, sub)
    os.makedirs(full, exist_ok=True)
    n = len([f for f in os.listdir(full) if f.endswith(".png")]) + 1
    return full, os.path.basename(prefix), n, sub, prefix


sys.modules["folder_paths"] = types.SimpleNamespace(
    models_dir=_MODELS, get_output_directory=lambda: _OUT, get_save_image_path=_get_save_image_path)

import facecheck as F  # noqa: E402
import png_meta  # noqa: E402
import nodes  # noqa: E402

# Expectations (ADR IMAGE_REFERENCES §5.3, owner decision 11.12.2026): close-up portraits of
# spike 2 (P2, face 39–56 %) → approved; full-figure portraits of spike 1 (P, 10–11 %) →
# retry_needed; frames: one small face / two faces / no face → retry_needed.
EXPECT = {
    "P2-yura-1": ("approved", []), "P2-yura-2": ("approved", []),
    "P2-svetlana-1": ("approved", []), "P2-svetlana-2": ("approved", []),
    "P-yura-1": ("retry_needed", ["face_too_small"]), "P-yura-2": ("retry_needed", ["face_too_small"]),
    "P-svetlana-1": ("retry_needed", ["face_too_small"]), "P-svetlana-2": ("retry_needed", ["face_too_small"]),
    "Q1": ("retry_needed", ["face_too_small"]), "Q2": ("retry_needed", ["face_too_small"]),
    "Q3": ("retry_needed", ["multiple_faces"]), "QN1": ("retry_needed", ["no_face"]),
}


def _img(name):
    return Image.open(os.path.join(FIX, name + ".jpg")).convert("RGB")


def test_fixture_model_is_the_pinned_one():
    assert os.path.getsize(MODEL) == 232589
    assert F._sha256(MODEL) == F.MODEL_SHA256


def test_fixtures_verdicts():
    for name, (verdict, problems) in EXPECT.items():
        chk = F.measure(_img(name), MODEL)
        v = F.candidate_verdict(chk)
        assert chk["error"] is None, (name, chk["error"])
        assert (v["verdict"], v["problems"]) == (verdict, problems), (name, chk["face_count"], chk["face_share"], v)


def test_fixture_shares_in_calibrated_ranges():
    for name in ("P2-yura-1", "P2-yura-2", "P2-svetlana-1", "P2-svetlana-2"):
        s = F.measure(_img(name), MODEL)["face_share"]
        assert 0.35 <= s <= 0.60, (name, s)
    for name in ("P-yura-1", "P-yura-2", "P-svetlana-1", "P-svetlana-2"):
        s = F.measure(_img(name), MODEL)["face_share"]
        assert 0.08 <= s <= 0.14, (name, s)


def test_share_does_not_depend_on_scale():
    big = _img("P2-svetlana-1").resize((768, 1024), Image.LANCZOS)
    a = F.measure(_img("P2-svetlana-1"), MODEL)["face_share"]
    b = F.measure(big, MODEL)["face_share"]
    assert abs(a - b) < 0.03, (a, b)


def _check(count, share, std=40.0, mean=120.0, error=None):
    return {"face_count": count, "face_share": share, "luma": {"mean": mean, "std": std}, "error": error}


def test_verdict_table():
    cv = F.candidate_verdict
    assert cv(_check(1, 0.45))["verdict"] == "approved"
    assert cv(_check(1, 0.30))["verdict"] == "approved"
    r = cv(_check(1, 0.25))
    assert (r["verdict"], r["warnings"], r["score"]) == ("review", ["face_share_review"], 25.0)
    assert cv(_check(1, 0.20))["verdict"] == "review"
    assert cv(_check(1, 0.19))["problems"] == ["face_too_small"]
    assert cv(_check(0, 0.0))["problems"] == ["no_face"]
    r = cv(_check(2, 0.4))
    assert (r["verdict"], r["problems"], r["score"]) == ("retry_needed", ["multiple_faces"], 0.0)
    assert cv(_check(None, None, error="FileNotFoundError: x"))["problems"] == ["no_check"]
    assert cv(_check(1, 0.45, std=1.0))["problems"] == ["blank"]
    assert cv(_check(1, 0.45, mean=2.0, std=10.0))["problems"] == ["blank"]
    assert cv(None)["problems"] == ["no_check"]
    # policy override, as the backend may tighten thresholds
    assert cv(_check(1, 0.45), {"share_approved_min": 0.5})["verdict"] == "review"


def test_verdict_is_better():
    a = F.candidate_verdict(_check(1, 0.45))
    b = F.candidate_verdict(_check(1, 0.50))
    r = F.candidate_verdict(_check(1, 0.25))
    x = F.candidate_verdict(_check(2, 0.5))
    assert F.verdict_is_better(b, a) and not F.verdict_is_better(a, b)
    assert F.verdict_is_better(r, x) and F.verdict_is_better(a, r)
    assert F.verdict_is_better(a, None) and not F.verdict_is_better(None, a)


def test_black_and_empty_frames():
    for arr in (np.zeros((256, 192, 3), np.uint8), np.full((256, 192, 3), 200, np.uint8)):
        chk = F.measure(Image.fromarray(arr), MODEL)
        assert chk["error"] is None and chk["face_count"] == 0
        assert F.candidate_verdict(chk)["problems"] == ["blank"]


def test_measure_never_raises_without_model():
    chk = F.measure(_img("P2-yura-1"), "/nonexistent/face.onnx")
    assert chk["error"].startswith("FileNotFoundError") and chk["face_count"] is None
    assert chk["luma"]["std"] > 10
    assert F.candidate_verdict(chk)["verdict"] == "retry_needed"


def test_png_meta_roundtrip_ascii():
    p = os.path.join(_OUT, "rt.png")
    meta = {"schema": F.SCHEMA, "note": "кириллица → ascii escape"}
    png_meta.save_png(Image.new("RGB", (8, 8)), p, meta)
    raw = open(p, "rb").read()
    assert png_meta.read_meta(raw) == meta
    assert b"\\u043a" in raw


def test_png_meta_bad_crc():
    p = os.path.join(_OUT, "crc.png")
    png_meta.save_png(Image.new("RGB", (8, 8)), p, {"a": 1})
    raw = bytearray(open(p, "rb").read())
    raw[40] ^= 0xFF
    try:
        png_meta.read_meta(bytes(raw))
    except ValueError:
        return
    raise AssertionError("bad CRC not detected")


def _batch(name):
    return (np.asarray(_img(name), np.float32) / 255.0)[None]


def test_node_saves_png_with_check():
    os.environ[F.MODEL_ENV] = MODEL
    try:
        r = nodes.SaveImageAnimastorReference().save(_batch("P2-yura-1"), "image_refs/yura/base")
    finally:
        os.environ.pop(F.MODEL_ENV, None)
    im = r["ui"]["images"][0]
    assert im["type"] == "output" and im["subfolder"] == "image_refs/yura" and im["filename"].endswith("_.png")
    meta = png_meta.read_meta(os.path.join(_OUT, im["subfolder"], im["filename"]))
    assert meta["schema"] == "animastor.image_ref.v2" and meta["node_version"] == nodes.NODE_VERSION
    assert (meta["width"], meta["height"]) == (288, 384) and meta["warnings"] == []
    assert meta["check"]["detector"]["model_sha256"] == F.MODEL_SHA256
    assert meta["check"]["face_count"] == 1 and meta["suggested"]["verdict"] == "approved"
    assert meta["suggested"] == F.candidate_verdict(meta["check"])
    json.dumps(meta)


def test_node_model_from_models_folder_and_missing():
    d = os.path.join(_MODELS, F.MODEL_DIR)
    os.makedirs(d, exist_ok=True)
    os.environ.pop(F.MODEL_ENV, None)
    batch = np.concatenate([_batch("Q3"), _batch("Q3")])
    r = nodes.SaveImageAnimastorReference().save(batch, "image_refs/x/base")
    meta = png_meta.read_meta(os.path.join(_OUT, r["ui"]["images"][0]["subfolder"], r["ui"]["images"][0]["filename"]))
    assert meta["check"]["error"].startswith("FileNotFoundError")
    assert meta["suggested"]["problems"] == ["no_check"]
    assert meta["warnings"] == ["batch of 2: only the first image is checked and saved"]
    import shutil
    shutil.copy(MODEL, os.path.join(d, F.MODEL_FILE))
    r = nodes.SaveImageAnimastorReference().save(batch, "image_refs/x/base")
    meta = png_meta.read_meta(os.path.join(_OUT, r["ui"]["images"][0]["subfolder"], r["ui"]["images"][0]["filename"]))
    assert meta["check"]["face_count"] == 2 and meta["suggested"]["problems"] == ["multiple_faces"]


def test_node_warns_on_foreign_model():
    p = os.path.join(_MODELS, "other.onnx")
    with open(MODEL, "rb") as src, open(p, "wb") as dst:
        dst.write(src.read())
        dst.write(b"\0")
    r = nodes.SaveImageAnimastorReference().save(_batch("QN1"), "image_refs/z/base", p)
    meta = png_meta.read_meta(os.path.join(_OUT, r["ui"]["images"][0]["subfolder"], r["ui"]["images"][0]["filename"]))
    assert any("is not the pinned" in w for w in meta["warnings"])


def test_init_mapping():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "animastor_image_ref", os.path.join(NODE_DIR, "__init__.py"), submodule_search_locations=[NODE_DIR])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["animastor_image_ref"] = mod
    spec.loader.exec_module(mod)
    assert list(mod.NODE_CLASS_MAPPINGS) == ["SaveImageAnimastorReference"]
    assert mod.NODE_CLASS_MAPPINGS["SaveImageAnimastorReference"].__name__.startswith("SaveImage")


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok", k)
