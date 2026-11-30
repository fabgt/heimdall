---
id: T-0016
title: Tapo viewer: cache and report stream auth failures; review fixes from 642cd71
owner: senior-developer
status: done
priority: P1
from: human
verify: senior-tester
milestone: 
requirements: 
brief: 
depends: 
---

## Context

Code review of 642cd71 (report .reviews/20261130-201237-pre-push-642cd71.html): changes-requested, 1 major, 1 minor, 3 nits. The major matches the senior-tester's residual finding on T-0010/T-0011. The new /api/status field is an additive change to the sandbox's own server-to-page API (consumers ignore unknown fields).

## Acceptance criteria

- [ ] Major: an RTSP auth failure (ffmpeg 401/unauthorized) is cached for 60 s with the same key as the ONVIF cache (host, user, password); while cached, /stream.mjpg returns 401 auth_failed without starting ffmpeg
- [ ] Major: /api/status gains an additive field (e.g. stream: ok|auth_failed|unreachable|unknown) from the last stream outcome; the page stops retrying when it reports auth_failed and shows the Retry button, just as for ptz auth_failed
- [ ] Minor: the 'busy' (503) state can be shown on the page, and a specific stream error is not overwritten by a generic one
- [ ] Nits: the README lists both Node test files; the time_now_response chain in the tests is rewritten as intended; the invalid escape sequence in a test path string is fixed (no DeprecationWarning/SyntaxWarning)
- [ ] Unit tests for each fix; Python suite passes 10 runs in a row; node --test passes

## Notes

Never test a wrong password against the real camera. Stdlib only. Don't touch ports 8080-8082. The reviewer's question on whether an MJPEG <img> reports complete/load in Chrome/Firefox belongs to T-0008 (browser check).

## Result

server.py: RTSP auth failure cached 60 s (same key host/user/password, same TTL and injectable clock as the ONVIF cache, separate slot so a PTZ success does not erase it); /stream.mjpg answers 401 auth_failed without starting ffmpeg while an RTSP or ONVIF failure is cached; additive /api/status field stream_state (ok|auth_failed|unreachable|busy|unknown; named stream_state because 'stream' already holds the profile name). First failure still 503 (existing behaviour). index.html: no retry on stream_state auth_failed (Retry button, auth message); busy shown and retried with backoff; hard errors and PTZ errors no longer overwritten by the generic stream error. README: both Node test files, status field. Tests: 6 new in test_server.py (StreamAuthFailureTests), 4 new in index.test.mjs; time_now_response rewritten, raw string for the path. Verified: python -W error unittest 104 OK; node --test 18 pass.
senior-tester verified: python -W error unittest 129 tests OK x10; node --test 18 pass. RTSP 401 cache, separate slot, 401 without ffmpeg, status stream_state additive, page logic, README, nits all confirmed in code and tests.
