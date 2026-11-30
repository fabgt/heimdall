---
id: T-0017
title: Minor fixes from the 1a9a91b review (secrets check, stream_state, viewer.py on POSIX)
owner: senior-developer
status: open
priority: P3
from: human
verify: senior-tester
milestone: 
requirements: 
brief: 
depends: 
---

## Context

Code review of 1a9a91b (report .reviews/20261130-204732-pre-push-1a9a91b.html): verdict ok, 4 minor, 1 nit. The AGENTS.md U+FEFF finding was fixed by the main session before the merge. Open questions for the user are in the report.

## Acceptance criteria

- [ ] secrets_check: an unclosed quote no longer swallows later keys up to the next quote character; it falls back to a single-line value; test added
- [ ] secrets_check: the ignore marker after a closing quote requires the '#' as documented; test added
- [ ] server: stream_state reports the last real outcome after the auth TTL expires (not the pre-failure value), e.g. 'unknown' until the next stream attempt; test added
- [ ] viewer.py on POSIX: no signal is sent to a recorded PID unless its process start time matches (via /proc/<pid>/stat on Linux), or the tool refuses on non-Windows; documented in the README
- [ ] All suites pass: sandbox Python (-W error) and node, .githooks

## Notes

Stdlib only. Never read the real .env; temp repos only for the hook.

## Result

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
