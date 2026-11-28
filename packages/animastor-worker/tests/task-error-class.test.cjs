// ======================================================
// animastor-worker — error report structured class (bundle 2.2.3, 2026-11-02)
// ======================================================
// GPU retry policy (owner decision 2026-11-02): the error report carries the
// optional `error_class` (deterministic | transient | oom) and `comfy_status`
// next to the `reason` text. Bundle 3.0.0: protocol 3 only — the report goes
// to the task's error_url (backend, Bearer upload_token), never to the hub.
// Spawns worker.cjs against a fake ComfyUI and a fake hub (/v3/task/next) that
// also serves error_url:
//   · ComfyUI accepts the prompt, history reports execution_error
//     «CUDA out of memory» → error_class "oom", reported right away (no
//     polling until the result timeout);
//   · another execution error → error_class null (backend: unknown, no retry);
//   · ComfyUI /prompt answers 500 → error_class "transient", comfy_status 500.

const { spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');
const { describe, it, expect } = require('./harness.cjs');

const BUNDLE_DIR = path.join(__dirname, '..', 'worker');

function copyBundle() {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'worker-errclass-'));
    for (const f of fs.readdirSync(BUNDLE_DIR)) {
        if (f === 'node_modules' || f === '.env') continue;
        fs.copyFileSync(path.join(BUNDLE_DIR, f), path.join(tmp, f));
    }
    return tmp;
}

function listen(handler) {
    return new Promise((resolve) => {
        const srv = http.createServer(handler);
        srv.listen(0, '127.0.0.1', () => resolve(srv));
    });
}

function readBody(req) {
    return new Promise((resolve) => {
        let b = '';
        req.on('data', (c) => { b += c; });
        req.on('end', () => resolve(b));
    });
}

async function fakeComfy(mode) {
    return listen(async (req, res) => {
        if (req.url === '/system_stats') {
            res.writeHead(200, { 'Content-Type': 'application/json' });
            return res.end('{"system":{},"devices":[]}');
        }
        if (req.url === '/prompt' && req.method === 'POST') {
            await readBody(req);
            if (mode.promptStatus) {
                res.writeHead(mode.promptStatus, { 'Content-Type': 'text/html' });
                return res.end('<html>upstream error</html>');
            }
            res.writeHead(200, { 'Content-Type': 'application/json' });
            return res.end('{"prompt_id":"p-1","number":1,"node_errors":{}}');
        }
        if (req.url === '/history/p-1') {
            res.writeHead(200, { 'Content-Type': 'application/json' });
            return res.end(JSON.stringify({ 'p-1': {
                outputs: {},
                status: { status_str: 'error', completed: false, messages: [
                    ['execution_start', { prompt_id: 'p-1' }],
                    ['execution_error', { prompt_id: 'p-1', node_type: 'KSampler',
                        exception_type: mode.exceptionType, exception_message: mode.exceptionMessage }],
                ] },
            } }));
        }
        res.writeHead(404); res.end();
    });
}

async function fakeHub(state) {
    const srv = await listen(async (req, res) => {
        const body = await readBody(req);
        if (req.url.startsWith('/v3/task/next')) {
            res.writeHead(200, { 'Content-Type': 'application/json' });
            const task = state.tasks.shift();
            if (task) {
                const base = `http://127.0.0.1:${srv.address().port}/internal/gen/jobs/${task.job_id}`;
                task.upload_url = `${base}/result?attempt=1`;
                task.error_url = `${base}/error?attempt=1`;
            }
            return res.end(JSON.stringify(task ? { task } : { task: null }));
        }
        if (req.method === 'POST' && /^\/internal\/gen\/jobs\/[^/]+\/error/.test(req.url)) {
            state.auth.push(req.headers.authorization);
            state.errors.push(JSON.parse(body || '{}'));
            res.writeHead(200, { 'Content-Type': 'application/json' });
            return res.end('{"ok":true}');
        }
        if (req.url === '/v3/beacon') {
            res.writeHead(200, { 'Content-Type': 'application/json' });
            return res.end('{"cancel":[]}');
        }
        state.other.push(`${req.method} ${req.url.split('?')[0]}`);
        res.writeHead(404); return res.end();
    });
    return srv;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, ms) {
    const end = Date.now() + ms;
    while (Date.now() < end) { if (fn()) return true; await sleep(100); }
    return fn();
}

async function runOnce(mode) {
    const comfy = await fakeComfy(mode);
    const hubState = {
        errors: [], auth: [], other: [],
        tasks: [{ job_id: '7c0d9a3e-3333-4222-8333-444455556666', attempt: 1, kind: 'scene_image', protocol_version: 3,
            upload_token: 'v1.1999999999.errclass-token',
            params: { '9': { class_type: 'SaveImage', inputs: {} } } }],
    };
    const hub = await fakeHub(hubState);
    const dir = copyBundle();
    const out = { text: '' };
    const child = spawn(process.execPath, ['worker.cjs'], {
        cwd: dir,
        env: {
            PATH: process.env.PATH, HOME: dir,
            ANIMASTOR_WORKER_TOKEN: 'wrk.errclass.test',
            WORKER_TYPE: 'image', WORKER_ID: 'errclass-worker',
            ANIMASTOR_API_URL: 'http://127.0.0.1:1/api/v1',
            TASK_SLEEP_MS: '200', WORKER_JOURNAL_DIR: path.join(dir, 'journal'),
            COMFY_INPUT_DIR: path.join(dir, 'ComfyUI', 'input'),
            COMFY_OUTPUT_DIR: path.join(dir, 'ComfyUI', 'output'),
            COMFY_URL: `http://127.0.0.1:${comfy.address().port}`,
            HUB_URL: `http://127.0.0.1:${hub.address().port}`,
            // A result-timeout fallback would show up as "Timeout waiting result".
            RESULT_TIMEOUT_MS: '60000',
        },
    });
    child.stdout.on('data', (d) => { out.text += d; });
    child.stderr.on('data', (d) => { out.text += d; });
    try {
        const ok = await until(() => hubState.errors.length >= 1, 15000);
        return { ok, err: hubState.errors[0], auth: hubState.auth[0], other: hubState.other, out: out.text };
    } finally {
        child.kill('SIGKILL');
        comfy.close(); hub.close();
        fs.rmSync(dir, { recursive: true, force: true });
    }
}

describe('worker — error report error_class (2.2.3; error_url since 3.0.0)', () => {
    it('CUDA OOM execution error → error_class oom, reported without waiting for the result timeout', async () => {
        const t0 = Date.now();
        const r = await runOnce({ exceptionType: 'torch.cuda.OutOfMemoryError', exceptionMessage: 'CUDA out of memory. Tried to allocate 2.00 GiB' });
        expect.ok(r.ok, `no error report: ${r.out.slice(-800)}`);
        expect.equal(r.auth, 'Bearer v1.1999999999.errclass-token', 'error_url with the upload token');
        expect.deepEqual(r.other, [], 'no protocol-2 hub calls');
        expect.equal(r.err.error_class, 'oom');
        expect.include(r.err.reason, 'ComfyUI execution error');
        expect.include(r.err.reason, 'CUDA out of memory');
        expect.equal(r.err.comfy_status, undefined);
        expect.ok(Date.now() - t0 < 15000, 'reported before the 60 s result timeout');
    });

    it('other execution error → error_class null (backend: unknown → no retry)', async () => {
        const r = await runOnce({ exceptionType: 'RuntimeError', exceptionMessage: 'shape mismatch' });
        expect.ok(r.ok, `no error report: ${r.out.slice(-800)}`);
        expect.equal(r.err.error_class, null);
        expect.include(r.err.reason, 'RuntimeError: KSampler: shape mismatch');
    });

    it('ComfyUI /prompt HTTP 500 → error_class transient, comfy_status 500', async () => {
        const r = await runOnce({ promptStatus: 500 });
        expect.ok(r.ok, `no error report: ${r.out.slice(-800)}`);
        expect.equal(r.err.error_class, 'transient');
        expect.equal(r.err.comfy_status, 500);
        expect.include(r.err.reason, 'Invalid JSON from ComfyUI');
    });
});
