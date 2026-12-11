# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Animastor
"""SaveImageAnimastorReference — the output node of the image-reference (portrait) workflow.

Contract with the Animastor worker (worker.cjs findOutputNodes / waitResult): the
worker returns the FIRST image of the first node whose class_type starts with
``SaveImage`` (``ui.images[0]``). Hence the class name. One output file per job,
so the worker does not change (the voice-reference node does the same with WAV).

What the node does (normative: animastor-docs architecture/IMAGE_REFERENCES.md §5.3):
  1. takes the first image of the batch (the portrait candidate);
  2. checks it by code (facecheck.py): faces found by OpenCV YuNet, share of the
     largest face in the frame, black / empty frame;
  3. writes a PNG with the check and the suggested verdict as JSON in a tEXt chunk
     ``animastor`` (schema animastor.image_ref.v2).
A check failure (no OpenCV, no model) does not fail the job: the PNG is written with
``check.error`` set and the verdict reads no_check → retry_needed.
"""

import os

import numpy as np

import folder_paths

try:  # package import inside ComfyUI
    from . import facecheck as F
    from . import png_meta
except ImportError:  # tests load this file directly
    import facecheck as F
    import png_meta

NODE_VERSION = "0.2.0"


def _model_path(name):
    """Full path of the YuNet model: env ANIMASTOR_FACE_MODEL, an absolute path, or models/facedetection/<name>."""
    env = os.environ.get(F.MODEL_ENV)
    if env:
        return env
    if os.path.isabs(name):
        return name
    return os.path.join(folder_paths.models_dir, F.MODEL_DIR, name)


def _to_pil(images):
    from PIL import Image

    t = images[0] if getattr(images, "ndim", 3) == 4 else images
    if hasattr(t, "detach"):
        t = t.detach().cpu().float().numpy()
    a = np.clip(np.asarray(t, dtype=np.float32) * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(a)


class SaveImageAnimastorReference:
    """Check a portrait candidate by code (one face, its share, not blank) and save PNG + tEXt JSON."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "filename_prefix": ("STRING", {"default": "image_refs/ref"}),
                "face_model": ("STRING", {"default": F.MODEL_FILE}),
            },
        }

    RETURN_TYPES = ()
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "Animastor"

    def save(self, images, filename_prefix, face_model=F.MODEL_FILE):
        n = int(images.shape[0]) if getattr(images, "ndim", 3) == 4 else 1
        pil = _to_pil(images)
        warnings = [] if n == 1 else [f"batch of {n}: only the first image is checked and saved"]
        check = F.measure(pil, _model_path(face_model))
        sha = check["detector"].get("model_sha256")
        if sha and sha != F.MODEL_SHA256:
            warnings.append(f"face model sha256 {sha[:12]}… is not the pinned {F.MODEL_SHA256[:12]}…")
        meta = {
            "schema": F.SCHEMA,
            "node_version": NODE_VERSION,
            "width": pil.width,
            "height": pil.height,
            "warnings": warnings,
            "check": check,
            "suggested": F.candidate_verdict(check),
        }
        if check.get("error"):
            print(f"[animastor-image-ref] face check failed: {check['error']}")

        out_dir = folder_paths.get_output_directory()
        full_dir, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            filename_prefix, out_dir, pil.width, pil.height)
        os.makedirs(full_dir, exist_ok=True)
        name = f"{filename}_{counter:05}_.png"
        png_meta.save_png(pil, os.path.join(full_dir, name), meta)
        return {"ui": {"images": [{"filename": name, "subfolder": subfolder, "type": "output"}]}}
