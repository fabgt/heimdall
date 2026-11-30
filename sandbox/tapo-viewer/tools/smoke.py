"""Smoke check of a running Tapo viewer, one command. Standard library only.

    python sandbox/tapo-viewer/tools/smoke.py [--url http://127.0.0.1:8080] [--no-move] [--save-frame PATH]
                                              [--log FILE]... [--env-file PATH] [--seconds 6]

Prints a pass/fail table and a JSON summary; exit code 0 when no check failed, 1 when one failed, 2 on bad arguments.

Safety rules:
- Talks only to the viewer (loopback URLs only). It never contacts the camera and never sends any password, right or
  wrong; the viewer alone holds the credentials.
- Never prints the camera host, user or password. The leak check loads the configured values itself and reports only
  true or false. Response bodies are never printed, only status codes and short error codes.
- Opens at most one stream (the viewer allows 2 at once) and always closes it.
- --no-move skips every PTZ command. Each move is followed by its opposite, then a stop.
- --save-frame refuses a path inside the repository (camera pictures must not be committed).
"""
from __future__ import annotations

import argparse
import http.client
import json
import re
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import config as cfg  # noqa: E402

REPO_ROOT = cfg.REPO_ROOT
DEFAULT_URL = "http://127.0.0.1:8080"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
STATUS_FIELDS = {"ffmpeg": bool, "configured": bool, "camera_reachable": bool, "ptz": str, "stream": str,
                 "stream_state": str}
OPPOSITE = (("up", "down"), ("down", "up"), ("left", "right"), ("right", "left"))
HOME_OK = (200, 501)  # 501 "unsupported" is allowed: this camera has no home position
MAX_FIRST_FRAME = 5.0  # seconds; MANUAL_TEST.md row 2a
MIN_FPS = 1.0  # smoke floor, not a requirement; the viewer asks ffmpeg for 10 fps
BODY_CAP = 1 << 20
HTTP_TIMEOUT = 15.0
PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"


class Smoke:
    def __init__(self, host: str, port: int):
        self.host, self.port = host, port
        self.results: list[dict] = []
        self.bodies: list[bytes] = []  # every response body (and the head of the stream), for the leak check

    # ---- plumbing ----------------------------------------------------------------------------------------
    def add(self, name: str, status: str, detail: str = "") -> bool:
        self.results.append({"check": name, "result": status, "detail": detail})
        return status == PASS

    def request(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=HTTP_TIMEOUT)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read(BODY_CAP)
            self.bodies.append(data)
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
        finally:
            conn.close()

    def attempt(self, name: str, fn) -> bool:
        """Run one check; a network error is a FAIL of that check, not a crash."""
        try:
            return fn()
        except (OSError, http.client.HTTPException) as exc:
            return self.add(name, FAIL, f"{type(exc).__name__}")

    @staticmethod
    def error_code(data: bytes) -> str:
        try:
            code = json.loads(data).get("error", "")
        except (ValueError, AttributeError):
            return ""
        return code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code) else ""

    def post_ptz(self, payload: bytes, ctype: str | None = "application/json"):
        headers = {"Content-Length": str(len(payload))}
        if ctype:
            headers["Content-Type"] = ctype
        status, _, data = self.request("POST", "/api/ptz", payload, headers)
        return status, self.error_code(data)

    # ---- checks ------------------------------------------------------------------------------------------
    def check_status(self) -> dict | None:
        name = "GET /api/status fields"
        try:
            status, _, data = self.request("GET", "/api/status")
            info = json.loads(data) if status == 200 else None
        except (OSError, http.client.HTTPException, ValueError) as exc:
            self.add(name, FAIL, type(exc).__name__)
            return None
        if status != 200 or not isinstance(info, dict):
            self.add(name, FAIL, f"HTTP {status}")
            return None
        bad = [k for k, t in STATUS_FIELDS.items() if not isinstance(info.get(k), t)]
        shown = ", ".join(f"{k}={info.get(k)}" for k in ("ffmpeg", "configured", "camera_reachable", "ptz",
                                                         "stream_state"))
        self.add(name, FAIL if bad else PASS, f"missing/invalid: {','.join(bad)}" if bad else shown)
        return None if bad else info

    def check_page(self) -> None:
        def run():
            status, _, data = self.request("GET", "/")
            return self.add("GET / page", PASS if status == 200 and data else FAIL, f"HTTP {status}, {len(data)} bytes")
        self.attempt("GET / page", run)

    def check_people_js(self) -> None:
        def run():
            status, headers, data = self.request("GET", "/static/people.js")
            ok = status == 200 and "javascript" in headers.get("content-type", "") and len(data) > 0
            return self.add("GET /static/people.js", PASS if ok else FAIL,
                            f"HTTP {status}, {headers.get('content-type', '?').split(';')[0]}, {len(data)} bytes")
        self.attempt("GET /static/people.js", run)

    def check_bad_requests(self) -> None:
        cases = (("POST /api/ptz wrong Content-Type -> 415", b'{"direction":"stop"}', "text/plain", 415),
                 ("POST /api/ptz no Content-Type -> 415", b'{"direction":"stop"}', None, 415),
                 ("POST /api/ptz unknown direction -> 400", b'{"direction":"sideways"}', "application/json", 400),
                 ("POST /api/ptz malformed JSON -> 400", b"{not json", "application/json", 400))
        for name, payload, ctype, want in cases:
            def run(name=name, payload=payload, ctype=ctype, want=want):
                status, code = self.post_ptz(payload, ctype)
                return self.add(name, PASS if status == want else FAIL, f"HTTP {status} {code}".strip())
            self.attempt(name, run)

    def check_stream(self, seconds: float, save_frame: Path | None, max_first: float, min_fps: float) -> None:
        name = "GET /stream.mjpg frames"
        conn = http.client.HTTPConnection(self.host, self.port, timeout=HTTP_TIMEOUT)
        frames: list[tuple[float, bool]] = []  # (arrival time, SOI+EOI ok)
        first_bytes = b""
        try:
            t0 = time.perf_counter()
            conn.request("GET", "/stream.mjpg")
            resp = conn.getresponse()
            if resp.status != 200:
                data = resp.read(BODY_CAP)
                self.bodies.append(data)
                self.add(name, FAIL, f"HTTP {resp.status} {self.error_code(data)}".strip())
                return
            ctype = resp.getheader("Content-Type", "")
            m = re.search(r"boundary=([^;\s]+)", ctype)
            boundary = (m.group(1) if m else "frame").encode()
            buf = b""
            deadline = t0 + seconds
            while time.perf_counter() < deadline:
                try:
                    chunk = resp.read1(65536)
                except TimeoutError:
                    break
                if not chunk:
                    break
                if len(first_bytes) < 4096:
                    first_bytes += chunk[:4096]
                buf += chunk
                while True:
                    start = buf.find(b"--" + boundary)
                    hdr_end = buf.find(b"\r\n\r\n", start) if start >= 0 else -1
                    if hdr_end < 0:
                        break
                    ln = re.search(rb"(?i)content-length:\s*(\d+)", buf[start:hdr_end])
                    if not ln:
                        buf = buf[hdr_end + 4:]
                        continue
                    n = int(ln.group(1))
                    if len(buf) < hdr_end + 4 + n:
                        break
                    frame = buf[hdr_end + 4:hdr_end + 4 + n]
                    buf = buf[hdr_end + 4 + n:]
                    ok = frame[:2] == b"\xff\xd8" and frame[-2:] == b"\xff\xd9"
                    frames.append((time.perf_counter(), ok))
                    if save_frame is not None and len(frames) == 1 and ok:
                        save_frame.parent.mkdir(parents=True, exist_ok=True)
                        save_frame.write_bytes(frame)
        except (OSError, http.client.HTTPException) as exc:
            self.add(name, FAIL, type(exc).__name__)
            return
        finally:
            conn.close()  # frees the viewer's stream slot
            self.bodies.append(first_bytes)
        if not frames:
            self.add(name, FAIL, "no complete frame")
            return
        t_first = frames[0][0] - t0
        span = frames[-1][0] - frames[0][0]
        fps = (len(frames) - 1) / span if span > 0 and len(frames) > 1 else 0.0
        bad = sum(1 for _, ok in frames if not ok)
        self.add(name + " are JPEG (SOI/EOI)", PASS if bad == 0 else FAIL, f"{len(frames)} frames, {bad} invalid")
        self.add("time to first frame", PASS if t_first <= max_first else FAIL, f"{t_first:.1f} s (max {max_first:g})")
        self.add("frame rate", PASS if fps >= min_fps else FAIL, f"{fps:.1f} fps (min {min_fps:g})")
        self.stream_numbers = {"frames": len(frames), "first_frame_s": round(t_first, 2), "fps": round(fps, 2)}

    def check_state_after_stream(self) -> None:
        name = "stream_state ok after stream"

        def run():
            status, _, data = self.request("GET", "/api/status")
            state = json.loads(data).get("stream_state") if status == 200 else None
            return self.add(name, PASS if state == "ok" else FAIL, f"stream_state={state}")
        try:
            self.attempt(name, run)
        except ValueError:
            self.add(name, FAIL, "bad JSON")

    def check_ptz(self, pause: float) -> None:
        sent_any = False
        try:
            for first, second in OPPOSITE:
                codes = []
                try:
                    for d in (first, second):  # the opposite is sent even when the first one failed
                        sent_any = True
                        status, _ = self.post_ptz(json.dumps({"direction": d}).encode())
                        codes.append(status)
                        time.sleep(pause)
                except (OSError, http.client.HTTPException) as exc:
                    codes.append(type(exc).__name__)
                self.add(f"PTZ {first}, then {second}", PASS if codes == [200, 200] else FAIL,
                         " / ".join(str(c) for c in codes))
            status, _ = self.post_ptz(b'{"direction":"stop"}')
            self.add("PTZ stop", PASS if status == 200 else FAIL, f"HTTP {status}")
            status, code = self.post_ptz(b'{"direction":"home"}')
            self.add("PTZ home (200 or 501)", PASS if status in HOME_OK else FAIL, f"HTTP {status} {code}".strip())
        except (OSError, http.client.HTTPException) as exc:
            self.add("PTZ", FAIL, type(exc).__name__)
        finally:
            if sent_any:
                try:
                    self.post_ptz(b'{"direction":"stop"}')  # never leave the camera moving
                except (OSError, http.client.HTTPException):
                    pass

    def check_leak(self, config: cfg.Config, logs: list[Path]) -> bool | None:
        name = "credential leak (bodies + logs)"
        values = [v for v in (config.host, config.user, config.password) if v]
        values += [v for v in (quote(config.password, safe=""),) if v and config.password]
        if not values:
            self.add(name, SKIP, "no credentials configured, nothing to look for")
            return None
        haystacks = list(self.bodies)
        for p in logs:
            try:
                haystacks.append(p.read_bytes())
            except OSError:
                self.add(name, FAIL, "a given log file cannot be read")
                return None
        needles = {v.encode() for v in values}
        leaked = any(n in h for n in needles for h in haystacks)
        self.add(name, FAIL if leaked else PASS,
                 f"leaked: {str(leaked).lower()} ({len(self.bodies)} bodies, {len(logs)} log files)")
        return leaked


def inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def default_log(port: int) -> Path:
    return Path(tempfile.gettempdir()) / f"heimdall-tapo-viewer-{port}.log"  # written by tools/viewer.py start


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Smoke check of a running Tapo viewer (never contacts the camera).")
    p.add_argument("--url", default=DEFAULT_URL, help=f"viewer URL, loopback only (default {DEFAULT_URL})")
    p.add_argument("--no-move", action="store_true", help="skip every PTZ command (the camera does not move)")
    p.add_argument("--save-frame", metavar="PATH", help="write the first frame here; refused inside the repository")
    p.add_argument("--log", action="append", default=[], metavar="FILE",
                   help="server log to scan for credentials (repeatable; default: the log written by viewer.py start)")
    p.add_argument("--env-file", default=None, help="env file holding the credentials to look for (default as the viewer)")
    p.add_argument("--seconds", type=float, default=6.0, help="how long to read the stream (default 6)")
    p.add_argument("--ptz-pause", type=float, default=0.3, help="pause between PTZ commands in seconds (default 0.3)")
    p.add_argument("--max-first-frame", type=float, default=MAX_FIRST_FRAME)
    p.add_argument("--min-fps", type=float, default=MIN_FPS)
    return p


def render_table(results: list[dict]) -> str:
    w = max(len(r["check"]) for r in results)
    lines = [f"{'check'.ljust(w)}  result  detail", f"{'-' * w}  ------  ------"]
    lines += [f"{r['check'].ljust(w)}  {r['result']:<6}  {r['detail']}" for r in results]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    u = urlsplit(args.url)
    if u.scheme != "http" or (u.hostname or "") not in LOOPBACK:
        print("error: --url must be http://127.0.0.1:<port> (or localhost); the viewer listens on loopback only",
              file=sys.stderr)
        return 2
    save = None
    if args.save_frame:
        save = Path(args.save_frame)
        if inside(save, REPO_ROOT):
            print("error: --save-frame must be outside the repository (camera pictures must never be committed)",
                  file=sys.stderr)
            return 2
    port = u.port or 80
    try:
        config = cfg.load_config(["--env-file", args.env_file] if args.env_file else [])
    except SystemExit:
        config = cfg.Config()
    logs = [Path(p) for p in args.log]
    if not logs and default_log(port).exists():
        logs = [default_log(port)]

    s = Smoke(u.hostname, port)
    s.stream_numbers = {}
    info = s.check_status()
    if info is None:
        print(render_table(s.results))
        print(json.dumps({"ok": False, "passed": 0, "failed": 1, "skipped": 0, "leak": None}))
        return 1
    s.check_page()
    s.check_people_js()
    s.check_bad_requests()
    ready = info["ffmpeg"] and info["configured"] and info["camera_reachable"]
    if not ready:
        s.add("viewer ready (ffmpeg, configured, camera reachable)", FAIL, "not ready; stream and PTZ checks skipped")
    if ready and "auth_failed" in (info["stream_state"], info["ptz"]):
        ready = False
        s.add("camera login", FAIL, "the viewer reports auth_failed; not retrying (account lockout)")
    if ready:
        s.check_stream(args.seconds, save, args.max_first_frame, args.min_fps)
        s.check_state_after_stream()
    else:
        s.add("stream checks", SKIP, "viewer not ready")
    if args.no_move:
        s.add("PTZ up/down/left/right/stop/home", SKIP, "--no-move")
    elif ready and info["ptz"] == "ok":
        s.check_ptz(args.ptz_pause)
    else:
        s.add("PTZ up/down/left/right/stop/home", SKIP, f"ptz state is {info['ptz']}")
    leak = s.check_leak(config, logs)

    passed = sum(r["result"] == PASS for r in s.results)
    failed = sum(r["result"] == FAIL for r in s.results)
    skipped = sum(r["result"] == SKIP for r in s.results)
    print(render_table(s.results))
    print(json.dumps({"ok": failed == 0, "passed": passed, "failed": failed, "skipped": skipped, "leak": leak,
                      "moved": not args.no_move, "stream": s.stream_numbers, "checks": s.results}))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
