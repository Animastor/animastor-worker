# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Animastor
"""SaveImageAnimastorReference — the output node of the image-reference (portrait) workflow.

Contract with the Animastor worker (worker.cjs findOutputNodes / waitResult): the
worker returns the FIRST image of the first node whose class_type starts with
``SaveImage`` (``ui.images[0]``). Hence the class name. One output file per job,
so the worker does not change (the voice-reference node does the same with WAV).

What the node does (normative: animastor-docs architecture/IMAGE_REFERENCES.md §5.3):
  1. takes the first image of the batch (the portrait candidate);
  2. asks the VLM judge (judge.py: Qwen2.5-VL via llama.cpp + mmproj, or transformers)
     the checklist built from look.appearance — or the backend's checklist_json;
  3. writes a PNG with the judge result as JSON in a tEXt chunk ``animastor``.
A judge failure does not fail the job: the PNG is written with ``error`` set and the
backend reads it as no_judge → retry (the candidate stays visible in the hero card).
"""

import os

import numpy as np

import folder_paths

try:  # package import inside ComfyUI
    from . import judge as J
    from . import png_meta
except ImportError:  # tests load this file directly
    import judge as J
    import png_meta

NODE_VERSION = "0.1.0"
TE_FOLDERS = ("text_encoders", "clip")


def _te_path(name):
    """Full path of the text-encoder GGUF in the ComfyUI model folders, or None."""
    if os.path.isabs(name) and os.path.isfile(name):
        return name
    for folder in TE_FOLDERS:
        try:
            p = folder_paths.get_full_path(folder, name)
        except Exception:
            p = None
        if p and os.path.isfile(p):
            return p
    return None


def _hf_dir():
    d = os.environ.get(J.HF_DIR_ENV)
    if d:
        return d
    return os.path.join(folder_paths.models_dir, "LLM", "Qwen2.5-VL-7B-Instruct")


def _to_pil(images):
    from PIL import Image

    t = images[0] if getattr(images, "ndim", 3) == 4 else images
    if hasattr(t, "detach"):
        t = t.detach().cpu().float().numpy()
    a = np.clip(np.asarray(t, dtype=np.float32) * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(a)


class SaveImageAnimastorReference:
    """Judge a portrait candidate with the VLM and save PNG + tEXt JSON."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "filename_prefix": ("STRING", {"default": "image_refs/ref"}),
                "appearance": ("STRING", {"default": "", "multiline": True}),
                # auto = env ANIMASTOR_JUDGE_BACKEND, else llama_cpp
                "judge": (["auto", "llama_cpp", "transformers", "off"], {"default": "auto"}),
                "text_encoder": ("STRING", {"default": "Qwen2.5-VL-7B-Instruct-Q8_0.gguf"}),
                "mmproj": ("STRING", {"default": "auto"}),
            },
            "optional": {
                "checklist_json": ("STRING", {"default": "", "multiline": True}),
            },
        }

    RETURN_TYPES = ()
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "Animastor"

    def save(self, images, filename_prefix, appearance, judge, text_encoder, mmproj, checklist_json=""):
        n = int(images.shape[0]) if getattr(images, "ndim", 3) == 4 else 1
        pil = _to_pil(images)
        items = J.checklist_from_json(checklist_json) or J.build_checklist(appearance)
        backend, source = J.resolve_backend(judge if judge != "auto" else None)

        te_path = mm_path = None
        warnings = [] if n == 1 else [f"batch of {n}: only the first image is judged and saved"]
        res = None
        if backend == "llama_cpp":
            te_path = _te_path(text_encoder)
            if not te_path:
                res = self._failed(items, backend, f"text encoder not found: {text_encoder}")
            else:
                try:
                    mm_path, w = J.find_mmproj(te_path, mmproj)
                    warnings += w
                except FileNotFoundError as exc:
                    res = self._failed(items, backend, str(exc))
        if res is None:
            res = J.judge_image(pil, appearance, backend=backend, te_path=te_path, mmproj_path=mm_path,
                                hf_dir=_hf_dir() if backend == "transformers" else None, items=items)
        meta = {
            "schema": J.SCHEMA,
            "node_version": NODE_VERSION,
            "width": pil.width,
            "height": pil.height,
            "appearance": appearance,
            "judge_source": source,
            "warnings": warnings,
            "judge": res,
        }
        if res.get("error"):
            print(f"[animastor-image-ref] judge failed: {res['error']}")

        out_dir = folder_paths.get_output_directory()
        full_dir, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            filename_prefix, out_dir, pil.width, pil.height)
        os.makedirs(full_dir, exist_ok=True)
        name = f"{filename}_{counter:05}_.png"
        png_meta.save_png(pil, os.path.join(full_dir, name), meta)
        return {"ui": {"images": [{"filename": name, "subfolder": subfolder, "type": "output"}]}}

    @staticmethod
    def _failed(items, backend, error):
        return {"schema": J.SCHEMA, "checklist_version": J.CHECKLIST_VERSION, "backend": backend,
                "items": [dict(it, ok=None, note="", missing=True) for it in items],
                "problems": [], "error": error, "timings": {}}
