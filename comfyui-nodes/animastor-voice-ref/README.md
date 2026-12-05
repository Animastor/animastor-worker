# animastor-voice-ref (ComfyUI custom node)

`SaveAudioAnimastorReference` — the output node of the Animastor voice-reference
workflows (`tts-qwen-voice-reference`, `tts-qwen-voice-transcribe`).

1. AUDIO → mono → ffmpeg → WAV PCM s16le, mono, 24 kHz, bit-exact.
2. faster-whisper (`small` | `medium`, word timestamps, no prompt) on the
   normalised audio, **on the CPU (int8) by default**. The model is loaded once
   per ComfyUI process and reused by the next jobs.
   Device: the environment variable `ANIMASTOR_WHISPER_DEVICE=cpu|cuda|auto` of the
   ComfyUI process wins; otherwise the node input `device` = `cpu` | `cuda`
   (explicit) or `auto` (the value the Animastor workflows send) = the default,
   CPU. `auto` in the environment = CUDA float16, then CPU int8 — the fallback
   covers Python-level errors only: a native CUDA crash (seen with
   ctranslate2 4.6.0 on a Tesla V100, 05.12.2026) takes the whole ComfyUI down.
   The metadata records what ran: `whisper_device`, `compute_type`,
   `whisper_device_requested`, `whisper_device_source` (`env` | `node_input` | `default`).
3. Transcript, word timestamps, duration and model/device info as UTF-8 JSON in a
   RIFF `LIST/INFO/ICMT` chunk after `data`.

The class name starts with `SaveAudio` on purpose: the Animastor worker returns
the first `SaveAudio*` output of the workflow (see `worker.cjs` `findOutputNodes`).
The backend strips the LIST chunk before storing the reference.

Normative description: animastor-docs `architecture/VOICE_REFERENCES.md`.

Models: `ComfyUI/models/whisper/faster-whisper-<size>/` (preloaded by the
installer; otherwise downloaded once into the same folder).

Requires the `ffmpeg` binary on PATH.

Licence: MIT. The normalisation idea follows LocalText2Voice (MIT,
https://github.com/estebanstifli/LocalText2Voice); no code is copied.
