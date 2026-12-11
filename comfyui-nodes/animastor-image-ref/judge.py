# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Animastor
"""VLM judge of an image-reference candidate (portrait) — no ComfyUI imports here.

Normative description: animastor-docs architecture/IMAGE_REFERENCES.md §5.3.

The judge answers a CHECKLIST about one portrait:
  frame items      — the picture is a usable reference (one person, face visible,
                     head-and-shoulders, plain background, no text);
  core items       — apparent sex and age match the description;
  appearance items — one per clause of look.appearance (split on ';' and ',').
Each answer: ok = true | false | null (null = cannot be judged from this image,
e.g. body build on a head-and-shoulders portrait).

The node does NOT decide approved/review/retry: the backend does
(imageCandidateVerdict, ADR §5.3). `suggest_verdict` below is the reference
implementation of policy 1 used by tests and the stage-0 run, so both sides
can be compared on the same data.

Backends (chosen by the stage-0 measurement, ADR §9):
  llama_cpp     — llama-cpp-python + the GGUF text encoder the image profile already
                  has (Qwen2.5-VL-7B-Instruct-Q8_0.gguf) + its mmproj; no extra weights;
  transformers  — Qwen2_5_VLForConditionalGeneration from a HF folder (≈16.6 GB bf16).
The backend model is loaded once per process and reused (like faster-whisper in
animastor-voice-ref), unless ANIMASTOR_JUDGE_KEEP=0.

CLI (stage-0 run, outside ComfyUI):
  python3 -I judge.py --backend llama_cpp --te <gguf> [--mmproj <gguf>] \
      --appearance "<text>" [--id ID] IMAGE.png [IMAGE2.png ...]   → one JSON line per image
"""

import base64
import io
import json
import os
import re
import threading
import time

SCHEMA = "animastor.image_ref.v1"
CHECKLIST_VERSION = 1
VERDICT_POLICY = 1

MAX_APPEARANCE_ITEMS = 12
MAX_ITEM_CHARS = 200
MAX_NOTE_CHARS = 160
MAX_RAW_CHARS = 4000

FRAME_ITEMS = (
    ("single_person", "Exactly one person is visible in the image."),
    ("face_visible", "The person's face is clearly visible (frontal or three-quarter view) and not cut off."),
    ("head_and_shoulders", "It is a close-up portrait: head and shoulders only, the face takes a large part of the frame."),
    ("plain_background", "The background is plain and neutral, without a scene, room or objects."),
    ("no_text", "There is no text, caption, watermark or logo in the image."),
)
CORE_ITEMS = (
    ("sex", "The person's apparent sex matches the description."),
    ("age", "The person's apparent age matches the description."),
)

SYSTEM_PROMPT = (
    "You are a strict visual inspector. You check whether a portrait matches statements. "
    "Judge only what is visible. Answer with JSON only."
)

BACKENDS = ("llama_cpp", "transformers")
BACKEND_ENV = "ANIMASTOR_JUDGE_BACKEND"          # llama_cpp | transformers | off
HF_DIR_ENV = "ANIMASTOR_JUDGE_HF_DIR"            # transformers: model folder
GPU_LAYERS_ENV = "ANIMASTOR_JUDGE_GPU_LAYERS"    # llama_cpp: -1 = all on the GPU
MAX_SIDE_ENV = "ANIMASTOR_JUDGE_MAX_SIDE"        # longer side of the image sent to the VLM
KEEP_ENV = "ANIMASTOR_JUDGE_KEEP"                # 1 = keep the model loaded between jobs
DEFAULT_BACKEND = "llama_cpp"
DEFAULT_MAX_SIDE = 768
N_CTX = 4096
MAX_TOKENS = 900


# ---------------------------------------------------------------- checklist

def _clean(s):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s.strip(" .;,")


def _split_top(text, seps):
    """Split on any char of `seps` outside parentheses."""
    out, cur, depth = [], [], 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
        if ch in seps and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def appearance_clauses(appearance):
    """look.appearance → clauses (';' then ','), trimmed, de-duplicated, ≤ MAX_APPEARANCE_ITEMS."""
    seen, out = set(), []
    for part in _split_top(str(appearance or ""), ";"):
        for clause in _split_top(part, ","):
            c = _clean(clause)[:MAX_ITEM_CHARS]
            k = c.lower()
            if len(c) < 3 or k in seen:
                continue
            seen.add(k)
            out.append(c)
    return out[:MAX_APPEARANCE_ITEMS]


def build_checklist(appearance):
    """[{key, kind, question}] — frame, core, then one item per appearance clause."""
    items = [{"key": k, "kind": "frame", "question": q} for k, q in FRAME_ITEMS]
    items += [{"key": k, "kind": "core", "question": q} for k, q in CORE_ITEMS]
    for i, c in enumerate(appearance_clauses(appearance), 1):
        items.append({"key": f"a{i}", "kind": "appearance",
                      "question": f'The person matches: "{c}".', "clause": c})
    return items


def checklist_from_json(text):
    """Backend-supplied checklist {"items":[{key, kind, question}]} (validated) or None."""
    if not text or not str(text).strip():
        return None
    data = json.loads(text)
    raw = data.get("items") if isinstance(data, dict) else data
    if not isinstance(raw, list) or not raw:
        raise ValueError("checklist_json: items[] required")
    items, keys = [], set()
    for it in raw[:40]:
        key = str(it.get("key") or "")
        kind = str(it.get("kind") or "appearance")
        q = _clean(it.get("question"))[:MAX_ITEM_CHARS + 40]
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", key) or key in keys:
            raise ValueError(f"checklist_json: bad or repeated key {key!r}")
        if kind not in ("frame", "core", "appearance"):
            raise ValueError(f"checklist_json: bad kind {kind!r}")
        if not q:
            raise ValueError(f"checklist_json: empty question for {key}")
        keys.add(key)
        items.append({"key": key, "kind": kind, "question": q})
    return items


def build_prompt(appearance, items):
    lines = [f"- {it['key']}: {it['question']}" for it in items]
    return (
        f"Description of the person: {_clean(appearance) or '(none)'}\n\n"
        "Check every statement below against the image.\n"
        'Answer ONLY with JSON: {"items": [{"key": "<key>", "ok": true|false|null, "note": "<at most 12 words>"}]}\n'
        "One entry per key, in the same order. ok=null only if the statement cannot be judged from this "
        "image (for example body build, height or shoes on a head-and-shoulders portrait).\n\n"
        "Statements:\n" + "\n".join(lines)
    )


def response_schema(items):
    return {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "enum": [it["key"] for it in items]},
                        "ok": {"type": ["boolean", "null"]},
                        "note": {"type": "string"},
                    },
                    "required": ["key", "ok", "note"],
                },
            }
        },
        "required": ["items"],
    }


# ---------------------------------------------------------------- answer parsing

def _json_candidates(text):
    """All complete JSON values (object/array) in text, in order. Fences and prose are skipped."""
    s = str(text or "")
    dec = json.JSONDecoder()
    out, pos = [], 0
    while pos < len(s):
        starts = [p for p in (s.find("{", pos), s.find("[", pos)) if p != -1]
        if not starts:
            break
        start = min(starts)
        try:
            value, end = dec.raw_decode(s, start)
        except ValueError:
            pos = start + 1
            continue
        out.append(value)
        pos = end
    return out


def _answer_list(value, items):
    """Normalise a JSON answer to a list of {key, ok, note} dicts, or None.

    Accepts the requested {"items": [...]} object, a bare [...] list, and the two shapes
    Qwen2.5-VL often emits without a grammar: {"key": ok, ...} and
    [{"key": ..., "ok": ..., "note": ...}].
    """
    keys = {it["key"] for it in items}

    def one(key, value):
        if str(key) not in keys:
            return None
        if isinstance(value, dict):
            a = dict(value)
            a.setdefault("key", str(key))
            return a
        return {"key": str(key), "ok": value, "note": ""}

    if isinstance(value, dict):
        if isinstance(value.get("items"), list):
            return value["items"]
        for name in ("answers", "results", "judgements", "judgments"):
            if isinstance(value.get(name), (list, dict)):
                nested = _answer_list(value[name], items)
                if nested is not None:
                    return nested
        out = []
        for k, v in value.items():
            a = one(k, v)
            if a is not None:
                out.append(a)
        return out or None
    if isinstance(value, list):
        out = []
        for a in value:
            if isinstance(a, dict) and str(a.get("key")) in keys:
                out.append(a)
            elif isinstance(a, dict) and len(a) == 1:
                k, v = next(iter(a.items()))
                norm = one(k, v)
                if norm is not None:
                    out.append(norm)
        return out or None
    return None


def _as_ok(v):
    if v is True or v is False or v is None:
        return v
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("true", "yes", "y", "1"):
            return True
        if t in ("false", "no", "n", "0"):
            return False
        if t in ("null", "none", "n/a", "na", "unknown", ""):
            return None
    return "invalid"


def parse_answer(raw, items):
    """VLM text → (answers[{key, kind, question, ok, note}], problems[])."""
    answers = None
    for value in _json_candidates(raw):
        answers = _answer_list(value, items)
        if answers is not None:
            break
    problems = []
    got = {}
    if answers is None:
        problems.append("judge_unparsed")
    else:
        for a in answers:
            if not isinstance(a, dict):
                continue
            key = str(a.get("key") or "")
            if key in got:
                continue
            got[key] = a
    out = []
    for it in items:
        a = got.get(it["key"])
        rec = {"key": it["key"], "kind": it["kind"], "question": it["question"]}
        if a is None:
            rec.update(ok=None, note="", missing=True)
            if "judge_unparsed" not in problems:
                problems.append(f"missing:{it['key']}")
        else:
            ok = _as_ok(a.get("ok"))
            if ok == "invalid":
                problems.append(f"invalid_ok:{it['key']}")
                ok = None
            rec.update(ok=ok, note=_clean(a.get("note"))[:MAX_NOTE_CHARS])
        out.append(rec)
    return out, problems


def suggest_verdict(result):
    """Reference implementation of imageCandidateVerdict policy 1 (ADR §5.3).

    approved — every frame item and every core/appearance item ok (null ignored);
    review   — frame items ok, exactly one appearance item false, core items not false;
    retry    — anything else; also no judge answer (no_judge) or an unparsed answer.
    → {verdict, problems[], score}
    """
    items = (result or {}).get("items") or []
    problems = []
    if not items or (result or {}).get("error") or "judge_unparsed" in ((result or {}).get("problems") or []):
        return {"verdict": "retry", "problems": ["no_judge"], "score": 0.0, "policy": VERDICT_POLICY}
    judged = [it for it in items if it.get("ok") is not None]
    score = round(sum(1 for it in judged if it["ok"]) / len(judged), 3) if judged else 0.0
    frame_bad = [it["key"] for it in items if it["kind"] == "frame" and it.get("ok") is False]
    frame_unknown = [it["key"] for it in items if it["kind"] == "frame" and it.get("ok") is None]
    core_bad = [it["key"] for it in items if it["kind"] == "core" and it.get("ok") is False]
    app_bad = [it["key"] for it in items if it["kind"] == "appearance" and it.get("ok") is False]
    problems += [f"frame:{k}" for k in frame_bad] + [f"frame_unknown:{k}" for k in frame_unknown]
    problems += [f"core:{k}" for k in core_bad] + [f"appearance:{k}" for k in app_bad]
    if frame_bad or frame_unknown or core_bad or len(app_bad) > 1:
        v = "retry"
    elif len(app_bad) == 1:
        v = "review"
    else:
        v = "approved"
    return {"verdict": v, "problems": problems, "score": score, "policy": VERDICT_POLICY}


# ---------------------------------------------------------------- image

def prepare_image(pil_image, max_side=None):
    """RGB PIL image, longer side ≤ max_side (never upscaled) → (PIL, png bytes)."""
    from PIL import Image

    max_side = int(max_side or os.environ.get(MAX_SIDE_ENV) or DEFAULT_MAX_SIDE)
    im = pil_image.convert("RGB")
    w, h = im.size
    if max(w, h) > max_side:
        k = max_side / float(max(w, h))
        im = im.resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return im, buf.getvalue()


# ---------------------------------------------------------------- model files

_QUANT_RE = re.compile(r"[-_.](q\d[a-z0-9_]*|iq\d[a-z0-9_]*|f16|bf16|f32)$", re.I)


def te_basename(te_name):
    """'Qwen2.5-VL-7B-Instruct-Q8_0.gguf' → 'qwen2.5-vl-7b-instruct' (what an mmproj name must contain)."""
    b = os.path.basename(te_name)
    if b.lower().endswith(".gguf"):
        b = b[:-5]
    return _QUANT_RE.sub("", b).lower()


def find_mmproj(te_path, explicit=None):
    """mmproj next to the text encoder (same rule as ComfyUI-GGUF: 'mmproj' + encoder base name).

    → (path, warnings[]). explicit = a file name in the same folder or an absolute path.
    """
    d = os.path.dirname(te_path)
    if explicit and explicit != "auto":
        p = explicit if os.path.isabs(explicit) else os.path.join(d, explicit)
        if not os.path.isfile(p):
            raise FileNotFoundError(f"mmproj not found: {p}")
        return p, []
    base = te_basename(te_path)
    cands = sorted(f for f in os.listdir(d)
                   if f.lower().endswith(".gguf") and "mmproj" in f.lower() and base in f.lower())
    if not cands:
        raise FileNotFoundError(f"no mmproj for {os.path.basename(te_path)} in {d} (needs 'mmproj' and '{base}' in the name)")
    warnings = []
    if len(cands) > 1:
        warnings.append(f"several mmproj for {base}: {cands}; using {cands[0]}")
    return os.path.join(d, cands[0]), warnings


# ---------------------------------------------------------------- backends

_LOCK = threading.Lock()
_CACHE = {}


def resolve_backend(widget=None, environ=None):
    """(backend | 'off', source): env > node input > default."""
    env = ((environ if environ is not None else os.environ).get(BACKEND_ENV) or "").strip().lower()
    if env in BACKENDS + ("off",):
        return env, "env"
    w = (widget or "").strip().lower()
    if w in BACKENDS + ("off",):
        return w, "node_input"
    return DEFAULT_BACKEND, "default"


class LlamaCppJudge:
    name = "llama_cpp"

    def __init__(self, te_path, mmproj_path, n_gpu_layers=None):
        import llama_cpp  # lazy: ComfyUI starts without it
        from llama_cpp.llama_chat_format import Qwen25VLChatHandler

        t0 = time.time()
        gl = int(n_gpu_layers if n_gpu_layers is not None else os.environ.get(GPU_LAYERS_ENV, "-1"))
        self.handler = Qwen25VLChatHandler(clip_model_path=mmproj_path, verbose=False)
        self.llm = llama_cpp.Llama(model_path=te_path, chat_handler=self.handler, n_ctx=N_CTX,
                                   n_gpu_layers=gl, seed=0, verbose=False)
        self.load_s = round(time.time() - t0, 2)
        self.info = {"backend": self.name, "model": os.path.basename(te_path),
                     "mmproj": os.path.basename(mmproj_path), "n_gpu_layers": gl,
                     "llama_cpp_python": _version("llama-cpp-python") or getattr(llama_cpp, "__version__", None)}

    def ask(self, png_bytes, prompt, schema):
        uri = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
        msgs = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": [{"type": "image_url", "image_url": {"url": uri}},
                                             {"type": "text", "text": prompt}]}]
        r = self.llm.create_chat_completion(messages=msgs, temperature=0.0, max_tokens=MAX_TOKENS, seed=0,
                                            response_format={"type": "json_object", "schema": schema})
        return r["choices"][0]["message"]["content"] or ""


class TransformersJudge:
    name = "transformers"

    def __init__(self, model_dir):
        import torch
        from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

        t0 = time.time()
        self.torch = torch
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        self.model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
            model_dir, torch_dtype=torch.bfloat16 if dev == "cuda" else torch.float32, device_map=dev)
        self.proc = AutoProcessor.from_pretrained(model_dir)
        self.load_s = round(time.time() - t0, 2)
        self.info = {"backend": self.name, "model": os.path.basename(os.path.normpath(model_dir)),
                     "device": dev, "transformers": _version("transformers"), "torch": torch.__version__}

    def ask(self, png_bytes, prompt, schema):
        from PIL import Image

        im = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        msgs = [{"role": "system", "content": [{"type": "text", "text": SYSTEM_PROMPT}]},
                {"role": "user", "content": [{"type": "image"}, {"type": "text", "text": prompt}]}]
        text = self.proc.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        inputs = self.proc(text=[text], images=[im], return_tensors="pt").to(self.model.device)
        with self.torch.inference_mode():
            out = self.model.generate(**inputs, max_new_tokens=MAX_TOKENS, do_sample=False)
        return self.proc.batch_decode(out[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0]


def load_backend(backend, te_path=None, mmproj_path=None, hf_dir=None):
    """Cached judge instance (one per backend + files) → (judge, cached: bool)."""
    key = (backend, te_path, mmproj_path, hf_dir)
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key], True
        if backend == "llama_cpp":
            j = LlamaCppJudge(te_path, mmproj_path)
        elif backend == "transformers":
            if not hf_dir or not os.path.isdir(hf_dir):
                raise FileNotFoundError(f"transformers judge: model folder not found: {hf_dir!r} (set {HF_DIR_ENV})")
            j = TransformersJudge(hf_dir)
        else:
            raise ValueError(f"unknown judge backend {backend!r}")
        if os.environ.get(KEEP_ENV, "1") != "0":
            _CACHE[key] = j
        return j, False


def unload_all():
    with _LOCK:
        _CACHE.clear()
    try:
        import gc
        gc.collect()
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


# ---------------------------------------------------------------- one judgement

def judge_image(pil_image, appearance, *, backend, te_path=None, mmproj_path=None, hf_dir=None,
                items=None, max_side=None, judge_factory=None):
    """Judge one candidate → result dict (never raises: errors go to result['error']).

    judge_factory(backend) → (judge, cached) replaces load_backend in tests.
    """
    items = items or build_checklist(appearance)
    res = {"schema": SCHEMA, "checklist_version": CHECKLIST_VERSION, "backend": backend,
           "items": [], "problems": [], "error": None, "timings": {}}
    if backend == "off":
        res["error"] = "judge_off"
        return res
    try:
        im, png = prepare_image(pil_image, max_side)
        res["judged_size"] = list(im.size)
        t0 = time.time()
        judge, cached = (judge_factory or (lambda b: load_backend(b, te_path, mmproj_path, hf_dir)))(backend)
        res["timings"]["load_s"] = 0.0 if cached else getattr(judge, "load_s", round(time.time() - t0, 2))
        res["timings"]["cached"] = cached
        res.update({k: v for k, v in (getattr(judge, "info", {}) or {}).items() if k != "backend"})
        prompt = build_prompt(appearance, items)
        res["prompt_sha256"] = _sha256(prompt)
        t1 = time.time()
        raw = judge.ask(png, prompt, response_schema(items))
        res["timings"]["infer_s"] = round(time.time() - t1, 2)
        res["raw"] = str(raw)[:MAX_RAW_CHARS]
        res["items"], res["problems"] = parse_answer(raw, items)
    except Exception as exc:  # the image is still saved; the backend reads no_judge → retry
        res["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
        res["items"] = [dict(it, ok=None, note="", missing=True) for it in items]
    return res


def _sha256(s):
    import hashlib
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _version(dist):
    try:
        from importlib.metadata import version
        return version(dist)
    except Exception:
        return None


# ---------------------------------------------------------------- CLI (stage-0 run)

def _cli(argv=None):
    import argparse
    from PIL import Image

    ap = argparse.ArgumentParser(description="animastor-image-ref judge (outside ComfyUI)")
    ap.add_argument("--backend", choices=BACKENDS, required=True)
    ap.add_argument("--te", help="llama_cpp: Qwen2.5-VL GGUF")
    ap.add_argument("--mmproj", default="auto")
    ap.add_argument("--hf-dir", help="transformers: model folder")
    ap.add_argument("--appearance", required=True)
    ap.add_argument("--id", default=None, help="label for the output line")
    ap.add_argument("--max-side", type=int, default=None)
    ap.add_argument("images", nargs="+")
    a = ap.parse_args(argv)
    mm = None
    warn = []
    if a.backend == "llama_cpp":
        mm, warn = find_mmproj(a.te, a.mmproj)
    for p in a.images:
        r = judge_image(Image.open(p), a.appearance, backend=a.backend, te_path=a.te, mmproj_path=mm,
                        hf_dir=a.hf_dir, max_side=a.max_side)
        r["image"] = os.path.basename(p)
        r["id"] = a.id
        r["warnings"] = warn
        r["suggested"] = suggest_verdict(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
