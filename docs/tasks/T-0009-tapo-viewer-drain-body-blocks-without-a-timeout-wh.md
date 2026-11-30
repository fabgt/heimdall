---
id: T-0009
title: Tapo viewer: _drain_body blocks without a timeout when the client never sends the announced body
owner: senior-developer
status: open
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

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
