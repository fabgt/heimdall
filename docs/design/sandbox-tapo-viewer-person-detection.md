# Sandbox: Tapo viewer, person detection (design note)

Status: agreed (user decisions, 2026-11-30) · Owner: system-architect · Scope: team trial, **not** part of the Heimdall spec (no milestone, requirement IDs, brief, ADR or schema). Extends [sandbox-tapo-viewer.md](sandbox-tapo-viewer.md).

## Goal

Show on the viewer page how many people the camera sees now, and the peak since the page was opened, with optional boxes around them.

## Decisions (user, fixed)

| Topic | Decision |
|---|---|
| Where detection runs | In the browser only: TensorFlow.js + COCO-SSD, class `person`, on frames of the same-origin MJPEG `<img>` (canvas not tainted). Runs only while the page is open. |
| Dependencies | Library and model from a CDN (approved). The server stays stdlib-only. No npm. |
| Counter | "In view now" + "Peak since page opened". No tracking, no total-visits. |
| Boxes | Drawn on an overlay canvas; a checkbox hides them (counting continues). |

## Design

```mermaid
flowchart LR
    IMG["img#video (/stream.mjpg)"] -->|every 500 ms| D[COCO-SSD detect]
    D --> L["people.js (pure logic):<br/>filter class+score, median, peak"]
    L --> UI[counter: now / peak]
    D --> O[overlay canvas: boxes]
    CDN[(cdn.jsdelivr.net)] -.->|tfjs + coco-ssd, SRI| D
    M[(model host, see below)] -.->|model.json + weights| D
```

| Point | Decision |
|---|---|
| Versions (pinned) | `@tensorflow/tfjs@4.22.0` (`dist/tf.min.js`), `@tensorflow-models/coco-ssd@2.2.3` (`dist/coco-ssd.min.js`), both from `https://cdn.jsdelivr.net/npm/...`, loaded as classic scripts in that order (coco-ssd uses the global `tf`). Exact version in the URL, never a range or `@latest`. If the developer finds a newer patch, pin that instead and record it in the README. |
| Subresource Integrity | jsDelivr supports SRI for fixed-version files: each `<script>` gets `integrity="sha384-..."` + `crossorigin="anonymous"`. Hash computed from the exact file (e.g. `openssl dgst -sha384 -binary \| openssl base64 -A`) and noted in the README. Model files (`model.json`, weight shards) are loaded by `fetch` inside the library: SRI is not possible there; accepted for the sandbox. |
| Model | `cocoSsd.load({base: "lite_mobilenet_v2"})`: smallest and fastest; accuracy is enough for a room camera. Default model host in coco-ssd 2.2.x is expected to be `https://storage.googleapis.com` (`tfjs-models/savedmodel/...`); the developer confirms the actual origin(s) in DevTools, including redirects, and records them in the README. |
| CSP | `server.py` sends **no** Content-Security-Policy today (checked 2026-11-30), so nothing must change to allow the CDN. Don't add one in this task (the page uses inline script; a CSP would need a refactor). If one is added later, the narrowest set is: `script-src 'self' https://cdn.jsdelivr.net` (+ a hash or nonce for inline script), `connect-src 'self' <model origin(s) confirmed above>`, `img-src 'self'`; and possibly `'wasm-unsafe-eval'` only if the WASM backend is used (not planned). |
| New static route | The pure logic lives in `static/people.js` (ES module). `server.py` gains `GET /static/people.js` only (fixed allowlist, no generic file serving, so no path traversal), `Content-Type: text/javascript; charset=utf-8` (module scripts require a JS MIME type). Same Host check as other routes. |
| Loop | `setTimeout` chain, **500 ms after the previous detection finished** (about 2 Hz; no pile-up on a slow machine). Skip a cycle when `document.hidden`, or when the image has no frame (`!img.complete \|\| img.naturalWidth === 0`). `requestAnimationFrame` not used: 60 Hz is far above need, and the stream is 10 fps. |
| Score and class | `detect(img, 20, 0.5)`, then keep `class === "person"` and `score >= 0.5` (filter repeated in `people.js`, so it is testable and model-independent). |
| Smoothing | "Now" = median of the last 5 raw counts (≈ 2.5 s window; integer, lower median for even lengths while filling). "Peak" = max of the **smoothed** count, so a one-frame false positive never sets the peak. History reset when the stream is lost (no frame); the counter then shows "no video" and keeps the peak. |
| Boxes | Overlay `<canvas>` absolutely positioned on the image, `pointer-events: none`, sized to the displayed image; boxes from the latest raw detections, scaled from `naturalWidth/Height` to the displayed size, with the score as a label. Checkbox "Show boxes" (on by default) hides the canvas; detection and counting continue. |
| Failure | Script load error (`onerror`, or `tf`/`cocoSsd` undefined), model load error, or model not loaded within 30 s, or 3 consecutive `detect` errors: stop the loop, clear the overlay, counter shows **"Detection unavailable"** with the reason in a `title`. Video, PTZ buttons, keyboard and status banner keep working: detection code runs in its own script with its own `try/catch` and never touches the PTZ/status code. The camera status banner is not reused for detection. |
| Privacy | Frames never leave the browser: no upload, no `fetch`/XHR with frame or detection data, no `localStorage`/`IndexedDB`, no server endpoint for detection. The only new network requests are the two CDN scripts and the model files. Stated in the README. |
| Load | One detection on `lite_mobilenet_v2` (WebGL backend) takes tens of ms on a typical laptop, so ~2 Hz uses a few % of a GPU. Without WebGL tf.js falls back to the CPU backend: slower, still works at 2 Hz. No extra camera stream: detection reads the existing `<img>`. |

### `static/people.js` (no DOM, no globals)

| Export | Behaviour |
|---|---|
| `filterPersons(predictions, minScore = 0.5)` | Keeps items with `class === "person"` and `score >= minScore`; tolerates missing fields (dropped). |
| `median(values)` | Median of integers; lower median for even length; `0` for empty. |
| `createCounter({window = 5} = {})` | Returns `{push(rawCount) -> {now, peak}, reset()}`; `reset()` clears the window, keeps the peak. |

## Tests

| What | How |
|---|---|
| Server: `/static/people.js` route (200, JS MIME type), other `/static/*` paths and traversal attempts 404, forbidden Host 403; no CSP header added | Existing stdlib `unittest` suite (`sandbox/tapo-viewer/tests/test_server.py`). |
| Page wiring: CDN URLs pinned to exact versions, each CDN `<script>` has `integrity="sha384-` and `crossorigin="anonymous"` | Cheap string checks on `static/index.html` in the same suite. |
| `people.js` logic | **Node is not installed** on this machine (`node --version` fails, 2026-11-30), so no `node:test` suite now, and no npm. Covered by the manual check (counts 0/1/2, stable count, peak). If Node is installed later, add `tests/people.test.mjs` with `node:test` (no packages). |
| Detection quality, toggle, CDN-blocked fallback, privacy | Manual check against the real camera (task below). |

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| CDN or model host down, blocked, or offline machine | No detection | "Detection unavailable"; video and PTZ unaffected (manual check blocks the CDN). |
| Model files not covered by SRI | Tampered model could give wrong counts (cannot run code: weights are data) | Accepted for the sandbox; pinned library version fixes the model URL. |
| Small or distant people, partial bodies, low light | Under-count | `stream1` gives the most pixels; threshold 0.5 can be tuned later; it is a trial. |
| Some browsers draw only the first frame of an MJPEG `<img>` | Count frozen | Checked in the manual check on the browser in use (Chrome/Edge expected fine). |
| Model files on Google Cloud Storage / redirects change | Load fails | Origin(s) recorded in the README; fallback message. |

## Tasks

| ID | Owner | Verifier | Depends | Title |
|---|---|---|---|---|
| T-0007 | senior-developer | senior-tester | none | Tapo viewer: in-browser person detection with counter |
| T-0008 | senior-tester | code-reviewer | T-0007 | Manual check of person detection against the real camera |

Acceptance criteria are in the task files (`python tools/tasks/tasks.py list`).
