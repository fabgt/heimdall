---
id: T-0019
title: Tapo viewer: elegant page redesign with an original Heimdall logo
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

User request (2026-11-30): make the viewer page more elegant and add a logo, inspired by a reference picture: a slate blue-grey circle (about #4A5B68) with a pale grey (about #D3D8DC) emblem, HEIMDALL in thin, widely spaced geometric capitals, and a smaller widely spaced subtitle. The reference is the logo of another open-source project (Heimdall Application Dashboard), so its emblem must NOT be copied: only the palette, mood and typography style. User decisions: emblem = three thin concentric arcs like a rainbow bridge (Bifrost) over a small watchtower; system fonts only (no web font, no new dependency, no new external request); subtitle SURVEILLANCE CONSOLE.

## Acceptance criteria

- [ ] Original logo as inline SVG in index.html: a circular slate badge with the bridge arcs and a small watchtower in pale grey, HEIMDALL in thin wide-spaced capitals and SURVEILLANCE CONSOLE below; drawn with SVG shapes (no raster image, no font file); clearly different from the reference emblem (no winged or helmet figure); has role=img and an aria-label
- [ ] Same mark as the favicon via an inline data: URI (no new server route, no new file request)
- [ ] Page theme in the slate and pale-grey palette: a header with the logo, the video as the main panel with the detection overlay, and a side or bottom panel with the direction pad, stop, home, the person counter (In view now, Peak), the Show boxes toggle and the status banner; consistent spacing, rounded corners, subtle borders; text contrast of at least 4.5:1 (WCAG AA) for body text and error banners, with errors still clearly red or amber
- [ ] Works from 360 px wide (phone) to wide desktop: the panel moves under the video on narrow screens; the detection boxes still line up with the video at every size
- [ ] Keyboard: arrow keys and space still steer; visible focus outlines on every button and the toggle; the Retry button keeps working
- [ ] No behaviour change: every element ID and text the scripts and tests use is kept or the tests are updated in step; the PTZ, status, stream-retry and detection scripts keep their logic; the detection module stays isolated; no new external origin (only 127.0.0.1, cdn.jsdelivr.net, storage.googleapis.com)
- [ ] Tests: python -W error -m unittest discover -s sandbox/tapo-viewer/tests and node --test sandbox/tapo-viewer/tests/ pass; new checks that the logo SVG, aria-label and favicon are present and that the page references no font files or extra origins

## Notes

No web fonts, no npm, no build step, stdlib server unchanged unless strictly needed. Write files with the Write tool (see Known pitfalls in AGENTS.md). The user checks the look in the browser; describe the layout in the result note.
User decision (2026-12-01): theme changed from the slate/pale-grey palette to a Bifrost night theme matching a reference picture (colours and mood only): night indigo background with CSS starfield, purple haze and sunset glow; rainbow band under the header; gold/bronze borders, headings and buttons (#ffd98a text on #262252/#17163a); purple hover (#3a2a5e/#2a1f4a) and active (#6e2a63); logo recoloured (navy #151a3e badge, gold #e9bf62 ring and tower, arcs #e8604a/#f4c95a/#55aee0). Layout, IDs and scripts unchanged. This supersedes the slate palette in the criteria. Contrast re-measured (main session): body 13.84, muted 8.93, headings 9.37, buttons 10.85-12.82, hover 9.29, active 7.15, banner 15.73, error banner 10.28, focus outline 10.85-12.42; all above 4.5:1. Committed in 2f6e580. Headless Edge desktop screenshot checked; 360 px and live video not re-checked after the theme change.

## Result

Redesigned sandbox/tapo-viewer/static/index.html: slate/pale-grey theme, header with inline SVG badge (3 arcs, watchtower, HEIMDALL, SURVEILLANCE CONSOLE; role=img, aria-label) + wordmark, data: URI favicon, system fonts only. Desktop: video panel left, side column (Status, Pan/tilt, People) right. Under 820px: single column, panel under video. Scripts unchanged byte for byte; IDs and strings kept. Added 4 tests in tests/test_server.py IndexPageTests. Python suite 158 OK (-W error); node 18 pass. Not viewed in a browser.
Verified by senior-tester. Scripts: all 4 <script> blocks identical to HEAD; no element ID removed; only new external string is the SVG namespace inside the favicon data URI; no font files, no <image>. Contrast (WCAG): body 7.99, ink on panel 6.99, button text on #4A5B68 4.90 (hover #566876 only 4.02, active 5.18), header subtitle 5.70, banner 7.81, error banner 10.28, muted text 4.71 on panel and 5.39 on bg, focus outline 5.87 on bg and 3.59 on slate buttons. Python suite 158 OK with -W error, 3 runs. Node: 18 tests, 3 of 4 runs fully green; one run failed with a stream URL equal to the previous one (Date.now() millisecond collision in index.test.mjs line 77, a test written before T-0019; scripts and that test are unchanged by T-0019). 360 px: the main session screenshot at 390 px showed overflow, but headless Edge has a minimum window width of about 500 px, so the page was laid out wider than the screenshot. Re-checked with the page in a 360 px iframe (real 360 px viewport, media query active): single column, all cards fit, nothing clipped. Criterion met. Follow-ups, not criteria: (a) text inside the 56 px header badge and the favicon is unreadable and repeats the wordmark; consider arcs and tower only at small sizes. (b) With no video the video panel shrinks to a tiny broken-image icon; a fixed 16:9 placeholder would look intentional. (c) Button hover #566876 gives 4.02:1 for text, below 4.5; darken the hover or lighten the text.
