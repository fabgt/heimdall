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

Criteria narrowed by the user on 2026-11-30 (see T-0002): the wrong-password check stays unit-tests only (account lockout risk), and the LAN check stays the listener check plus the hardcoded 127.0.0.1 bind. Still to do by the user before T-0002 can go to review:

| # | Step | Result |
|---|---|---|
| U1 | Start a viewer that cannot reach a camera: `python sandbox/tapo-viewer/tools/viewer.py start --port 8091 --scenario unreachable`. Open <http://127.0.0.1:8091/> and wait about 10 s. Is the "camera unreachable" banner clear? Then `python sandbox/tapo-viewer/tools/viewer.py stop --port 8091`. | awaiting user |
| U2 | Start a viewer without ffmpeg: `python sandbox/tapo-viewer/tools/viewer.py start --port 8092 --scenario no-ffmpeg`. Open <http://127.0.0.1:8092/>. Is the "ffmpeg missing" banner clear? Then `python sandbox/tapo-viewer/tools/viewer.py stop --port 8092`. | awaiting user |
| U3 | Camera model, from the label under the camera or the Tapo app (device info): ______ | awaiting user |

Both scenarios use dummy credentials and never read `.env`. If test servers from an earlier session are still running on 8081 and 8082, those can be used instead.

Waived (not blocking):

- From a phone or another PC on the LAN, `http://<this-pc>:8080/` does not connect (only the listener binding was checked).
- Wrong password shows "auth failed" on the real camera (unit tests only).

## Person detection (T-0008)

Status: automated part done 2026-11-30; every USER row is awaiting user. Text only: no screenshots or video of people.
Browser and version: ______   Stream (stream1/stream2): ______   Date: ______

### Automated results (senior-tester)

`python sandbox/tapo-viewer/tools/smoke.py --no-move` against the running viewer on 127.0.0.1:8080: 12 passed, 0 failed, 1 skipped (PTZ moves, `--no-move`), credential leak false.
Page 200 (8717 bytes), `/static/people.js` 200 as text/javascript, 43 JPEG frames with 0 invalid, first frame 2.5 s, 13.0 fps, stream_state ok.
The 415/400 PTZ checks pass.

Origins the browser should contact (from `static/index.html` and coco-ssd 2.2.3 `dist/coco-ssd.min.js`, fetched 2026-11-30):

| # | Origin and path | Evidence |
|---|---|---|
| 1 | `http://127.0.0.1:8080` : `/`, `/static/people.js`, `/stream.mjpg?t=...`, `/api/*` | the page and its scripts |
| 2 | `https://cdn.jsdelivr.net/npm/@tensorflow/tfjs@4.22.0/dist/tf.min.js` | `<script>` with SRI (hash checked in T-0007) |
| 3 | `https://cdn.jsdelivr.net/npm/@tensorflow-models/coco-ssd@2.2.3/dist/coco-ssd.min.js` | `<script>` with SRI, HTTP 200, no redirect |
| 4 | `https://storage.googleapis.com/tfjs-models/savedmodel/ssdlite_mobilenet_v2/model.json` | coco-ssd builds `https://storage.googleapis.com/tfjs-models/savedmodel/` + `ssd` + `lite_mobilenet_v2` + `/model.json`. HTTP 200, 0 redirects, 527315 bytes, `Access-Control-Allow-Origin: *` |
| 5 | `https://storage.googleapis.com/tfjs-models/savedmodel/ssdlite_mobilenet_v2/group1-shard1of5` ... `shard5of5` | `weightsManifest` in model.json lists 5 relative shard paths (same origin as model.json), shard 1 is 4194304 bytes, CORS `*` |

So the only third-party origins are `cdn.jsdelivr.net` and `storage.googleapis.com`. coco-ssd.min.js has no other hard-coded URL (no tfhub, kaggle or font hosts).
With DevTools open, a `.map` request to cdn.jsdelivr.net may also appear; it is harmless.
The model files were fetched into the scratchpad only, not into the repo.

MJPEG `<img>` (`complete` and `load`): not verified. No browser was available to me and I found no public documentation or bug report I could cite, so any statement here is from memory and low confidence.
My recollection is that browsers treat multipart/x-mixed-replace images as "loading" until the first part is decoded and that `load` behaviour differs between Chrome and Firefox, but I am not sure.
Risk if wrong: `vid.complete` stays false, so detection shows "no video" forever, and the stream-error backoff never resets. Step 3 below is the real check.

### Checklist for the user (browser on http://127.0.0.1:8080, Chrome or Edge, DevTools open on the Console and Network tabs)

| Step | What to do and what to report | Result |
|---|---|---|
| 1 | Open the page, hard reload (Ctrl+Shift+R). Report browser and version, and whether stream1 or stream2. Wait up to 30 s for the model. Report what "In view now" shows. | awaiting user |
| 2 | In the Console, run `[document.getElementById("video").complete, document.getElementById("video").naturalWidth]`. Report both values. `true` and a number above 0 is good. `false` or 0 means the `<img>` problem. | awaiting user |
| 3 | Nobody in view for 30 s. Report whether "In view now" stays 0 and whether it ever shows anything else (including "no video"). | awaiting user |
| 4 | One person steps into view and stands still for 30 s, then a second person joins for 30 s. Report how many seconds until the count shows 1, and then 2; whether it flickers while they stand still; and the Peak value. | awaiting user |
| 5 | Both leave. Report that "In view now" returns to 0 and that Peak stays 2. This also shows whether the count updates live (a count stuck at one value means the frame problem from step 2). | awaiting user |
| 6 | Untick "Show boxes" with a person in view. Report whether the boxes vanish while the count keeps updating. Tick it again and report whether the boxes sit on the people. | awaiting user |
| 7 | With boxes on and a person in view, resize the window (smaller, then larger, or maximise). Report whether the boxes still line up with the person. | awaiting user |
| 8 | Network tab: clear it, hard reload, wait 30 s. Report the list of distinct origins and paths. Expected: the table above (127.0.0.1:8080, cdn.jsdelivr.net x2, storage.googleapis.com model.json plus 5 shards). Report anything else, and any request of type POST carrying frame data (expected: none; only the PTZ POSTs to `/api/ptz`). | awaiting user |
| 9 | DevTools, Network, "Network request blocking" (Ctrl+Shift+P, "Show Network request blocking"): add `*://cdn.jsdelivr.net/*`, enable it, hard reload. Report: does the counter show "Detection unavailable"? Does the video play, do the PTZ buttons and the arrow keys still move the camera? Then remove the pattern. | awaiting user |
| 10 | Same with `*://storage.googleapis.com/*`, hard reload. Report the same four things. Then remove the pattern, reload, and report that detection works again. | awaiting user |
