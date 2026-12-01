---
id: T-0022
title: Tapo viewer: person snapshots (1 s after detection, 5 s cooldown)
owner: senior-developer
status: review
priority: P3
from: human
verify: senior-tester
milestone: 
requirements: 
brief: 
depends: 
---

## Context

User request: every time a person is detected, take a picture 1 s after the detection and wait 5 s before taking another one; store them in a dedicated folder that is never committed. Sandbox only, not part of the Heimdall spec.

## Acceptance criteria

- [ ] A detection with >= 1 person saves the current camera frame 1 s later to sandbox/tapo-viewer/snapshots/
- [ ] No other picture within 5 s after a save; detections while pending or in cooldown are dropped, not queued
- [ ] No fresh frame (older than 2 s) means nothing saved and no cooldown
- [ ] Snapshot folder and person-*.jpg are gitignored (git check-ignore confirms)
- [ ] POST /api/detection has the same Origin/Content-Type checks as /api/ptz; bad persons value gives 400
- [ ] Unit tests in tests/test_snapshots.py and DetectionTests in tests/test_server.py pass; README privacy note updated

## Notes

Timing logic in snapshots.py (injectable clock/timer). Not yet checked against the real camera; nothing deletes old snapshots.

## Result

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
