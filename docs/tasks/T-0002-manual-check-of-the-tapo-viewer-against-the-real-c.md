---
id: T-0002
title: Manual check of the Tapo viewer against the real camera
owner: senior-tester
status: open
priority: P2
from: system-architect
verify: code-reviewer
milestone: 
requirements: 
brief: docs/design/sandbox-tapo-viewer.md
depends: T-0001, T-0004
---

## Context

Automated tests of T-0001 run without camera and ffmpeg; this checks the real behaviour once. Design: docs/design/sandbox-tapo-viewer.md.

## Acceptance criteria

- [ ] sandbox/tapo-viewer/MANUAL_TEST.md holds the checklist below with the result of one run on the real camera (date, camera model, pass/fail per item).
- [ ] Video appears within 5 s on stream1 and on stream2.
- [ ] Each of up, down, left, right moves the camera and it stops by itself; stop works; home either works or the UI reports 501/unsupported.
- [ ] Wrong password shows 'auth failed' in the UI; camera off or wrong IP shows 'unreachable'; ffmpeg removed from PATH shows 'ffmpeg missing'.
- [ ] Closing the browser tab and Ctrl+C on the server both leave no ffmpeg process running.
- [ ] The server is not reachable from another host on the LAN (bound to 127.0.0.1).
- [ ] Searching the console output and the browser responses (page, /api/status, error JSON) for the password finds nothing.
- [ ] Narrowed by the user (2026-11-30) after the code-reviewer's send-back: (a) wrong password -> 'auth failed' is covered by unit tests only, not on the real camera (account lockout risk); (b) the LAN check is the netstat listener check plus the hardcoded 127.0.0.1 bind and its unit test, no second-host attempt; (c) the user confirms the page wording for the 'camera unreachable' and 'ffmpeg missing' banners by eye; (d) the camera model is filled in MANUAL_TEST.md.

## Notes

Never write the real host, user or password into MANUAL_TEST.md or any committed file.

## Result

Run 2026-11-30 recorded in sandbox/tapo-viewer/MANUAL_TEST.md. Passed: status, stream1/stream2 video in 2.3 s, all PTZ calls (home 501), ffmpeg missing, graceful shutdown, tab close, 127.0.0.1-only listener, no password leak. FAILED: unreachable host makes /stream.mjpg hang (no ffmpeg timeout) -> T-0006. Not tested: wrong password (lockout risk). Needs user by eye: picture, physical movement, UI wording. Left in-progress until T-0006 is fixed, a re-run done and the user confirmed.
User confirmation (2026-11-30, by eye, browser on 127.0.0.1:8080): live video shows; up/down/left/right move the camera the correct way and stop on their own; home shows 'unsupported' without breaking the page. Remaining before review: re-run the unreachable-camera check once T-0006 is fixed, and record these confirmations in MANUAL_TEST.md.
2026-11-30 final: user confirmed by eye (video, up/down/left/right correct and self-stopping, home shows unsupported). Re-run after T-0006 fix: unreachable host (127.0.0.1 via env, port 8093) -> /stream.mjpg 503 camera_unreachable in 5.5 s, no ffmpeg left from my run. MANUAL_TEST.md updated. Not tested: wrong password on real camera (lockout risk; unit tests only), LAN access from another host, UI wording of errors (optional, listed in the file). Ready for code-reviewer.

- 2026-11-30: sent back by code-reviewer (.reviews/20261130-192921-pre-push-9af7fe8.html): MANUAL_TEST.md records the run, but the camera model is unfilled, 'wrong password shows auth failed' is NOT TESTED, the LAN check was only a netstat listener check (not from another host), and the UI wording for the unreachable and ffmpeg-missing errors is unconfirmed.
