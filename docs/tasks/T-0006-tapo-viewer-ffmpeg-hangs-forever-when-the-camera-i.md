---
id: T-0006
title: Tapo viewer: ffmpeg hangs forever when the camera is off or the host is wrong (no RTSP timeout)
owner: senior-developer
status: done
priority: P2
from: senior-tester
verify: senior-tester
milestone: 
requirements: 
brief: docs/design/sandbox-tapo-viewer.md
depends: 
---

## Context

Found in T-0002. With ffmpeg 9.1 on Windows, 'ffmpeg -rtsp_transport tcp -i rtsp://u:p@127.0.0.1:554/stream1' (connection refused) and a wrong or unreachable host never exit (still running after 25 s and after more than 3 minutes). video.build_command passes no timeout, so GET /stream.mjpg never answers (client timed out after 90 s) instead of returning 503 camera_unreachable, and the ffmpeg child stays until the server stops. Repro: TAPO_HOST=127.0.0.1 TAPO_CAM_IP=127.0.0.1 python sandbox/tapo-viewer/server.py --port 8081, then GET /stream.mjpg. Adding '-timeout 5000000' to the ffmpeg command made the same case exit in 5.5 s with 'Error number -138'. /api/status already shows camera_reachable=false in 1.5 s.

## Acceptance criteria

- [ ] GET /stream.mjpg against an unreachable or refusing host returns 503 with error camera_unreachable within about 10 s.
- [ ] No ffmpeg process remains after that request.
- [ ] A unit test covers the timeout option in build_command.

## Notes

<Constraints, hints, things not to do.>

## Result

Added '-timeout 5000000' (video.RTSP_TIMEOUT_US) before -i in video.build_command. Test: test_video.BuildCommandTests (failed first). Smoke on port 8091 with refusing host 127.0.0.1: GET /stream.mjpg -> 503 camera_unreachable in 5.6 s, ffmpeg process count unchanged (0 before/after). Suite 60 tests OK. Files: sandbox/tapo-viewer/video.py, tests/test_video.py. Not committed.
Verified by senior-tester 2026-11-30: build_command has -timeout 5000000 before -i (BuildCommandTests asserts value <= 5 s and position). Own repro on port 8093, TAPO_HOST/CAM_IP=127.0.0.1, ffmpeg on PATH: GET /stream.mjpg -> 503 camera_unreachable in 5.5 s; ffmpeg count 1 before and 1 after (user's viewer), none left by my run. All criteria met.
