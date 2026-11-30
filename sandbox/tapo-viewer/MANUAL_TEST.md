# Manual test: Tapo viewer against the real camera (T-0002)

Run: 2026-11-30, by senior-tester (agent), scripted from the terminal, `ffmpeg 9.1`, server on 127.0.0.1:8080.
Camera: Tapo pan/tilt camera at `<camera>` (the exact model is not reported by the viewer; user to fill in: ______).
Credentials and host are never written here. The password check compared the value from `.env` against all server logs and response bodies without printing it.

Result legend: PASS, FAIL, NOT TESTED, USER (needs confirmation by eye, not marked passed).

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | `/api/status` on the real camera | PASS | `ffmpeg: true, configured: true, camera_reachable: true, ptz: ok` |
| 2a | stream1: valid MJPEG, video within 5 s | PASS | HTTP 200 `multipart/x-mixed-replace`; first JPEG after 2.3 s; 41 frames in 6 s (6.8 fps; ffmpeg is set to 10 fps) |
| 2b | stream2: same | PASS | first JPEG after 2.3 s; 45 frames in 6 s (7.5 fps), smaller frames (1.6 MB vs 8.9 MB total) |
| 2c | Picture seen in browser | PASS (user) | user confirmed by eye 2026-11-30: live video shows |
| 3 | PTZ up, then down | PASS (HTTP) | 200 / 200 |
| 3 | PTZ down, then up | PASS (HTTP) | 200 / 200 |
| 3 | PTZ left, then right | PASS (HTTP) | 200 / 200 |
| 3 | PTZ right, then left | PASS (HTTP) | 200 / 200 |
| 3 | PTZ stop | PASS (HTTP) | 200 |
| 3 | PTZ home | PASS | 501 `{"error":"unsupported"}` (allowed by the acceptance criteria); user confirmed the UI shows "unsupported" and the page keeps working |
| 3 | Content-Type other than JSON / unknown direction | PASS | 415 / 400 |
| 3 | Camera physically moves the right way, stops by itself | PASS (user) | user confirmed by eye 2026-11-30: up, down, left, right move the correct way and stop on their own |
| 4a | Camera off / wrong host: `/api/status` | PASS | host overridden to 127.0.0.1: `camera_reachable: false, ptz: unreachable` in 1.5 s |
| 4b | Camera off / wrong host: `/stream.mjpg` returns `camera_unreachable` | PASS (re-run) | first run FAILED (no answer in 90 s, T-0006). Re-run 2026-11-30 after the fix (`-timeout 5000000`): host overridden to 127.0.0.1 via environment, port 8093: 503 `{"error":"camera_unreachable"}` after 5.5 s; ffmpeg process count 1 before and 1 after (the user's own viewer), none left from this run |
| 4c | ffmpeg missing from PATH | PASS | `/api/status` `ffmpeg: false`; `/stream.mjpg` 503 `{"error":"ffmpeg_missing"}` |
| 4d | Wrong password shows "auth failed" | NOT TESTED | deliberately skipped: repeated failures can lock the camera account. Covered by unit tests only |
| 4e | UI text for these errors | USER | the JSON codes are verified; how the page words them needs a look in the browser |
| 5a | Ctrl+C equivalent (CTRL_BREAK to the process group), server stream1 | PASS | exit code 0; ffmpeg count 0; port 8080 no longer listening |
| 5b | Same after stream2 | PASS | exit code 0; ffmpeg 0; port free |
| 5c | Closing the tab (client disconnect) kills ffmpeg | PASS | ffmpeg 1 while open, 0 within 3 s after the client closed; server still running |
| 6 | LAN: listener only on 127.0.0.1 | PASS | netstat shows `127.0.0.1:8080` LISTENING only, no 0.0.0.0 listener. A check from a second host was not made |
| 7 | Password not in server logs or responses | PASS | False for 5 server logs and for all response bodies (page, `/api/status`, PTZ replies, error JSON) |

## Rows covered by `tools/smoke.py` (T-0013)

`python sandbox/tapo-viewer/tools/smoke.py [--no-move]` repeats these rows in one command (see README, "Smoke check"):
1 (status), 2a (frames, time to first frame, fps; stream1 or whichever the viewer runs), 3 (PTZ each direction with its opposite, stop,
home, 415/400; the HTTP part only), 7 (credential leak in bodies and a given log file). With `--no-move` row 3 is skipped except 415/400.
Not covered, still manual or by other tools: 2b (stream2: start the viewer with `--stream stream2`), 2c, 3 "camera physically moves" (USER),
4a-4e (`viewer.py start --scenario unreachable|no-ffmpeg`), 5a-5c (shutdown and ffmpeg cleanup), 6 (listener binding).

## Notes

- The first tab-close attempt looked like a leak, but it was a flaw in my test client (the HTTP response object kept the socket open). With the client fully closed, ffmpeg ends. Not a product bug.
- Hard-killing the server (`Stop-Process`) leaves ffmpeg orphaned. That is expected and not what Ctrl+C does.
- Root cause of 4b: ffmpeg 9.1 has no connect timeout by default and never exits on a refused or unreachable RTSP host. `-timeout 5000000` makes it exit after 5.5 s.

## User confirmations and open items

Confirmed by the user by eye on 2026-11-30 (browser on 127.0.0.1:8080): live video shows; up, down, left, right move the camera the correct way and stop by themselves; home shows "unsupported" and the page keeps working.

Not confirmed (optional, not blocking):
1. Page wording for "ffmpeg missing" and "unreachable" (JSON codes are verified).
2. From a phone or another PC on the LAN, `http://<this-pc>:8080/` does not connect (only the listener binding was checked).
3. Wrong password shows "auth failed": not tested on the real camera (lockout risk); unit tests only.
4. Camera model: ______
