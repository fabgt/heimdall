---
id: T-0007
title: Tapo viewer: in-browser person detection with counter
owner: senior-developer
status: done
priority: P2
from: system-architect
verify: senior-tester
milestone: 
requirements: 
brief: docs/design/sandbox-tapo-viewer-person-detection.md
depends: 
---

## Context

Sandbox trial, no milestone/requirements. Design: docs/design/sandbox-tapo-viewer-person-detection.md. Detection runs in the browser only (TF.js + COCO-SSD from jsDelivr, approved dependency); server stays stdlib-only; no npm.

## Acceptance criteria

- [ ] static/index.html loads @tensorflow/tfjs and @tensorflow-models/coco-ssd from cdn.jsdelivr.net with exact pinned versions (no ranges, no @latest), each script tag has integrity="sha384-..." and crossorigin="anonymous"; versions, hashes and the confirmed model origin(s) are recorded in sandbox/tapo-viewer/README.md
- [ ] Pure logic in static/people.js (ES module, no DOM, no globals) exporting filterPersons(predictions, minScore=0.5), median(values) and createCounter({window=5}) with push(raw)->{now, peak} and reset(), behaving as specified in the design note (class person, score >= 0.5, median of last 5, peak = max of smoothed count, reset keeps peak)
- [ ] server.py serves GET /static/people.js with Content-Type text/javascript; charset=utf-8; any other /static/* path, including traversal attempts, returns 404; non-local Host returns 403; no Content-Security-Policy header is added; covered by new tests in tests/test_server.py
- [ ] tests/test_server.py also checks index.html: pinned CDN versions and integrity + crossorigin on each CDN script
- [ ] Page shows 'In view now' and 'Peak since page opened'; detection loop runs about every 500 ms after the previous detection finished, skips when the tab is hidden or no frame is shown; shows 'no video' and resets the window (not the peak) when the stream is lost
- [ ] Overlay canvas draws boxes with score around persons, aligned with the displayed image at any window size; a 'Show boxes' checkbox (on by default) hides them while counting continues
- [ ] If a CDN script or the model fails to load (or takes > 30 s), or detect fails 3 times in a row, the counter shows 'Detection unavailable' and video, PTZ buttons, keyboard and status banner still work
- [ ] Privacy: no frame or detection data leaves the browser (no fetch/XHR/storage of it, no new server endpoint besides /static/people.js); README states it
- [ ] python -m unittest discover -s sandbox/tapo-viewer/tests passes; server stays stdlib-only

## Notes

Node is not installed: no node:test suite in this task, people.js logic is covered by the manual check task. Don't edit the inline PTZ/status script beyond what is needed; detection code in its own script with its own try/catch.

## Result

Added static/people.js (filterPersons, median, createCounter), GET /static/people.js route (exact-match, JS MIME, Host check, no CSP), index.html counter UI + overlay boxes + 'Show boxes' + fallback in a separate module script with own try/catch, pinned CDN scripts with SRI. Tests: tests/test_server.py (StaticTests, IndexPageTests) 69 unittest pass; tests/people.test.mjs 7 node:test pass (node v26.13.1). Versions: tfjs 4.22.0, coco-ssd 2.2.3 (jsDelivr latest tags 2026-11-30); SRI sha384 computed from files fetched from the pinned jsDelivr URLs, in README. Model origin from coco-ssd source: https://storage.googleapis.com/tfjs-models/savedmodel/ssdlite_mobilenet_v2/model.json; NOT confirmed in a browser (redirects/other origins): to confirm in T-0008. Not done: no browser run of the page (UI untested visually). Not committed.
Verified by senior-tester 2026-11-30. unittest 69 OK; node --test 7/7 pass. SRI re-downloaded from the exact index.html URLs: both sha384 match index.html and README. Route exact-match, JS MIME, Host 403, no CSP, traversal 404 (tested). people.js matches design; detection code isolated (own module script + try/catch, no fetch/XHR/storage). For T-0008 (needs browser): real counts, overlay alignment at resize, model origin in DevTools, CDN-blocked fallback, SRI-mismatch onerror path, MJPEG img.complete behaviour for the no-video check.
