# Changelog — animastor-worker

Version = `packages/animastor-worker/worker/package.json` (the bundle the GPU Hub
bakes in and serves at `/worker-bundle`). Earlier versions are described in the
git history (`git log -- packages/animastor-worker/worker`).

## Unreleased — node `comfyui-nodes/animastor-image-ref` 0.1.0 (IMAGE_REFERENCES stage 0)

Worker bundle unchanged (still 3.0.1). New ComfyUI custom node for hero portrait
references (animastor-docs `architecture/IMAGE_REFERENCES.md` §5.3, §9 stage 0):

- `SaveImageAnimastorReference` — the output node of the portrait workflow: judges the
  first image with the VLM (Qwen2.5-VL-7B-Instruct) against a checklist built from
  `look.appearance` (frame / core / appearance items, `ok: true|false|null`) or the
  backend's `checklist_json`, and writes PNG with the result as ASCII JSON in a `tEXt`
  chunk `animastor` (`schema: animastor.image_ref.v1`). One output file per job — the
  worker's `findOutputNodes` (`SaveImage*`) picks it up unchanged.
- Judge backends: `llama_cpp` (default; the profile's GGUF encoder + mmproj, no extra
  weights; `llama-cpp-python` 0.3.37 CUDA 12.4 wheel pinned by sha256 in
  `requirements.txt`) and `transformers` (HF folder). The stage-0 run on the image node
  decides which one stays. A judge failure never fails the job (`judge.error` → the
  backend reads `no_judge` → retry).
- `judge.suggest_verdict` — reference implementation of the backend's policy 1
  (approved / review / retry) for tests and the stage-0 run.
- Tests: `comfyui-nodes/animastor-image-ref/tests` (pytest or plain python; no ComfyUI,
  GPU or model).
- Answer parser (after the stage-0 run on the A100 node, 11.12.2026): Qwen2.5-VL under
  `transformers` ignores the `{"items": [...]}` wrapper and answers with a bare list or a
  flat `{key: ok}` object — all 21 answers came back `judge_unparsed`. `parse_answer` now
  scans every JSON value in the text and accepts those shapes (and `answers` / `results`
  wrappers); prompt, schema and verdict policy unchanged. Fix by the node-side agent,
  reviewed and taken over as is (the unused `_first_json_object` removed).
- Measured on that node: the pinned `llama-cpp-python` wheel dies with SIGILL on AMD EPYC
  7543 (no AVX-512) at the first call after import — the `llama_cpp` backend did not run.
  The default backend is left unchanged until the owner decides (ADR §10).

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
