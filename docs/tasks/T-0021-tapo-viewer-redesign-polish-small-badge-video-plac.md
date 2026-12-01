---
id: T-0021
title: Tapo viewer: redesign polish (small badge, video placeholder, hover contrast)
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

Follow-up to T-0019 (done). Found in the main session's headless Edge screenshots and the senior-tester's contrast check; none fails a T-0019 criterion. Screenshots in the session scratchpad (desktop.png, iframe360.png).

## Acceptance criteria

- [ ] At small sizes (the 56 px header badge and the favicon) the mark shows only the bridge arcs and the tower, without lettering; the lettered badge is kept where it is large enough to read, or dropped if unused
- [ ] With no video, the video panel keeps a 16:9 placeholder (dark, with a short centred message such as 'No video' or the current error), instead of shrinking to a broken-image icon with alt text; with video, the layout and the detection overlay alignment are unchanged
- [ ] Button text on the hover colour reaches at least 4.5:1 contrast (now 4.02:1)
- [ ] No script behaviour change; no new external origin; both suites pass (python -W error, node --test)

## Notes

To check widths below 500 px, render the page in an iframe of the target width; headless Edge cannot shrink its window below about 500 px.

## Result

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
