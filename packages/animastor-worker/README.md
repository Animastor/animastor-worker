# Animastor Worker (`animastor-worker`)

Standalone GPU compute agent for the Animastor pipeline. Runs a local
ComfyUI instance and executes generation jobs dispatched by the Animastor
GPU Hub over **protocol 3** (hub relay `/v3`, results straight to the
backend). Bundle 3.0.0 removed Job Protocol v2 entirely (see `../../CHANGELOG.md`).

The package boundary is `worker/`:

```
worker/
├── worker/            runtime bundle (the only shipped artifact)
│   ├── worker.cjs                     entrypoint — node worker.cjs
│   ├── worker-env.cjs                 zero-dep .env loader
│   ├── worker-cleanup.cjs             per-job artifact cleanup
│   ├── worker-cleanup-journal.cjs     crash-safe cleanup journal
│   ├── worker-logs.cjs                fresh logs: ring buffer → hub /v3/logs
│   ├── package.json                   canonical bundle version (3.0.1)
│   └── .env.example                   configuration template
└── tests/             package-owned zero-dependency tests (not shipped)
    ├── harness.cjs / run-all.cjs
    ├── worker-env / cleanup / journal / protocol-v3 / package tests
    └── standalone.test.cjs            boot smoke from a clean copy
```

## Runtime requirements

- **Node ≥ 18** (global `fetch`); the bundle has **zero runtime npm
  dependencies** — no `npm install` is needed, ever.
- A local ComfyUI HTTP endpoint (`COMFY_PORT`, default `8188`).
- `ANIMASTOR_WORKER_TOKEN` (fail-closed: without it the worker refuses to start).

## Run standalone

```sh
cp worker/.env.example worker/.env   # set HUB_URL, ANIMASTOR_WORKER_TOKEN, WORKER_TYPE, WORKER_ID
cd worker && node worker.cjs
```

Or via the operator script (`worker/start-worker.sh` at the repo root —
installs Node if missing, detects the ComfyUI port, starts the daemon).

## Install from npm

```sh
npm install animastor-worker
```

Then configure and run:

```sh
cp node_modules/animastor-worker/.env.example .env
# edit .env — set HUB_URL, ANIMASTOR_WORKER_TOKEN, WORKER_TYPE, WORKER_ID
node node_modules/animastor-worker/worker.cjs
```

The package has zero runtime dependencies.

## Protocol 3 (the only protocol since bundle 3.0.0; ORCHESTRATION_V2 §8)

Each loop iteration: `GET {HUB_URL}/v3/task/next` (hub relay to the backend
gen core) → if a task: run the workflow, stream the output file with
`PUT upload_url` (`Authorization: Bearer upload_token`, raw bytes, no base64;
retried on network error / 5xx up to 5 attempts; 409 / 401 → the job is
dropped); an execution error → `POST error_url {error_class, reason,
comfy_status}` with the same token. `{task:null}` / 404 / 503 → empty-queue
backoff (2 → 15 s) and ask `/v3/task/next` again — there is no fallback.
`POST /v3/beacon` every 10 s is the only heartbeat: it reports
`current_job_id`; a cancelled current job → ComfyUI `/interrupt`, no upload.
`task.timeout_ms` only interrupts ComfyUI (`error_class=timeout`) — the job
status belongs to the backend. Input files of a task (`input_files`, video
frames) are fetched by link with the same token (bundle 2.5.0).

A prompt lost to a ComfyUI restart (bundle 3.0.1): when ComfyUI stops
answering during a job, the worker waits up to `COMFY_RESTART_GRACE_MS`
(120 s) for it; when it answers again, `/queue` and `/history` are checked for
the prompt. Not there (or ComfyUI not back in time) → the job ends at once
with `error_class=transient`, `reason="comfyui_restarted_prompt_lost: …"` (the
backend retries it by its policy) — no waiting for `task.timeout_ms`. While
`/history` has no entry the queue is also checked every `COMFY_QUEUE_CHECK_MS`
(5 s), so a restart between two polls is caught too.

Log markers other tools read (keep them stable): `ComfyUI ready`,
`Hub heartbeat accepted — worker is ONLINE` / `Beacon failed` (v3 beacon),
`Worker authentication failed`, `Task <job_id> (type=…`, `Done <job_id>`,
`Failed <job_id>`, `Protocol: 3`.

Removed in 3.0.0: `WORKER_PROTOCOL` (v2only | both), `job-protocol-v2.cjs`
and `tools/sync-protocol.cjs`, `GET /task/next`, `POST /task/result`,
`POST /task/error`, `POST /beacon`.

## Tests (zero dependencies)

```sh
node tests/run-all.cjs        # from worker/ — unit + parity + standalone boot smoke
```

## Delivery channels (all serve the same bundle)

1. `GET {HUB_URL}/worker-bundle` — hub publishes this directory as a
   deterministic tar.gz (sha256 at `/worker-bundle/sha256`).
2. Animastor installer — copies the whole bundle directory (installer ≥ 0.2.10);
   the install manifest `worker_bundle.files` is its presence check.
3. Manual copy of `worker/worker/` to any machine with Node ≥ 18.

## Architecture invariants (guarded)

- Zero runtime npm dependencies; requires only node builtins + files inside
  the bundle (no requires reaching into backend/gpu-hub/frontends).
- No Redis/PG access — the hub HTTP contract is the only interface.
- Version bumps here are the canonical worker bundle version (surfaced by
  the hub artifact and the installer compatibility resolver).

## License

MIT — see [LICENSE](../LICENSE) at the repository root.
