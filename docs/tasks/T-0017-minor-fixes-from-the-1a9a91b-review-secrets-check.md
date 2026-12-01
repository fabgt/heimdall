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
- [ ] Added from the main merge review (.reviews/20261130-205018-pre-push-4fc9e19.html): (a) secrets_check: a UTF-16 or undecodable .env is not silently passed: it is detected and reported (behaviour per the user's answer on fail-open vs fail-closed); (b) the viewer's config.py reads .env with utf-8-sig so a BOM does not hide the first key; (c) onvif: Stop is not sent when ContinuousMove already failed on auth or reachability; (d) viewer.py forced stop on POSIX also ends ffmpeg children (process group); (e) nits: unused chained assignment in the BOM test; docs/design/sandbox-tapo-viewer-person-detection.md no longer says the Node tests don't exist. Tests for each.
- [ ] User decisions (2026-11-30): (1) secrets check fails closed on an unreadable .env (UTF-16, binary, undecodable): it blocks the commit with 'cannot read <file>: re-save it as UTF-8, or commit with SECRETS_CHECK=0', never printing content; tests for UTF-16 and binary .env. (2) The first RTSP auth failure on /stream.mjpg returns 401 auth_failed, like the cached ones (was 503); the page reads the error code, so it keeps working; tests updated.
- [ ] Added from the main merge review (.reviews/20261130-210710-pre-push-2d08e39.html): tools/tasks/tasks.py line 433 cuts a model's task note at 400 characters mid-word with no marker. Keep the 400 cap, but cut at a word boundary and append ' ... (see the review report)'; test in tools/tasks/tests; python -m unittest discover -s tools/tasks/tests passes.

## Notes

Stdlib only. Never read the real .env; temp repos only for the hook.

## Result

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
