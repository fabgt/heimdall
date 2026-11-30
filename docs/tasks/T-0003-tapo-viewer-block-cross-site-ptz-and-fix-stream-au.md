---
id: T-0003
title: Tapo viewer: block cross-site PTZ and fix stream auth-error race
owner: senior-developer
status: done
priority: P2
from: human
verify: senior-tester
milestone: 
requirements: 
brief: 
depends: 
---

## Context

Findings 1 and 2 from the senior-tester's verification of T-0001 (see its result note). Sandbox project; design note docs/design/sandbox-tapo-viewer.md.

## Acceptance criteria

- [ ] POST /api/ptz accepts only Content-Type application/json; anything else returns 415 and the camera is not moved
- [ ] POST /api/ptz rejects a request whose Origin header is present and is not the viewer's own origin (http://127.0.0.1:<port> or http://localhost:<port>) with 403; requests without Origin from non-browser clients still work
- [ ] The page's own PTZ calls keep working (they send application/json from the same origin)
- [ ] video.stream_frames joins the stderr reader thread (short timeout) before classifying the error, so a delayed '401 Unauthorized' stderr line yields auth_failed, not camera_unreachable
- [ ] New unit tests cover: text/plain POST -> 415, foreign Origin -> 403, same Origin -> OK, and the delayed-stderr race; the full suite passes without camera or ffmpeg

## Notes

Stdlib only. Don't change the 127.0.0.1 bind or the Host-header check. Never read the repo-root .env.

## Result

Changed sandbox/tapo-viewer/server.py (POST /api/ptz: 403 on foreign Origin, 415 unless application/json; no Origin allowed; page unchanged), video.py (join stderr drain thread, 2 s timeout, before classifying), tests/test_server.py (+5 tests; bad-body test now sends the JSON header), tests/test_video.py (+1 delayed-stderr test), README.md and design note route table. Tests first: 3 of 6 new failed before the fix. Verified: unittest discover -> 53 tests OK (was 47). Not committed. Finding 3 (home 502 vs 501) not addressed.
Verified by senior-tester. unittest discover: 53 tests OK. Live probes: Origin 403 for case variant, trailing slash, null, empty, other port, https, [::1]; 200 for own 127.0.0.1/localhost origin and no Origin. 415 for text/plain, form, none, application/jsonx; no camera call on any rejection. Stderr 401 delayed 0.5 s and 1.5 s gives auth_failed; normal path adds no delay (join only when no frame). test_bad_body_400 now sends the JSON header, assertions unchanged, not weakened. Residual (not blocking): duplicate Origin headers only first checked; stderr delay over 2 s still gives camera_unreachable; Finding 3 (home 502 vs 501) still open.
