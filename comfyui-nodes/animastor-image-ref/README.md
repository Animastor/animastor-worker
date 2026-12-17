# animastor-image-ref (ComfyUI custom node)

`SaveImageAnimastorReference` — the output node of the Animastor image-reference
workflows: the hero portrait and (0.3.0) the look reference A. Normative description: animastor-docs
`architecture/IMAGE_REFERENCES.md` §5.3 (candidate check), §6.1 (candidate files).

1. Takes the first image of the batch — the portrait candidate (Qwen-Image 2512,
   txt2img, portrait prompt v2).
2. Checks it **by code** (`facecheck.py`), no VLM:
   - faces — OpenCV YuNet (`cv2.FaceDetectorYN`) on the image scaled to 320 px on its
     longer side (YuNet is trained for faces of ≈10–300 px);
   - share of the largest face in the frame (box area / frame area);
   - luminance mean / std — black or empty frame.
3. Writes PNG with the check and the suggested verdict as ASCII JSON in a `tEXt`
   chunk `animastor` (`schema: animastor.image_ref.v2`). One output file per job — the
   worker is unchanged.

Verdict (`facecheck.candidate_verdict`, check policy 1, after the voice-reference
`candidateVerdict`):

| verdict | when |
|---|---|
| `approved` | one face, share ≥ 30 % |
| `review` | one face, share 20–30 % (`face_share_review`) — a person looks in the hero card |
| `retry_needed` | `no_check` (no OpenCV / model), `blank`, `no_face`, `multiple_faces`, `face_too_small` (< 20 %) |

**Look reference A** (0.3.0, input `kind: full_body`, ADR §3.5): head to toe in the clothes of the
look, made by Edit-2511 from the portrait. The share threshold does not apply; the bottom 0.8 % of the
frame (0.3.1; 1.5 % in 0.3.0) must be plain background (`feet_cut` otherwise). With the optional input `portrait` the node also
measures `identity.similarity` — SFace cosine of the face to the portrait. It only ranks the candidates
(score = 100 · similarity); without it the verdict is `review` (`no_identity`). The face is found again on
a crop around it before the alignment, so the numbers are higher than those of the spike tables
(`K-svetlana-2`: 0.85 here, 0.84 there; `K-yura-1`: 0.86 and 0.73); the order of candidates is what counts.
`check.teeth` (share of bright colourless pixels around the mouth) is data only: light skin counts too, so it does
not rank the candidates. Portraits are ranked by the verdict, then the size of the face. A node < 0.3.0 cannot run the workflow of A (unknown inputs).

Calibration (spikes 1–2 and stage 0 of IMAGE_REFERENCES, YuNet at 320 px): close-up
portraits 2512 and Edit-2511 — 39–56 %; full-figure portraits of spike 1 — 10–11 %;
frames with people — ≤ 4 %. The face quality (distortions) is not checked by code: a
person sees it in the hero card. The backend recomputes the verdict from `check`
with the same policy.

A check failure never fails the job: the PNG is written with `check.error` set →
`no_check` → `retry_needed`.

The class name starts with `SaveImage` on purpose: the Animastor worker returns the
first image of the first `SaveImage*` node (see `worker.cjs` `findOutputNodes`).

## Model and dependencies

- `models/facedetection/face_detection_yunet_2023mar.onnx` — 232 589 B, sha256
  `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`, from
  `opencv/face_detection_yunet` (Hugging Face, rev `3cc26e7`), MIT. Installed by the
  Animastor installer (manifest `image/qwen-image-edit`). `ANIMASTOR_FACE_MODEL=<path>`
  overrides the location. A file with another sha256 still works; the PNG gets a warning.
- `models/facedetection/face_recognition_sface_2021dec.onnx` — 38 696 353 B, sha256
  `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79`, from `opencv/opencv_zoo`
  `models/face_recognition_sface`, Apache-2.0 (the LICENSE file of that folder covers all its files).
  `ANIMASTOR_SFACE_MODEL=<path>` overrides the location. Only for `kind: full_body`.
- `opencv-python-headless==4.11.0.86` (Apache-2.0), `requirements.txt`.

## CLI (outside ComfyUI)

```
python3 facecheck.py --model face_detection_yunet_2023mar.onnx portrait.png [...]
```

One JSON line per image: `{"image", "check", "suggested"}`.

## Tests

```
cd tests && python3 -m pytest -q      # or: python3 tests/test_facecheck.py
```

No ComfyUI or GPU: `folder_paths` is stubbed. Needs numpy, Pillow, OpenCV. Fixtures:
the YuNet model (MIT, `fixtures/face_detection_yunet.LICENSE`) and 12 portraits /
frames of the IMAGE_REFERENCES spikes scaled to 384 px (generated images of fictional
characters).

Licence: MIT. YuNet model: MIT (Shiqi Yu). SFace model: Apache-2.0 (Yaoyao Zhong, OpenCV Zoo). OpenCV: Apache-2.0.
