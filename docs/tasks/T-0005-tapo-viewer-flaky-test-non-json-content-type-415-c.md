---
id: T-0005
title: Tapo viewer: flaky test_non_json_content_type_415 (connection reset on unread body)
owner: senior-developer
status: done
priority: P3
from: senior-tester
verify: senior-tester
milestone: 
requirements: 
brief: 
depends: 
---

## Context

Seen ~2 in 18 full-suite runs on Windows (found while verifying T-0004; unrelated to it). test_server.PtzTests.test_non_json_content_type_415 fails with ConnectionAbortedError WinError 10053 in conn.getresponse(). Cause (race): server.py sets close_connection and replies 415/403 without reading the request body; if the socket closes with unread data the OS sends RST before the client reads the response. Not a timing/port issue. Likely same risk for the 403 path.

## Acceptance criteria

- [ ] Server drains (bounded, e.g. up to 1024 bytes of Content-Length) or lingers before closing on early 403/415 replies, or the test client tolerates it without hiding real failures
- [ ] Full suite passes 30 consecutive runs

## Notes

<Constraints, hints, things not to do.>

## Result

server.py: new _drain_body() (reads up to 1024 bytes of Content-Length) used before the early 403 (host, origin) and 415 replies and the 404 path. New test test_early_reply_with_body_already_sent_is_readable (raw socket: headers, 0.3 s pause, then body) failed 10/10 before the fix and passes after; it reproduces the RST deterministically. Full suite 60 tests OK, 30/30 consecutive runs passed. Files: sandbox/tapo-viewer/server.py, tests/test_server.py. Not committed.
Verified by senior-tester 2026-11-30: suite 15/15 consecutive runs OK (60 tests each). New test uses a raw socket, fails on early close or reset, asserts status line for 415 and 403; does not swallow errors. Drain is bounded in bytes (1024), invalid/negative/missing Content-Length OK, body over 1024 gets the reply. Weakness: no time bound when the client never sends the body (no reply, handler waits) -> filed as a follow-up task, P3 localhost only. Criteria met.
