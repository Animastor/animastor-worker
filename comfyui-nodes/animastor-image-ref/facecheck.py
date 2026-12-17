# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Animastor
"""Code check of an image-reference candidate (portrait) — no ComfyUI imports here.

Normative description: animastor-docs architecture/IMAGE_REFERENCES.md §5.3 (Р4, Р17–Р19).
There is no VLM judge on stage 1: the candidate is checked by code. Two kinds of candidate:
  portrait  — the close-up of §3.1;
  full_body — the look reference A of §3.5 (head to toe, in the clothes of the look).

  measure(pil)          → faces (OpenCV YuNet), share of the largest face in the frame,
                          luminance mean / std (black or empty frame); 0.3.0: bright mouth pixels
                          (teeth, data only), the strip under the feet (bottom), and — when the portrait is
                          given — SFace similarity of the face to it (identity).
  candidate_verdict(m)  → approved | review | retry_needed, after the voice-reference
                          candidateVerdict: problems → retry_needed, warnings → review.

The node writes both into the PNG (tEXt `animastor`, schema animastor.image_ref.v2);
the backend recomputes the verdict from the measurement with the same policy.

Detector: YuNet face_detection_yunet_2023mar.onnx (opencv/face_detection_yunet,
MIT, 232 589 B) through cv2.FaceDetectorYN (opencv-python-headless, Apache-2.0).
YuNet is trained for faces of ≈10–300 px, so the image is scaled to DETECT_SIDE on
its longer side first; the share is a ratio and does not depend on the scale.

Identity: SFace face_recognition_sface_2021dec.onnx (opencv/opencv_zoo
models/face_recognition_sface, Apache-2.0, 38 696 353 B) through cv2.FaceRecognizerSF.
It only RANKS the candidates of one hero: there is no threshold.

CLI (outside ComfyUI):
  python3 facecheck.py --model face_detection_yunet_2023mar.onnx IMAGE.png [...]
  → one JSON line per image: {"image", "check", "suggested"}
"""

import hashlib
import json
import os
import time

SCHEMA = "animastor.image_ref.v2"
CHECK_POLICY_VERSION = 1

MODEL_FILE = "face_detection_yunet_2023mar.onnx"
MODEL_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
MODEL_DIR = "facedetection"                       # ComfyUI models/<MODEL_DIR>/MODEL_FILE
MODEL_ENV = "ANIMASTOR_FACE_MODEL"                # full path, wins over the models folder
DETECT_SIDE = 320

SFACE_FILE = "face_recognition_sface_2021dec.onnx"
SFACE_SHA256 = "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"
SFACE_ENV = "ANIMASTOR_SFACE_MODEL"               # full path, wins over the models folder

KINDS = ("portrait", "full_body")

# Thresholds calibrated on the portraits of spike 2 / stage 0 (share 39–56 %) and the
# full-figure portraits of spike 1 (10–11 %); frames with people are ≤ 4 %.
POLICY = {
    "score_min": 0.6,             # YuNet confidence of a face
    "nms": 0.3,
    "counted_share_min": 0.005,   # smaller detections are not counted as a person
    "share_approved_min": 0.30,   # largest face ≥ 30 % of the frame → approved
    "share_review_min": 0.20,     # 20–30 % → review (a person looks); below → retry_needed
    "blank_std_max": 3.0,         # luminance std (0..255) at or below → blank frame
    "black_mean_max": 4.0,        # luminance mean at or below → black frame
    # full_body (look reference A): the bottom strip is plain background = the feet are in the frame
    # 0.3.1: 1.5 % → 0.8 % (11 rows of 1360): shoes 15 px above the edge were rejected. Measured on 26 refs of the
    # spikes and stage 2 and 1440 crops of them that cut the shoes or legs: none of the crops is clear
    "bottom_strip": 0.008,        # height of the strip, share of the frame
    # whole figure — step ≤ 2.4, std ≤ 12 (a striped backdrop; else ≤ 10); cut by more than 1 % of the height —
    # step ≥ 4.1, std ≥ 13.7 (the spike's 12 / 22 let bare legs through)
    "bottom_step_max": 4.0,       # largest step between the means of neighbouring columns
    "bottom_std_max": 12.0,       # std of the strip (the worst colour channel)
}

PROBLEMS = ("no_check", "blank", "no_face", "multiple_faces", "face_too_small", "feet_cut")
VERDICT_RANK = {"retry_needed": 0, "review": 1, "approved": 2}

_detector_cache = {}
_recognizer_cache = {}
_sha_cache = {}


def _sha256(path):
    st = os.stat(path)
    key = (path, st.st_size, st.st_mtime_ns)
    if key not in _sha_cache:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        _sha_cache[key] = h.hexdigest()
    return _sha_cache[key]


def luminance(pil_image):
    """(mean, std) of the luminance, 0..255."""
    import numpy as np

    a = np.asarray(pil_image.convert("L"), dtype=np.float32)
    return float(a.mean()), float(a.std())


def _detect_rows(pil_image, model_path, policy=None):
    """Raw YuNet rows (box, 5 landmarks, score) in pixels of the image, largest box first."""
    import cv2
    import numpy as np

    p = {**POLICY, **(policy or {})}
    rgb = np.asarray(pil_image.convert("RGB"))
    h, w = rgb.shape[:2]
    k = DETECT_SIDE / float(max(h, w))
    sw, sh = max(1, round(w * k)), max(1, round(h * k))
    small = cv2.resize(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), (sw, sh), interpolation=cv2.INTER_AREA)
    key = (model_path, p["score_min"], p["nms"])
    det = _detector_cache.get(key)
    if det is None:
        det = cv2.FaceDetectorYN.create(model_path, "", (sw, sh), p["score_min"], p["nms"], 50)
        _detector_cache[key] = det
    det.setInputSize((sw, sh))
    _, found = det.detect(small)
    rows = []
    for row in ([] if found is None else found):
        r = np.array(row, dtype=np.float32)
        r[:14] /= k
        rows.append(r)
    rows.sort(key=lambda r: -float(r[2]) * float(r[3]))
    return rows


def detect_faces(pil_image, model_path, policy=None):
    """[{box: [x, y, w, h] in pixels of the image, score, share}] sorted by area, largest first."""
    w, h = pil_image.size
    faces = []
    for row in _detect_rows(pil_image, model_path, policy):
        x, y, fw, fh = (float(v) for v in row[:4])
        faces.append({
            "box": [round(x, 1), round(y, 1), round(fw, 1), round(fh, 1)],
            "score": round(float(row[-1]), 4),
            "share": round(max(0.0, fw) * max(0.0, fh) / float(w * h), 4),
        })
    faces.sort(key=lambda f: -f["share"])
    return faces


def teeth_share(pil_image, box):
    """Share of bright colourless pixels around the mouth (HSV S < 70, V > 165). Data only: it takes
    part neither in the verdict nor in the choice — light skin counts too (0.02–0.30 with a closed mouth)."""
    import numpy as np

    x, y, w, h = box
    crop = pil_image.convert("RGB").convert("HSV").crop(
        (int(x + .25 * w), int(y + .68 * h), int(x + .75 * w), int(y + .90 * h)))
    a = np.asarray(crop, dtype=np.float32)
    if not a.size:
        return None
    return round(float(((a[..., 1] < 70) & (a[..., 2] > 165)).mean()), 4)


def bottom_strip(pil_image, policy=None):
    """Is the strip under the feet plain background? {step, std, clear} of the bottom rows (bottom_strip of the policy)."""
    import numpy as np

    p = {**POLICY, **(policy or {})}
    # per colour channel: bare legs on a grey background differ in colour, hardly in luminance
    a = np.asarray(pil_image.convert("RGB"), dtype=np.float32)
    strip = a[int(a.shape[0] * (1.0 - p["bottom_strip"])):]
    step = float(np.abs(np.diff(strip.mean(axis=0), axis=0)).max()) if strip.shape[1] > 1 else 0.0
    std = float(strip.std(axis=(0, 1)).max())
    return {"step": round(step, 2), "std": round(std, 2),
            "clear": bool(step < p["bottom_step_max"] and std < p["bottom_std_max"])}


def face_feature(pil_image, yunet_path, sface_path, policy=None):
    """SFace feature of the largest face, or None without a face. The face is found again on a crop
    around it: the landmarks of a 30 px face of a full-length picture are too coarse to align it."""
    import cv2
    import numpy as np

    im = pil_image.convert("RGB")
    rows = _detect_rows(im, yunet_path, policy)
    if not rows:
        return None
    row = rows[0]
    x, y, w, h = (float(v) for v in row[:4])
    side = max(w, h)
    region = (max(0, int(x + w / 2 - side)), max(0, int(y + h / 2 - side)),
              min(im.width, int(x + w / 2 + side)), min(im.height, int(y + h / 2 + side)))
    near = im.crop(region)
    again = _detect_rows(near, yunet_path, policy)
    if again:
        im, row = near, again[0]
    rec = _recognizer_cache.get(sface_path)
    if rec is None:
        rec = cv2.FaceRecognizerSF.create(sface_path, "")
        _recognizer_cache[sface_path] = rec
    bgr = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    return rec.feature(rec.alignCrop(bgr, row)).copy()


def identity(pil_image, portrait, yunet_path, sface_path, policy=None):
    """Similarity of the face to the face of the portrait. Never raises: a failure sets `error`
    (the candidate is then ranked without it)."""
    out = {"name": "sface", "model": os.path.basename(sface_path or "") or None, "model_sha256": None,
           "similarity": None, "error": None}
    try:
        import numpy as np

        if not sface_path or not os.path.isfile(sface_path):
            raise FileNotFoundError(f"face recognition model not found: {sface_path or SFACE_FILE}")
        out["model_sha256"] = _sha256(sface_path)
        a = face_feature(pil_image, yunet_path, sface_path, policy)
        b = face_feature(portrait, yunet_path, sface_path, policy)
        if a is None or b is None:
            raise ValueError("no face in the " + ("candidate" if a is None else "portrait"))
        a, b = a.ravel(), b.ravel()
        out["similarity"] = round(float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))), 4)
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def measure(pil_image, model_path, policy=None, portrait=None, sface_path=None):
    """The check written into the PNG. Never raises: a failure sets `error`.
    portrait — the picture the candidate was made from (full_body): adds `identity`."""
    p = {**POLICY, **(policy or {})}
    out = {
        "policy_version": CHECK_POLICY_VERSION,
        "detector": {"name": "yunet", "model": os.path.basename(model_path or "") or None,
                     "model_sha256": None, "opencv": None, "detect_side": DETECT_SIDE},
        "faces": [], "face_count": None, "face_share": None,
        "luma": None, "teeth": None, "bottom": None, "identity": None, "error": None, "timings": {},
    }
    try:
        mean, std = luminance(pil_image)
        out["luma"] = {"mean": round(mean, 2), "std": round(std, 2)}
        out["bottom"] = bottom_strip(pil_image, p)
    except Exception as exc:  # pragma: no cover - PIL/numpy are always there
        out["error"] = f"luminance: {exc}"
        return out
    try:
        import cv2 as _cv2

        out["detector"]["opencv"] = _cv2.__version__
        if not model_path or not os.path.isfile(model_path):
            raise FileNotFoundError(f"face model not found: {model_path or MODEL_FILE}")
        out["detector"]["model_sha256"] = _sha256(model_path)
        t0 = time.monotonic()
        faces = detect_faces(pil_image, model_path, p)
        out["timings"]["detect_s"] = round(time.monotonic() - t0, 3)
        out["faces"] = faces
        counted = [f for f in faces if f["share"] >= p["counted_share_min"]]
        out["face_count"] = len(counted)
        out["face_share"] = counted[0]["share"] if counted else 0.0
        if counted:
            out["teeth"] = teeth_share(pil_image, counted[0]["box"])
        if portrait is not None:
            t0 = time.monotonic()
            out["identity"] = identity(pil_image, portrait, model_path, sface_path, p)
            out["timings"]["identity_s"] = round(time.monotonic() - t0, 3)
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def candidate_verdict(check, policy=None, kind="portrait"):
    """THE verdict of a candidate (policy 1 of the code check). kind "full_body" (the look
    reference A, §3.5) has its own rules: approved — one face and the feet inside the frame
    (problem feet_cut otherwise), the share threshold does not apply; a missing similarity to
    the portrait → review (no_identity); score = 100 · similarity.

    Portrait:

    approved     — one face, share ≥ share_approved_min, frame not blank
    review       — one face, share_review_min ≤ share < share_approved_min (warning face_share_review)
    retry_needed — any problem: no_check (detector failed), blank, no_face, multiple_faces,
                   face_too_small (share < share_review_min)
    score: 100 · face share (0 on retry) — for picking the best of two candidates.
    """
    p = {**POLICY, **(policy or {})}
    problems, warnings = [], []
    c = check or {}
    luma = c.get("luma") or {}
    if luma and (luma.get("std", 99) <= p["blank_std_max"] or luma.get("mean", 99) <= p["black_mean_max"]):
        problems.append("blank")
    share = c.get("face_share")
    if c.get("error") or c.get("face_count") is None:
        problems.append("no_check")
    elif "blank" not in problems:
        n = c["face_count"]
        if n == 0:
            problems.append("no_face")
        elif n > 1:
            problems.append("multiple_faces")
        elif kind == "full_body":
            if not (c.get("bottom") or {}).get("clear"):
                problems.append("feet_cut")
            if (c.get("identity") or {}).get("similarity") is None:
                warnings.append("no_identity")
        elif share < p["share_review_min"]:
            problems.append("face_too_small")
        elif share < p["share_approved_min"]:
            warnings.append("face_share_review")
    value = (c.get("identity") or {}).get("similarity") if kind == "full_body" else share
    verdict = "retry_needed" if problems else "review" if warnings else "approved"
    return {
        "verdict": verdict,
        "problems": problems,
        "warnings": warnings,
        "face_count": c.get("face_count"),
        "face_share": share,
        "score": 0.0 if problems else round(100.0 * (value or 0.0), 2),
        "policy": p,
        "policy_version": CHECK_POLICY_VERSION,
    }


def verdict_is_better(a, b):
    """Rank (approved > review > retry_needed), then score — as verdictIsBetter of the voice."""
    if not b:
        return bool(a)
    if not a:
        return False
    ra, rb = VERDICT_RANK.get(a["verdict"], 0), VERDICT_RANK.get(b["verdict"], 0)
    return ra > rb if ra != rb else (a.get("score") or 0) > (b.get("score") or 0)


def _main(argv=None):
    import argparse

    from PIL import Image

    ap = argparse.ArgumentParser(description="animastor-image-ref face check (outside ComfyUI)")
    ap.add_argument("--model", default=os.environ.get(MODEL_ENV) or MODEL_FILE)
    ap.add_argument("images", nargs="+")
    a = ap.parse_args(argv)
    for path in a.images:
        with Image.open(path) as im:
            chk = measure(im, a.model)
        print(json.dumps({"image": os.path.basename(path), "check": chk,
                          "suggested": candidate_verdict(chk)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
