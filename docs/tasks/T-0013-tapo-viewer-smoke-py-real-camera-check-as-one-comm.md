---
id: T-0013
title: Tapo viewer: smoke.py real-camera check as one command
owner: senior-tester
status: open
priority: P2
from: human
verify: code-reviewer
milestone: 
requirements: 
brief: 
depends: 
---

## Context

The real-camera checks of T-0002 (video frames and fps, each PTZ command with its opposite, home, shutdown, ffmpeg cleanup, credential-leak check) were rebuilt from scratch in temp files on each run. T-0008 needs them again, plus detection checks. AGENTS.md: scripts first.

## Acceptance criteria

- [ ] sandbox/tapo-viewer/tools/smoke.py, stdlib only, runs against a viewer URL (default http://127.0.0.1:8080) and prints a pass/fail table plus a JSON summary
- [ ] Checks: /api/status fields; /stream.mjpg yields real JPEG frames (SOI/EOI) with time-to-first-frame and fps; each PTZ direction followed by its opposite, stop and home with status codes; 415 and 400 on bad requests; the people.js route; optional --save-frame writes one frame to a path outside the repo
- [ ] Leak check: loads the configured credentials itself and reports only true/false whether any value appears in the response bodies and a given server log file; never prints them
- [ ] --no-move skips PTZ so it can run without moving the camera; never sends a wrong password to the camera
- [ ] Tests with a fake local viewer in sandbox/tapo-viewer/tests; README documents usage; MANUAL_TEST.md says which rows smoke.py covers

## Notes

Use viewer.py (its own task) to start a viewer if it exists; otherwise take a URL. Never list process command lines.

## Result

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
