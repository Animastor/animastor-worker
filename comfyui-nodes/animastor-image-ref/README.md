# animastor-image-ref (ComfyUI custom node)

`SaveImageAnimastorReference` — the output node of the Animastor image-reference
(hero portrait) workflow. Normative description: animastor-docs
`architecture/IMAGE_REFERENCES.md` §5.3 (judge), §6.1 (candidate files).

1. Takes the first image of the batch — the portrait candidate.
2. Builds the checklist from `appearance` (the look's appearance text): frame items
   (one person, face visible, head-and-shoulders, plain background, no text), core
   items (apparent sex, age), one item per clause of `appearance` (split on `;`, `,`).
   The backend may send its own `checklist_json` instead.
3. Asks the VLM judge, Qwen2.5-VL-7B-Instruct, for `ok: true | false | null` per item
   (`null` = cannot be judged on a portrait, e.g. body build). Temperature 0,
   JSON-constrained answer.
4. Writes PNG with the result as ASCII JSON in a `tEXt` chunk `animastor`
   (`schema: animastor.image_ref.v1`). One output file per job — the worker is
   unchanged.

The node does not decide approved / review / retry — the backend does
(`imageCandidateVerdict`, policy 1). `judge.suggest_verdict` is the reference
implementation of that policy for tests and the stage-0 run.

A judge failure never fails the job: the PNG is written with `judge.error` set; the
backend reads it as `no_judge` → `retry`.

The class name starts with `SaveImage` on purpose: the Animastor worker returns the
first image of the first `SaveImage*` node (see `worker.cjs` `findOutputNodes`).

## Judge backends

| backend | weights | needs |
|---|---|---|
| `llama_cpp` (default) | the image profile's text encoder `Qwen2.5-VL-7B-Instruct-Q8_0.gguf` + `mmproj-…-f16.gguf` next to it (ComfyUI-GGUF rule: `mmproj` + the encoder's base name) — no extra weights | `llama-cpp-python` (CUDA wheel, `requirements.txt`) |
| `transformers` | `Qwen/Qwen2.5-VL-7B-Instruct` folder (≈ 16.6 GB bf16), `models/LLM/Qwen2.5-VL-7B-Instruct` or `ANIMASTOR_JUDGE_HF_DIR` | `transformers` ≥ 4.49 |

Which one stays is decided by the stage-0 measurement (load time, seconds per
portrait, VRAM, agreement with a human on good / bad candidates).

Environment of the ComfyUI process (all optional):

- `ANIMASTOR_JUDGE_BACKEND=llama_cpp|transformers|off` — wins over the node input;
- `ANIMASTOR_JUDGE_GPU_LAYERS` — llama_cpp layers on the GPU (default `-1`, all);
- `ANIMASTOR_JUDGE_MAX_SIDE` — longer side of the image given to the VLM (default 768);
- `ANIMASTOR_JUDGE_KEEP=0` — do not keep the model loaded between jobs (default keeps it,
  like faster-whisper in `animastor-voice-ref`);
- `ANIMASTOR_JUDGE_HF_DIR` — transformers model folder.

## CLI (outside ComfyUI)

```
python3 -I judge.py --backend llama_cpp --te /path/Qwen2.5-VL-7B-Instruct-Q8_0.gguf \
    --appearance "Slim adult man with a narrow face, …" portrait.png
```

One JSON line per image (the same `judge` object the node writes, plus `suggested`).

## Tests

```
cd tests && python3 -m pytest -q      # or: python3 -I tests/test_judge.py
```

No ComfyUI, GPU or model needed: `folder_paths` and the VLM are stubbed.

Licence: MIT. Qwen2.5-VL-7B-Instruct and its GGUF / mmproj — Apache-2.0.
