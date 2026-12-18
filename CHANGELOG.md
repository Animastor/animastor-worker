# Changelog — animastor-worker

Version = `packages/animastor-worker/worker/package.json` (the bundle the GPU Hub
bakes in and serves at `/worker-bundle`). Earlier versions are described in the
git history (`git log -- packages/animastor-worker/worker`).

## 3.1.0 — the worker reports its ready profiles (IMAGE_REFERENCES §8.1, branch `feat/image-refs-auto`)

- `profiles`: the install profiles of this `WORKER_TYPE` from `node-classes.json` whose node classes ComfyUI lists
  (the readiness gate), sorted. Sent in every `POST /v3/beacon` (`profiles: [...]`) and in
  `GET /v3/task/next?type=…&profiles=a,b`. The backend gives jobs that need `image/qwen-image-edit` only to a worker
  that reported it.
- No list (`REQUIRED_NODE_CLASSES` or no `node-classes.json`) → `profiles: []`, no `profiles=` in the query: the
  backend treats the worker as a node without extra profiles. A re-check of the gate keeps the last list until it passes.
- Needs gpu-hub with the `profiles` relay; an older hub ignores the field (the worker gets only jobs without a profile).

## Unreleased — node `comfyui-nodes/animastor-image-ref` 0.3.1 (IMAGE_REFERENCES stage 2)

- Fix: whole shoes close to the lower edge were `feet_cut` (15 px of 1360, the strip was 20 px). The strip is 0.8 % of the height instead of
  1.5 %; the thresholds of step and std are the same. Checked on 26 refs and 1440 crops that cut the shoes or legs: none of the crops passes.
- `teeth` is data only: it does not take part in the choice (light skin counts as teeth).

## Unreleased — node `comfyui-nodes/animastor-image-ref` 0.3.0 (IMAGE_REFERENCES stage 2)

Worker bundle unchanged (still 3.0.1). `SaveImageAnimastorReference` also checks the look reference A (§3.5):

- new optional inputs: `kind` (`portrait` | `full_body`), `portrait` (IMAGE), `identity_model`. Old workflows work as before;
- new measurements: `teeth` (bright pixels at the mouth), `bottom` (is the strip under the feet plain background), `identity`
  (SFace similarity to the portrait; opencv_zoo, Apache-2.0, sha256 `0ba9fbfa…`). Similarity only ranks candidates: no threshold;
- `full_body` verdict: one face, feet inside the frame (`feet_cut`), no similarity → `review` (`no_identity`).

## Unreleased — node `comfyui-nodes/animastor-image-ref` 0.2.0 (IMAGE_REFERENCES stage 0)

Worker bundle unchanged (still 3.0.1). New ComfyUI custom node for hero portrait
references (animastor-docs `architecture/IMAGE_REFERENCES.md` §5.3, §9 stage 0):

- `SaveImageAnimastorReference` — the output node of the portrait workflow (portrait by
  Qwen-Image 2512, txt2img). Checks the first image **by code**: faces by OpenCV YuNet
  (`cv2.FaceDetectorYN`, image scaled to 320 px), share of the largest face in the frame,
  black / empty frame. Writes PNG with the check and the suggested verdict as ASCII JSON
  in a `tEXt` chunk `animastor` (`schema: animastor.image_ref.v2`). One output file per
  job — the worker's `findOutputNodes` (`SaveImage*`) picks it up unchanged.
- `facecheck.candidate_verdict` — check policy 1 after the voice-reference
  `candidateVerdict`: `approved` (one face, share ≥ 30 %), `review` (20–30 %),
  `retry_needed` (`no_check`, `blank`, `no_face`, `multiple_faces`, `face_too_small`);
  score = 100 · share. Thresholds calibrated on spikes 1–2 / stage 0: close-ups 39–56 %,
  full-figure portraits 10–11 %, frames ≤ 4 %. A check failure never fails the job.
- Dependencies: `opencv-python-headless==4.11.0.86` (Apache-2.0; does not move numpy) and
  the model `models/facedetection/face_detection_yunet_2023mar.onnx` (232 589 B, MIT,
  sha256 `8f2383e4…`) installed by the manifest `image/qwen-image-edit`.
- Tests: `comfyui-nodes/animastor-image-ref/tests/test_facecheck.py` (pytest or plain
  python; no ComfyUI or GPU) on 12 portraits / frames of the spikes (384 px fixtures).
- History of the branch: 0.1.0 (`30fa9db`, `d3f47c6`, never released) judged the portrait
  with a VLM (Qwen2.5-VL, llama.cpp or transformers). The stage-0 run on the A100 node
  (11.12.2026): the llama-cpp-python wheel died with SIGILL, transformers missed
  full-figure portraits and distorted faces. Owner decision 11.12.2026: no VLM judge on
  stage 1; the VLM code was removed.

## 3.0.1 — 2026-12-05 — a prompt lost to a ComfyUI restart ends the job at once

Fact (05.12.2026, Tesla V100): ComfyUI died natively during a voice-reference job
(faster-whisper on CUDA); the platform started it again with an empty queue, and
the worker kept polling `/history` until `task.timeout_ms` (15 min).

Changed (`waitResult`):
- ComfyUI unreachable during a job → the worker waits up to
  `COMFY_RESTART_GRACE_MS` (default 120 s); when ComfyUI answers again, `/queue`
  and `/history` are checked for the prompt; not there → the job ends with
  `error_class=transient`, `reason="comfyui_restarted_prompt_lost: …"` (retried by
  the backend's policy). ComfyUI not back in time → the same error;
- while `/history` has no entry, `/queue` is checked every `COMFY_QUEUE_CHECK_MS`
  (default 5 s) — a restart between two polls is caught too; a `/queue` that is
  unusable (non-2xx, not JSON) never makes a prompt "lost";
- a non-2xx `/history` counts as "ComfyUI unreachable".

Node `comfyui-nodes/animastor-voice-ref` 1.1.0 (same release): faster-whisper on the
CPU (int8) by default; `ANIMASTOR_WHISPER_DEVICE=cpu|cuda|auto` of the ComfyUI
process overrides; the candidate metadata records `whisper_device`, `compute_type`,
`whisper_device_requested`, `whisper_device_source`. The model stays loaded between jobs.

## 3.0.0 — 2026-11-28 — protocol 3 only (ORCHESTRATION_V2 §12, legacy removal step 6)

**Breaking:** Job Protocol v2 is removed. A 3.0.0 worker needs a hub with the
protocol-3 relay (`/v3/task/next`, `/v3/beacon`, `/v3/logs`; gpu-hub ≥ v0.3.0 with
`BACKEND_INTERNAL_URL` set).

Removed:
- `WORKER_PROTOCOL` (`v2only` | `both`) — the variable is ignored;
- `worker/job-protocol-v2.cjs` (generated copy of `@animastor/contracts`) and
  `tools/sync-protocol.cjs`; the dev manifest no longer depends on `@animastor/contracts`;
- `GET /task/next` (`getTask`), `POST /task/result` (`sendResult`, base64 result),
  `POST /task/error` (`sendTaskError`), `runV2Task`, the v2 base64 input images,
  `POST /beacon` (legacy heartbeat with `protocol_version: 2`).

Changed:
- the loop asks only `GET /v3/task/next`; `{task:null}` / 404 / 503 → empty-queue
  backoff 2 → 15 s and the next `/v3/task/next` (no fallback);
- startup log: `Protocol: 3` (was `Protocol version: 2` + `Protocol mode: …`);
- `POST /v3/beacon` is the only heartbeat and now carries the log markers the
  installer reads: `Hub heartbeat accepted — worker is ONLINE` (first accepted beacon
  and after a recovery), `Beacon failed` (non-2xx / network error); 401/403 → the
  worker stops (credential), as the v2 beacon did;
- task log lines keep the installer activity markers: `Task <job_id> (type=…, attempt=…)`
  and a bare `Done <job_id>` (delivery details on the line before).

Unchanged: ComfyUI client, `/interrupt` on cancel/timeout, result `PUT upload_url`,
`error_url`, input files by link, `/v3/logs` shipping, cleanup journal, node-class readiness.

Tests: `job-protocol`, `hub-409-body` removed (protocol 2 only); `task-error-class`,
`node-readiness`, `standalone`, `protocol-v3` rewritten to protocol 3, plus guards
«no protocol-2 call», ONLINE / Beacon failed markers, `WORKER_PROTOCOL` ignored.
