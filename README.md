<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT" />
  <img src="https://img.shields.io/badge/Node.js-%3E%3D18-339933?logo=node.js&logoColor=white" alt="Node.js" />
</p>

<h1 align="center">Animastor Worker</h1>

<p align="center">
  <strong>GPU worker bundle for the Animastor platform</strong><br/>
  Private / shared / system compute agents that run image, audio, and video generation via ComfyUI.
</p>

---

## About

This repository is the **worker** component of Animastor. Workers poll the GPU hub for
jobs and execute generation pipelines (TTS, Stable Diffusion, LTX video) through ComfyUI.
The distributable artifact is the zero-dependency Node.js bundle in
`packages/animastor-worker/worker/` (`animastor-worker@3.0.0`, protocol 3 only).

## Repository layout

```
animastor-worker/
├── packages/
│   └── animastor-worker/   # Worker runtime bundle + tests + tools
│       ├── worker/         # canonical worker bundle (worker.cjs, worker-logs.cjs, …)
│       └── tests/          # test suite
├── docker/worker/          # Dockerfile + entrypoint for the worker image
├── docs/architecture/      # historical worker docs (phase audits)
└── LICENSE
```

## Development

```bash
cd packages/animastor-worker
npm test                     # run the worker test suite (no dependencies)
```

Building the worker image (from the repository root):

```bash
docker build -t animastor-worker -f docker/worker/Dockerfile docker/worker
```

## Related repositories

Animastor is split into separate repositories:

- [animastor-backend](https://github.com/Animastor/animastor-backend) — API server + orchestration
- [animastor-web](https://github.com/Animastor/animastor-web) — responsive web client
- [animastor-android](https://github.com/Animastor/animastor-android) — native Android client
- [animastor-gpu-hub](https://github.com/Animastor/animastor-gpu-hub) — GPU task dispatcher

The worker talks to the hub relay over protocol 3 only (bundle 3.0.0 removed
Job Protocol v2); the contract is documented in animastor-docs,
`architecture/ORCHESTRATION_V2.md` §8. Version history: [CHANGELOG.md](CHANGELOG.md).

## License

This project is licensed under the [MIT License](LICENSE).
