# Run: python3 -m pytest -q tests/   or   python3 -I tests/test_judge.py   (no ComfyUI, no GPU, no model)
import json
import os
import sys
import tempfile
import types

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
NODE_DIR = os.path.dirname(HERE)
sys.path.insert(0, NODE_DIR)

_OUT = tempfile.mkdtemp(prefix="animastor-iref-test-")
_MODELS = tempfile.mkdtemp(prefix="animastor-iref-models-")


def _get_save_image_path(prefix, out_dir, w=0, h=0):
    sub = os.path.dirname(prefix)
    full = os.path.join(out_dir, sub)
    os.makedirs(full, exist_ok=True)
    n = len([f for f in os.listdir(full) if f.endswith(".png")]) + 1
    return full, os.path.basename(prefix), n, sub, prefix


def _get_full_path(folder, name):
    p = os.path.join(_MODELS, "clip", name)
    return p if folder in ("text_encoders", "clip") and os.path.isfile(p) else None


sys.modules["folder_paths"] = types.SimpleNamespace(
    models_dir=_MODELS, get_output_directory=lambda: _OUT,
    get_save_image_path=_get_save_image_path, get_full_path=_get_full_path)

import judge as J  # noqa: E402
import png_meta  # noqa: E402
import nodes  # noqa: E402

YURA = ("Slim adult man with a narrow face, straight dark brown hair cut short, dark brown eyes and fair skin; "
        "a faint vertical crease between the brows.")
SVETLANA = ("Slim adult woman with an oval face, dark brown hair pulled back into a low bun, hazel eyes and fair "
            "skin; a small mole on the left cheek.")


class FakeJudge:
    def __init__(self, answer):
        self.answer = answer
        self.load_s = 1.5
        self.info = {"backend": "fake", "model": "fake.gguf"}
        self.calls = []

    def ask(self, png, prompt, schema):
        self.calls.append((png, prompt, schema))
        return self.answer(prompt, schema) if callable(self.answer) else self.answer


def all_ok_answer(prompt, schema):
    keys = schema["properties"]["items"]["items"]["properties"]["key"]["enum"]
    return json.dumps({"items": [{"key": k, "ok": True, "note": "fine"} for k in keys]})


def img(w=768, h=1024):
    return Image.fromarray((np.random.RandomState(0).rand(h, w, 3) * 255).astype("uint8"))


# ---------------------------------------------------------------- checklist

def test_appearance_clauses_yura():
    assert J.appearance_clauses(YURA) == [
        "Slim adult man with a narrow face", "straight dark brown hair cut short",
        "dark brown eyes and fair skin", "a faint vertical crease between the brows"]


def test_clauses_parentheses_dedupe_limit():
    got = J.appearance_clauses("red hair (long, wavy), Red Hair (long,  wavy); pale skin")
    assert got == ["red hair (long, wavy)", "pale skin"], got
    many = ", ".join(f"trait number {i}" for i in range(30))
    assert len(J.appearance_clauses(many)) == J.MAX_APPEARANCE_ITEMS
    assert J.appearance_clauses("") == [] and J.appearance_clauses(None) == []


def test_build_checklist_order_and_kinds():
    items = J.build_checklist(SVETLANA)
    kinds = [it["kind"] for it in items]
    assert kinds[:5] == ["frame"] * 5 and kinds[5:7] == ["core", "core"]
    assert [it["key"] for it in items[7:]] == ["a1", "a2", "a3", "a4"]
    assert items[-1]["question"] == 'The person matches: "a small mole on the left cheek".'


def test_checklist_from_json_validation():
    assert J.checklist_from_json("") is None
    items = J.checklist_from_json(json.dumps({"items": [{"key": "sex", "kind": "core", "question": "Q?"}]}))
    assert items == [{"key": "sex", "kind": "core", "question": "Q?"}]
    for bad in ({"items": []}, {"items": [{"key": "Bad Key", "question": "q"}]},
                {"items": [{"key": "a", "question": "q"}, {"key": "a", "question": "q"}]},
                {"items": [{"key": "a", "kind": "other", "question": "q"}]},
                {"items": [{"key": "a", "question": ""}]}):
        try:
            J.checklist_from_json(json.dumps(bad))
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_prompt_and_schema():
    items = J.build_checklist(YURA)
    p = J.build_prompt(YURA, items)
    assert "Description of the person: Slim adult man" in p and "- a4: The person matches" in p
    enum = J.response_schema(items)["properties"]["items"]["items"]["properties"]["key"]["enum"]
    assert enum == [it["key"] for it in items]


# ---------------------------------------------------------------- parsing

def test_parse_answer_plain_and_fenced():
    items = J.build_checklist(YURA)
    ans = {"items": [{"key": it["key"], "ok": True, "note": "ok"} for it in items]}
    for raw in (json.dumps(ans), "Sure!\n```json\n" + json.dumps(ans) + "\n```"):
        out, probs = J.parse_answer(raw, items)
        assert probs == [] and all(r["ok"] is True for r in out)


def test_parse_answer_alternate_shapes():
    items = J.build_checklist(YURA)
    keys = [it["key"] for it in items]
    # bare list (Qwen2.5-VL transformers backend often ignores the {"items": ...} wrapper)
    ans = [{"key": k, "ok": True, "note": "ok"} for k in keys]
    out, probs = J.parse_answer("```json\n" + json.dumps(ans) + "\n```", items)
    assert probs == [] and [r["key"] for r in out] == keys and all(r["ok"] is True for r in out)
    # flat {key: true|null} mapping (same backend, another common shape)
    ans2 = {k: (None if k in ("sex", "age") else True) for k in keys}
    out, probs = J.parse_answer(json.dumps(ans2), items)
    by = {r["key"]: r for r in out}
    assert probs == [] and by["sex"]["ok"] is None and by["a1"]["ok"] is True
    # wrapper with answers[] and per-key {ok, note}
    ans3 = {"answers": {k: {"ok": True, "note": "fine"} for k in keys}}
    out, probs = J.parse_answer(json.dumps(ans3), items)
    assert probs == [] and all(r["ok"] is True for r in out)


def test_parse_answer_missing_invalid_strings():
    items = J.build_checklist(YURA)
    ans = {"items": [{"key": "single_person", "ok": "yes", "note": "x"},
                     {"key": "face_visible", "ok": "maybe", "note": "x"},
                     {"key": "a1", "ok": None, "note": "build not visible"}]}
    out, probs = J.parse_answer(json.dumps(ans), items)
    by = {r["key"]: r for r in out}
    assert by["single_person"]["ok"] is True
    assert by["face_visible"]["ok"] is None and "invalid_ok:face_visible" in probs
    assert by["a1"]["ok"] is None and not by["a1"].get("missing")
    assert by["sex"].get("missing") and "missing:sex" in probs


def test_parse_answer_garbage():
    out, probs = J.parse_answer("I cannot help with that.", J.build_checklist(YURA))
    assert probs == ["judge_unparsed"] and all(r["ok"] is None for r in out)
    out, probs = J.parse_answer('{"items": [ {"key": "a1", "ok": tru', J.build_checklist(YURA))
    assert probs == ["judge_unparsed"]


# ---------------------------------------------------------------- verdict (policy 1)

def _result(overrides):
    items = J.build_checklist(YURA)
    out = [dict(it, ok=overrides.get(it["key"], True), note="") for it in items]
    return {"items": out, "problems": [], "error": None}


def test_verdict_table():
    assert J.suggest_verdict(_result({}))["verdict"] == "approved"
    assert J.suggest_verdict(_result({"a1": None}))["verdict"] == "approved"        # build not visible
    r = J.suggest_verdict(_result({"a4": False}))
    assert r["verdict"] == "review" and r["problems"] == ["appearance:a4"]
    assert J.suggest_verdict(_result({"a2": False, "a4": False}))["verdict"] == "retry"
    assert J.suggest_verdict(_result({"sex": False}))["verdict"] == "retry"
    assert J.suggest_verdict(_result({"head_and_shoulders": False}))["verdict"] == "retry"
    assert J.suggest_verdict(_result({"plain_background": None}))["verdict"] == "retry"
    assert J.suggest_verdict(_result({"a1": False, "a2": None}))["score"] == round(9 / 10, 3)


def test_verdict_no_judge():
    assert J.suggest_verdict({"items": [], "error": "x"})["problems"] == ["no_judge"]
    r = _result({})
    r["problems"] = ["judge_unparsed"]
    assert J.suggest_verdict(r)["verdict"] == "retry"
    assert J.suggest_verdict(None)["verdict"] == "retry"


# ---------------------------------------------------------------- image / files / backend choice

def test_prepare_image_downscale_only():
    im, png = J.prepare_image(img(768, 1024), 768)
    assert im.size == (576, 768) and png[:8] == png_meta.PNG_SIG
    im, _ = J.prepare_image(img(300, 400), 768)
    assert im.size == (300, 400)


def test_te_basename_and_find_mmproj():
    assert J.te_basename("Qwen2.5-VL-7B-Instruct-Q8_0.gguf") == "qwen2.5-vl-7b-instruct"
    assert J.te_basename("Qwen2.5-VL-7B-Instruct-q8_0.gguf") == "qwen2.5-vl-7b-instruct"
    d = tempfile.mkdtemp()
    te = os.path.join(d, "Qwen2.5-VL-7B-Instruct-Q8_0.gguf")
    open(te, "w").close()
    try:
        J.find_mmproj(te)
        raise AssertionError("no mmproj must raise")
    except FileNotFoundError:
        pass
    open(os.path.join(d, "mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf"), "w").close()
    open(os.path.join(d, "mmproj-other-model-f16.gguf"), "w").close()
    p, w = J.find_mmproj(te)
    assert os.path.basename(p) == "mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf" and w == []
    open(os.path.join(d, "Qwen2.5-VL-7B-Instruct-mmproj-bf16.gguf"), "w").close()
    p, w = J.find_mmproj(te)
    assert len(w) == 1 and "several mmproj" in w[0]
    p, w = J.find_mmproj(te, "mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf")
    assert p.endswith("mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf") and w == []


def test_resolve_backend():
    assert J.resolve_backend(None, {}) == ("llama_cpp", "default")
    assert J.resolve_backend("transformers", {}) == ("transformers", "node_input")
    assert J.resolve_backend("transformers", {J.BACKEND_ENV: "off"}) == ("off", "env")
    assert J.resolve_backend("llama_cpp", {J.BACKEND_ENV: "junk"}) == ("llama_cpp", "node_input")


# ---------------------------------------------------------------- judge_image

def test_judge_image_with_fake_backend():
    fake = FakeJudge(all_ok_answer)
    r = J.judge_image(img(), YURA, backend="llama_cpp", judge_factory=lambda b: (fake, False))
    assert r["error"] is None and r["problems"] == [] and r["model"] == "fake.gguf"
    assert r["timings"]["load_s"] == 1.5 and r["timings"]["cached"] is False and "infer_s" in r["timings"]
    assert r["judged_size"] == [576, 768] and len(r["prompt_sha256"]) == 64
    assert J.suggest_verdict(r)["verdict"] == "approved"
    r2 = J.judge_image(img(), YURA, backend="llama_cpp", judge_factory=lambda b: (fake, True))
    assert r2["timings"]["load_s"] == 0.0 and r2["timings"]["cached"] is True


def test_judge_image_never_raises():
    def boom(b):
        raise ImportError("No module named 'llama_cpp'")
    r = J.judge_image(img(), YURA, backend="llama_cpp", judge_factory=boom)
    assert r["error"].startswith("ImportError") and all(it.get("missing") for it in r["items"])
    assert J.suggest_verdict(r)["problems"] == ["no_judge"]
    assert J.judge_image(img(), YURA, backend="off")["error"] == "judge_off"


# ---------------------------------------------------------------- PNG tEXt

def test_png_meta_roundtrip_ascii():
    d = tempfile.mkdtemp()
    p = os.path.join(d, "a.png")
    meta = {"appearance": "Юра, родинка", "judge": {"items": [{"key": "a1", "ok": True}]}}
    png_meta.save_png(img(64, 96), p, meta)
    buf = open(p, "rb").read()
    types_ = [t for t, _ in png_meta.chunks(buf)]
    assert "tEXt" in types_ and "iTXt" not in types_ and "zTXt" not in types_
    assert png_meta.read_meta(p) == meta and png_meta.read_meta(buf) == meta
    raw = [d for t, d in png_meta.chunks(buf) if t == "tEXt"][0]
    assert all(b < 128 for b in raw)                                # ASCII only
    assert Image.open(p).size == (64, 96)


def test_png_meta_bad_crc():
    d = tempfile.mkdtemp()
    p = os.path.join(d, "a.png")
    png_meta.save_png(img(8, 8), p, {"x": 1})
    buf = bytearray(open(p, "rb").read())
    i = bytes(buf).find(b"tEXt") + 6
    buf[i] ^= 0xFF
    try:
        png_meta.chunks(bytes(buf))
        raise AssertionError("bad CRC must raise")
    except ValueError:
        pass


# ---------------------------------------------------------------- the ComfyUI node

def _node_te(with_mmproj=True):
    clip = os.path.join(_MODELS, "clip")
    os.makedirs(clip, exist_ok=True)
    for f in os.listdir(clip):
        os.remove(os.path.join(clip, f))
    open(os.path.join(clip, "Qwen2.5-VL-7B-Instruct-Q8_0.gguf"), "w").close()
    if with_mmproj:
        open(os.path.join(clip, "mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf"), "w").close()


def test_node_saves_png_with_judge():
    _node_te()
    fake = FakeJudge(all_ok_answer)
    orig = J.load_backend
    J.load_backend = lambda b, te, mm, hf: (fake, False)
    try:
        batch = np.random.RandomState(1).rand(1, 96, 64, 3).astype("float32")
        r = nodes.SaveImageAnimastorReference().save(batch, "image_refs/yura/base", YURA, "auto",
                                                     "Qwen2.5-VL-7B-Instruct-Q8_0.gguf", "auto")
    finally:
        J.load_backend = orig
    im = r["ui"]["images"][0]
    assert im["type"] == "output" and im["subfolder"] == "image_refs/yura" and im["filename"].endswith("_.png")
    meta = png_meta.read_meta(os.path.join(_OUT, im["subfolder"], im["filename"]))
    assert meta["schema"] == "animastor.image_ref.v1" and meta["node_version"] == nodes.NODE_VERSION
    assert (meta["width"], meta["height"]) == (64, 96) and meta["appearance"] == YURA
    assert meta["judge"]["error"] is None and J.suggest_verdict(meta["judge"])["verdict"] == "approved"
    assert meta["judge_source"] in ("default", "env")
    assert len(fake.calls) == 1


def test_node_missing_encoder_or_mmproj_still_saves():
    _node_te(with_mmproj=False)
    batch = np.zeros((2, 32, 32, 3), dtype="float32")
    os.environ.pop(J.BACKEND_ENV, None)
    r = nodes.SaveImageAnimastorReference().save(batch, "image_refs/x/base", YURA, "llama_cpp",
                                                 "Qwen2.5-VL-7B-Instruct-Q8_0.gguf", "auto")
    meta = png_meta.read_meta(os.path.join(_OUT, r["ui"]["images"][0]["subfolder"], r["ui"]["images"][0]["filename"]))
    assert "no mmproj" in meta["judge"]["error"] and meta["warnings"] == ["batch of 2: only the first image is judged and saved"]
    r = nodes.SaveImageAnimastorReference().save(batch[:1], "image_refs/x/base", YURA, "llama_cpp",
                                                 "absent.gguf", "auto")
    meta = png_meta.read_meta(os.path.join(_OUT, r["ui"]["images"][0]["subfolder"], r["ui"]["images"][0]["filename"]))
    assert meta["judge"]["error"] == "text encoder not found: absent.gguf"
    assert J.suggest_verdict(meta["judge"])["verdict"] == "retry"


def test_node_backend_checklist_json():
    _node_te()
    fake = FakeJudge(all_ok_answer)
    orig = J.load_backend
    J.load_backend = lambda b, te, mm, hf: (fake, False)
    try:
        cl = json.dumps({"items": [{"key": "sex", "kind": "core", "question": "Is it a man?"}]})
        r = nodes.SaveImageAnimastorReference().save(np.zeros((1, 16, 16, 3), "float32"), "image_refs/y/base",
                                                     YURA, "auto", "Qwen2.5-VL-7B-Instruct-Q8_0.gguf", "auto", cl)
    finally:
        J.load_backend = orig
    meta = png_meta.read_meta(os.path.join(_OUT, r["ui"]["images"][0]["subfolder"], r["ui"]["images"][0]["filename"]))
    assert [it["key"] for it in meta["judge"]["items"]] == ["sex"]
    assert "- sex: Is it a man?" in fake.calls[0][1]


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
