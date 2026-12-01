---
id: T-0022
title: Tapo viewer: person snapshots (1 s after detection, 5 s cooldown)
owner: senior-developer
status: done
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
Update (T-0023, 2026-12-01): the earlier remark that nothing deletes old snapshots is outdated. Snapshots older than 7 days (by modification time) are now deleted on each save, in addition to the 1000-file cap.
Update (T-0024, 2026-12-01): retention also runs once when the server starts, not only on each save, so old snapshots are deleted even if nobody is detected.

## Result

Verified by senior-tester at HEAD e736a54 (clean git archive copy): 183 sandbox tests OK (187 OK in the working tree with the unrelated redesign changes). Criteria 1-6 met: in-process end-to-end with fake stream and temp folder: POST persons=2 scheduled, file saved ~1 s later, POST within cooldown replied cooldown, POST after 5 s scheduled and saved; persons=0 ignored; successful POSTs not access-logged. git check-ignore confirms folder and person-x.jpg ignored. index.html at HEAD: reportDetection inside module script, called in tick(), before the closing script tag. Not verified: real camera, real browser/detector.
