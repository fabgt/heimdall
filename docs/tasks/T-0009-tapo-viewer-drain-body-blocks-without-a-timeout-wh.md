---
id: T-0009
title: Tapo viewer: _drain_body blocks without a timeout when the client never sends the announced body
owner: senior-developer
status: done
priority: P2
from: senior-tester
verify: senior-tester
milestone: 
requirements: 
brief: 
depends: 
---

## Context

Found verifying T-0005. server._drain_body() calls rfile.read(min(Content-Length,1024)); the handler has no socket timeout. A client that sends POST /api/ptz headers with Content-Length 500 (or 99999999999999999999) with the wrong Content-Type/Host/Origin and never sends the body gets no 415/403 and the handler thread waits forever (6 s observed with no reply; before T-0005 the reply was immediate). Localhost-only, daemon thread per connection, so low impact. Invalid, negative or missing Content-Length is fine (415 immediately). Repro: scratchpad repro by senior-tester; raw socket to a viewer on a free port.

## Acceptance criteria

- [ ] A raw-socket test: headers with Content-Length 500 and wrong Content-Type, no body sent, gets the 415 within 2 s (or the connection is closed by a server timeout) instead of hanging.
- [ ] T-0005 test test_early_reply_with_body_already_sent_is_readable still passes.

## Notes

<Constraints, hints, things not to do.>

## Result

server.py: new _read_body (socket timeout BODY_TIMEOUT=1 s) used by _drain_body and the JSON body read; _drain_body now sets close_connection unless the whole announced body was consumed (also invalid Content-Length), and 400/404/403/415 paths use it, so T-0011's close criterion is covered by the same code. Tests: StalledBodyTests (5) in test_server: 415/403/404 with unsent 500-byte or huge Content-Length body replies in <2 s, short JSON body gets 400 quickly, leftover bytes after an unread body are not parsed (single response, then close). test_early_reply_with_body_already_sent_is_readable still passes. Python suite 83 OK. Not committed.
Verified by senior-tester: StalledBodyTests (5) pass; live raw-socket on port 8095: 500-byte and 99999999999999999999 Content-Length with no body -> 415 in 1.0 s then close. test_early_reply_with_body_already_sent_is_readable passes. Full suite 97 OK x10.
