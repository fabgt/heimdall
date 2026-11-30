// Drives the page's status/PTZ/stream-recovery script (the first classic <script>) with a fake DOM.
// The detection module (type=module) is deliberately not loaded here.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const html = fs.readFileSync(new URL("../static/index.html", import.meta.url), "utf8");
const m = html.match(/<script>([\s\S]*?)<\/script>/);
assert.ok(m, "classic script not found");

function setup(statusReply) {
  const el = () => ({ hidden: false, className: "", textContent: "", listeners: {}, src: "",
    addEventListener(t, f) { this.listeners[t] = f; }, onclick: null, dataset: {} });
  const banner = el(), img = el(), retry = el();
  retry.hidden = true;
  const timers = [];
  const fetches = [];
  const ctx = {
    document: {
      getElementById: (id) => ({ banner, video: img, retry }[id]),
      querySelectorAll: () => [],
      addEventListener() {},
    },
    fetch: async (url, opts) => {
      fetches.push(url);
      const reply = url === "/api/status" ? statusReply() : { status: 200, body: {} };
      return { ok: reply.status < 400, json: async () => reply.body };
    },
    setTimeout: (f, ms) => { timers.push({ f, ms }); return timers.length; },
    clearTimeout: () => {},
    setInterval: () => 0,
    Date,
  };
  ctx.window = ctx;
  vm.runInNewContext(m[1], ctx);
  return { banner, img, retry, timers, fetches, ctx };
}

const OK = { status: 200, body: { configured: true, ffmpeg: true, camera_reachable: true, ptz: "ok", stream: "stream1" } };
const flush = () => new Promise((r) => setImmediate(r));

test("stream error: asks /api/status, never opens a second stream", async () => {
  const p = setup(() => OK);
  await flush();
  p.fetches.length = 0;
  await p.img.listeners.error();
  assert.deepEqual(p.fetches, ["/api/status"]);
  assert.ok(!p.fetches.some((u) => u.startsWith("/stream.mjpg")));
});

test("auth failure: no automatic retry, retry button visible", async () => {
  const p = setup(() => ({ status: 200, body: { ...OK.body, ptz: "auth_failed" } }));
  await flush();
  const before = p.img.src;
  p.timers.length = 0;
  await p.img.listeners.error();
  assert.equal(p.timers.length, 0);
  assert.equal(p.img.src, before);
  assert.equal(p.retry.hidden, false);
  assert.equal(p.banner.className, "err");
});

test("other stream errors reload with exponential backoff, capped", async () => {
  const p = setup(() => ({ status: 200, body: { ...OK.body, camera_reachable: false } }));
  await flush();
  p.timers.length = 0;
  const delays = [];
  for (let i = 0; i < 8; i++) {
    await p.img.listeners.error();
    delays.push(p.timers[p.timers.length - 1].ms);
  }
  assert.deepEqual(delays.slice(0, 4), [2000, 4000, 8000, 16000]);
  assert.equal(Math.max(...delays), 30000);
  const before = p.img.src;
  p.timers[p.timers.length - 1].f();
  assert.notEqual(p.img.src, before);
  assert.ok(p.img.src.startsWith("/stream.mjpg"));
});

test("backoff resets after the stream loads", async () => {
  const p = setup(() => ({ status: 200, body: { ...OK.body, camera_reachable: false } }));
  await flush();
  p.timers.length = 0;
  await p.img.listeners.error();
  await p.img.listeners.error();
  p.img.listeners.load();
  await p.img.listeners.error();
  assert.equal(p.timers[p.timers.length - 1].ms, 2000);
});

test("status poll does not overwrite a stream error banner", async () => {
  const p = setup(() => OK);
  await flush();
  await p.img.listeners.error();
  assert.equal(p.banner.className, "err");
  const text = p.banner.textContent;
  await p.ctx.status();
  assert.equal(p.banner.className, "err");
  assert.equal(p.banner.textContent, text);
  p.img.listeners.load(); // stream recovered: the next poll may show Connected
  await p.ctx.status();
  assert.equal(p.banner.className, "");
  assert.match(p.banner.textContent, /^Connected/);
});

test("ptz value other than ok is shown in the error style", async () => {
  const p = setup(() => ({ status: 200, body: { ...OK.body, ptz: "unsupported" } }));
  await flush();
  assert.equal(p.banner.className, "err");
  assert.match(p.banner.textContent, /PTZ: unsupported/);
});

test("ptz command error sticks across status polls until a command succeeds", async () => {
  let ptzReply = { status: 502, body: { error: "camera_unreachable" } };
  const p = setup(() => OK);
  p.ctx.fetch = async (url) => {
    const r = url === "/api/status" ? OK : ptzReply;
    return { ok: r.status < 400, json: async () => r.body };
  };
  await p.ctx.ptz("up");
  assert.equal(p.banner.className, "err");
  await p.ctx.status();
  assert.equal(p.banner.className, "err");
  ptzReply = { status: 200, body: { ok: true } };
  await p.ctx.ptz("up");
  await p.ctx.status();
  assert.equal(p.banner.className, "");
});

test("stream auth failure (ptz fine): no automatic retry, Retry button, auth message", async () => {
  const p = setup(() => ({ status: 200, body: { ...OK.body, stream_state: "auth_failed" } }));
  await flush();
  const before = p.img.src;
  p.timers.length = 0;
  await p.img.listeners.error();
  assert.equal(p.timers.length, 0);
  assert.equal(p.img.src, before);
  assert.equal(p.retry.hidden, false);
  assert.equal(p.banner.className, "err");
  assert.match(p.banner.textContent, /Authentication failed/);
});

test("busy: shows the busy message and still retries with backoff", async () => {
  const p = setup(() => ({ status: 200, body: { ...OK.body, stream_state: "busy" } }));
  await flush();
  p.timers.length = 0;
  await p.img.listeners.error();
  assert.match(p.banner.textContent, /Too many streams/);
  assert.equal(p.timers.length, 1);
});

test("a hard error (camera unreachable) is not overwritten by the generic stream error", async () => {
  const p = setup(() => ({ status: 200, body: { ...OK.body, camera_reachable: false } }));
  await flush();
  await p.img.listeners.error();
  assert.match(p.banner.textContent, /Camera unreachable/);
  await p.ctx.status();
  assert.match(p.banner.textContent, /Camera unreachable/);
});

test("a ptz error is not overwritten by a stream error", async () => {
  const p = setup(() => OK);
  await flush();
  p.ctx.fetch = async (url) => ({ ok: url === "/api/status", json: async () => (url === "/api/status" ? OK.body : { error: "unsupported" }) });
  await p.ctx.ptz("up");
  await p.img.listeners.error();
  assert.match(p.banner.textContent, /Not supported/);
});
