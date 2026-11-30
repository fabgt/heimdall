---
id: T-0008
title: Manual check of person detection against the real camera
owner: senior-tester
status: in-progress
priority: P2
from: system-architect
verify: code-reviewer
milestone: 
requirements: 
brief: docs/design/sandbox-tapo-viewer-person-detection.md
depends: T-0007, T-0013
---

## Context

Sandbox trial. Design: docs/design/sandbox-tapo-viewer-person-detection.md. Covers what the unittest suite can't: people.js logic (Node not installed), detection quality, toggle, CDN fallback, privacy.

## Acceptance criteria

- [ ] Results recorded in sandbox/tapo-viewer/MANUAL_TEST.md (date, browser and version, stream1/stream2), each step pass/fail
- [ ] 0 people in view: 'In view now' shows 0 for at least 30 s
- [ ] 1 person, then 2 people in view: count shows 1 then 2 within about 3 s, stays stable (no flicker) while they stand still for 30 s; Peak shows 2 and stays 2 after they leave and the count returns to 0
- [ ] 'Show boxes' unchecked hides the boxes while the count keeps updating; checked again shows boxes aligned with the people, also after resizing the window
- [ ] CDN blocked (DevTools request blocking for cdn.jsdelivr.net, then separately the model origin): counter shows 'Detection unavailable'; video, PTZ buttons and arrow keys still work
- [ ] Privacy: DevTools Network shows no requests besides /, /static/people.js, /stream.mjpg, /api/*, the two CDN scripts and the model files; no POST with frame data

## Notes

Don't commit images or video of people (AGENTS.md: no real customer data); write results as text only.
From the 642cd71 review: check in the user's browser whether the MJPEG <img> reports complete === true and fires load. If not, detection always shows 'no video' and the stream-error banner/backoff never resets after recovery.

## Result

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
