---
id: T-0013
title: Tapo viewer: smoke.py real-camera check as one command
owner: senior-tester
status: done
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

Added sandbox/tapo-viewer/tools/smoke.py (stdlib, table + JSON summary, loopback URLs only, never contacts the camera or sends a password, --no-move, --save-frame refused inside repo, leak check true/false only), tests/test_smoke.py (25 tests against a fake http.server viewer), README 'Smoke check' section, MANUAL_TEST.md coverage list. Verified: python -W error unittest discover = 154 tests OK; node --test = 18 pass. Real run vs 127.0.0.1:8080 with movement: 18/18 PASS (first frame 2.5 s, 11.5 fps, PTZ pairs 200/200, home 501, leak false); --no-move: 12 PASS 1 SKIP. Limit: the user's viewer was not started by viewer.py so no server log was scanned (bodies only); pass --log to include one. No bugs found.

- 2026-11-30: closed by code-reviewer (.reviews/20261130-205827-pre-push-5c85494.html): smoke.py is stdlib-only, defaults to 127.0.0.1:8080 and prints a pass/fail table plus a JSON summary; it covers every listed check (status, JPEG frames with time-to-first-frame and fps, PTZ pairs plus stop and home, 415/400, people.js, --save-frame outside the repo), has a true/false-only leak check and --no-move, never sends a passwo
