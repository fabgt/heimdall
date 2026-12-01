---
id: T-0020
title: Tapo viewer node test index.test.mjs flaky: stream URL cache-buster collides within one millisecond
owner: senior-tester
status: open
priority: P2
from: senior-tester
verify: code-reviewer
milestone: 
requirements: 
brief: 
depends: 
---

## Context

In sandbox/tapo-viewer/tests/index.test.mjs, test 'other stream errors reload with exponential backoff, capped' (line ~77) asserts img.src changes after a retry, but the URL uses ?t=Date.now(); two calls in the same ms give the same URL. Failed 1 of 4 runs on node v26 during T-0019 verification. Not caused by T-0019. Fix in the test by stubbing Date.now to advance, not by weakening the assertion.

## Acceptance criteria

- [ ] node --test sandbox/tapo-viewer/tests/ passes 20 runs in a row
- [ ] The assertion that the stream URL changes stays in place

## Notes

<Constraints, hints, things not to do.>

## Result

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
