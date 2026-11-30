---
id: T-0007
title: Tapo viewer: in-browser person detection with counter
owner: senior-developer
status: open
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

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
