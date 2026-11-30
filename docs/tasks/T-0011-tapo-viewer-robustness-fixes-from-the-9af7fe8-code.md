---
id: T-0011
title: Tapo viewer: robustness fixes from the 9af7fe8 code review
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

Code-review findings on 9af7fe8 (report .reviews/20261130-192921-pre-push-9af7fe8.html), all minor or nit. Related: T-0009 (drain without a time limit), same code area.

## Acceptance criteria

- [ ] GET /stream.mjpg and /api/status reject requests with a Sec-Fetch-Site header other than same-origin or none (403), and the number of concurrent ffmpeg processes is capped (e.g. 2); excess requests get 503 busy
- [ ] onvif: a malformed GetSystemDateAndTime (missing field, non-integer) raises OnvifError, and the client gets a JSON error, not a dropped connection
- [ ] 400 and 404 POST paths set close_connection whenever the announced body was not fully read, so leftover bytes are never parsed as a new request
- [ ] index.html: the stream-error path no longer opens an unread second stream; it gets the error code from /api/status (or a non-streaming probe) and reloads the img with backoff
- [ ] index.html: the status poll doesn't overwrite a stream or PTZ error banner; ptz values other than ok show in the error style
- [ ] video.FrameSplitter keeps a trailing 0xFF so a SOI split across reads is not lost
- [ ] Unit tests for each server and python fix; both suites pass

## Notes

Run after T-0007, which also edits index.html and server.py. Stdlib only. Don't touch port 8080 (the user's viewer).

## Result

server.py: Sec-Fetch-Site check (403 forbidden_site unless same-origin/none/absent) on GET /api/status and /stream.mjpg; App.max_streams=2 via BoundedSemaphore, excess gets 503 busy, slot released on end/failed start/disconnect; 400/404 close_connection comes from T-0009's _drain_body/_read_body (same code, consistent). onvif.py: malformed GetSystemDateAndTime (missing/empty/non-integer/out-of-range) raises OnvifError (inside the auth retry it surfaces as auth_failed JSON). video.py: FrameSplitter keeps a trailing 0xFF. index.html: stream error asks /api/status (no second stream), auth failure/not configured/no ffmpeg are not retried (Retry button), other errors reload with 2 s..30 s backoff, status poll no longer overwrites stream/PTZ error banners (sticky until load or a successful PTZ), ptz != ok shown in error style; detection module untouched. Tests: FetchMetadataTests(3), StreamCapTests(2), MalformedCameraTimeTests(1) in test_server; MalformedTimeTests(5) in test_onvif; 3 splitter tests in test_video; new tests/index.test.mjs (7, fake-DOM run of the page script). Not committed.
Verified by senior-tester: all 7 criteria checked. Live smoke (port 8095): Sec-Fetch-Site same-origin/none/absent allowed, cross-site/same-site 403 forbidden_site on /api/status and /stream.mjpg. StreamCapTests (cap 2, 503 busy, slot released on disconnect and failed start), malformed time, splitter, and index.test.mjs (7, meaningful: asserts no second stream fetch, no timers on auth fail, backoff 2/4/8/16..30 s, sticky banner) pass. Python 97 OK x10; node --test 14 pass.
