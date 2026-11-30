"""Tests for tools/smoke.py against a fake viewer (http.server on an ephemeral loopback port).
No camera, no ffmpeg, no real viewer. The credentials used here are made-up test values."""
import contextlib
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import smoke  # noqa: E402

HOST, USER, PASSWORD = "cam.invalid.test", "fakeuser", "Zq7-fake-secret"
GOOD = b"\xff\xd8jpegdata\xff\xd9"
BAD = b"nojpegdata"


class FakeState:
    def __init__(self, **kw):
        self.status = {"ffmpeg": True, "configured": True, "camera_reachable": True, "ptz": "ok",
                       "stream": "stream1", "stream_state": "ok"}
        self.frame = GOOD
        self.frame_delay = 0.02
        self.first_delay = 0.0
        self.page = b"<html>viewer</html>"
        self.people_type = "text/javascript; charset=utf-8"
        self.home_code = 501
        self.ptz_fail = set()
        self.stream_code = 200
        self.__dict__.update(kw)
        self.ptz_calls = []
        self.open_streams = 0
        self.max_streams = 0
        self.stream_total = 0
        self.lock = threading.Lock()


def make_handler(st):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def send_json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_body(self, ctype, body):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                self.send_body("text/html", st.page)
            elif self.path == "/static/people.js":
                self.send_body(st.people_type, b"export const x = 1;")
            elif self.path == "/api/status":
                self.send_json(200, st.status)
            elif self.path == "/stream.mjpg":
                self.stream()
            else:
                self.send_json(404, {"error": "not_found"})

        def stream(self):
            if st.stream_code != 200:
                return self.send_json(st.stream_code, {"error": "busy"})
            with st.lock:
                st.open_streams += 1
                st.stream_total += 1
                st.max_streams = max(st.max_streams, st.open_streams)
            try:
                self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.end_headers()
                time.sleep(st.first_delay)
                while True:
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(st.frame))
                    self.wfile.write(st.frame + b"\r\n")
                    self.wfile.flush()
                    time.sleep(st.frame_delay)
            except OSError:
                pass
            finally:
                with st.lock:
                    st.open_streams -= 1

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n)
            if self.path != "/api/ptz":
                return self.send_json(404, {"error": "not_found"})
            if (self.headers.get("Content-Type") or "").split(";")[0] != "application/json":
                return self.send_json(415, {"error": "unsupported_media_type"})
            try:
                direction = json.loads(raw).get("direction")
            except ValueError:
                return self.send_json(400, {"error": "bad_request"})
            if direction not in smoke_dirs:
                return self.send_json(400, {"error": "unknown_direction"})
            st.ptz_calls.append(direction)
            if direction == "home":
                return self.send_json(st.home_code, {"ok": True} if st.home_code == 200 else {"error": "unsupported"})
            if direction in st.ptz_fail:
                return self.send_json(502, {"error": "ptz_error"})
            self.send_json(200, {"ok": True})

    return H


smoke_dirs = ("up", "down", "left", "right", "stop", "home")


class FakeViewer:
    def __init__(self, **kw):
        self.state = FakeState(**kw)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.state))
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


class SmokeTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.env = self.dir / "test.env"
        self.env.write_text(f"TAPO_HOST={HOST}\nTAPO_USER={USER}\nTAPO_PASSWORD={PASSWORD}\n", encoding="utf-8")

    def run_smoke(self, viewer, *extra, with_env=True):
        argv = ["--url", f"http://127.0.0.1:{viewer.port}", "--seconds", "0.5", "--ptz-pause", "0"]
        if with_env:
            argv += ["--env-file", str(self.env)]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = smoke.main(argv + list(extra))
        text = out.getvalue()
        summary = json.loads(text.strip().splitlines()[-1]) if text.strip() else None
        return code, text, err.getvalue(), summary

    @staticmethod
    def result(summary, prefix):
        rows = [c for c in summary["checks"] if c["check"].startswith(prefix)]
        assert rows, f"no check starting with {prefix!r}"
        return rows[0]["result"]


class HappyPath(SmokeTestBase):
    def test_all_pass_and_ptz_pairs_in_order(self):
        with FakeViewer() as v:
            code, text, _, s = self.run_smoke(v)
            calls = v.state.ptz_calls
        self.assertEqual(code, 0, text)
        self.assertTrue(s["ok"])
        self.assertEqual(s["failed"], 0)
        self.assertEqual(calls, ["up", "down", "down", "up", "left", "right", "right", "left", "stop", "home", "stop"])
        self.assertIn("PASS", text)
        self.assertGreaterEqual(s["stream"]["frames"], 2)
        self.assertFalse(s["leak"])
        self.assertTrue(s["moved"])

    def test_stream_closed_and_only_one_opened(self):
        with FakeViewer() as v:
            self.run_smoke(v)
            deadline = time.monotonic() + 3
            while v.state.open_streams and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(v.state.open_streams, 0)
            self.assertEqual(v.state.stream_total, 1)
            self.assertEqual(v.state.max_streams, 1)

    def test_bad_request_checks_pass(self):
        with FakeViewer() as v:
            _, _, _, s = self.run_smoke(v)
        for prefix in ("POST /api/ptz wrong", "POST /api/ptz no Content", "POST /api/ptz unknown", "POST /api/ptz malformed"):
            self.assertEqual(self.result(s, prefix), "PASS", prefix)

    def test_home_200_is_accepted_too(self):
        with FakeViewer(home_code=200) as v:
            code, *_ = self.run_smoke(v)
        self.assertEqual(code, 0)


class NoMove(SmokeTestBase):
    def test_no_move_sends_no_ptz_command(self):
        with FakeViewer() as v:
            code, _, _, s = self.run_smoke(v, "--no-move")
            calls = v.state.ptz_calls
        self.assertEqual(code, 0)
        self.assertEqual(calls, [])  # the 415/400 probes never reach the camera either
        self.assertEqual(self.result(s, "PTZ up"), "SKIP")
        self.assertFalse(s["moved"])


class Failures(SmokeTestBase):
    def test_invalid_jpeg_fails(self):
        with FakeViewer(frame=BAD) as v:
            code, _, _, s = self.run_smoke(v)
        self.assertEqual(code, 1)
        self.assertEqual(self.result(s, "GET /stream.mjpg frames are JPEG"), "FAIL")

    def test_busy_stream_fails_with_code_not_body(self):
        with FakeViewer(stream_code=503) as v:
            code, text, _, s = self.run_smoke(v, "--no-move")
        self.assertEqual(code, 1)
        self.assertIn("busy", text)

    def test_ptz_failure_still_sends_opposite_and_stop(self):
        with FakeViewer(ptz_fail={"up"}) as v:
            code, _, _, s = self.run_smoke(v)
            calls = v.state.ptz_calls
        self.assertEqual(code, 1)
        self.assertEqual(calls[:2], ["up", "down"])
        self.assertEqual(calls[-1], "stop")
        self.assertEqual(self.result(s, "PTZ up, then down"), "FAIL")

    def test_wrong_people_js_type_fails(self):
        with FakeViewer(people_type="text/plain") as v:
            code, _, _, s = self.run_smoke(v, "--no-move")
        self.assertEqual(code, 1)
        self.assertEqual(self.result(s, "GET /static/people.js"), "FAIL")

    def test_slow_first_frame_fails(self):
        with FakeViewer(first_delay=0.4) as v:
            code, _, _, s = self.run_smoke(v, "--no-move", "--max-first-frame", "0.1")
        self.assertEqual(code, 1)
        self.assertEqual(self.result(s, "time to first frame"), "FAIL")

    def test_auth_failed_state_sends_nothing_to_the_camera(self):
        st = {"ffmpeg": True, "configured": True, "camera_reachable": True, "ptz": "auth_failed",
              "stream": "stream1", "stream_state": "auth_failed"}
        with FakeViewer(status=st) as v:
            code, _, _, s = self.run_smoke(v)
            calls, total = v.state.ptz_calls, v.state.stream_total
        self.assertEqual(code, 1)
        self.assertEqual((calls, total), ([], 0))

    def test_not_ready_viewer_skips_stream_and_ptz(self):
        st = {"ffmpeg": False, "configured": True, "camera_reachable": True, "ptz": "ok",
              "stream": "stream1", "stream_state": "unknown"}
        with FakeViewer(status=st) as v:
            code, _, _, s = self.run_smoke(v)
            self.assertEqual((v.state.ptz_calls, v.state.stream_total), ([], 0))
        self.assertEqual(code, 1)

    def test_status_missing_field_fails(self):
        with FakeViewer(status={"ffmpeg": True}) as v:
            code, _, _, s = self.run_smoke(v)
        self.assertEqual(code, 1)
        self.assertFalse(s["ok"])

    def test_viewer_not_running_fails_cleanly(self):
        with FakeViewer() as v:
            port = v.port
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = smoke.main(["--url", f"http://127.0.0.1:{port}"])
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out.getvalue())


class LeakCheck(SmokeTestBase):
    def test_clean_run_prints_false_and_never_the_values(self):
        with FakeViewer() as v:
            code, text, err, s = self.run_smoke(v, "--no-move")
        self.assertEqual(code, 0)
        self.assertIs(s["leak"], False)
        self.assertIn("leaked: false", text)
        for secret in (HOST, USER, PASSWORD):
            self.assertNotIn(secret, text + err)

    def test_leak_in_body_detected_and_not_printed(self):
        with FakeViewer(page=f"<p>{PASSWORD}</p>".encode()) as v:
            code, text, err, s = self.run_smoke(v, "--no-move")
        self.assertEqual(code, 1)
        self.assertIs(s["leak"], True)
        self.assertIn("leaked: true", text)
        self.assertNotIn(PASSWORD, text + err)

    def test_leak_in_log_file_detected(self):
        log = self.dir / "server.log"
        log.write_text(f"GET rtsp://{USER}:x@{HOST}/stream1\n", encoding="utf-8")
        with FakeViewer() as v:
            code, text, err, s = self.run_smoke(v, "--no-move", "--log", str(log))
        self.assertIs(s["leak"], True)
        self.assertNotIn(HOST, text + err)
        self.assertNotIn(USER, text + err)

    def test_clean_log_file_passes(self):
        log = self.dir / "server.log"
        log.write_text("rtsp://***@***/stream1\n", encoding="utf-8")
        with FakeViewer() as v:
            code, _, _, s = self.run_smoke(v, "--no-move", "--log", str(log))
        self.assertEqual(code, 0)
        self.assertIs(s["leak"], False)

    def test_unreadable_log_fails(self):
        with FakeViewer() as v:
            code, _, _, s = self.run_smoke(v, "--no-move", "--log", str(self.dir / "missing.log"))
        self.assertEqual(code, 1)

    def test_no_credentials_means_skip_not_pass(self):
        empty = self.dir / "empty.env"
        empty.write_text("", encoding="utf-8")
        with FakeViewer() as v:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                smoke.main(["--url", f"http://127.0.0.1:{v.port}", "--seconds", "0.3", "--no-move",
                            "--env-file", str(empty)])
        s = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertIsNone(s["leak"])
        self.assertEqual(self.result(s, "credential leak"), "SKIP")


class Arguments(SmokeTestBase):
    def test_save_frame_inside_repo_refused_before_any_request(self):
        target = smoke.REPO_ROOT / "sandbox" / "tapo-viewer" / "frame-test.jpg"
        with FakeViewer() as v:
            code, _, err, _ = self.run_smoke_raw(v, "--save-frame", str(target))
            self.assertEqual(v.state.stream_total, 0)
        self.assertEqual(code, 2)
        self.assertIn("outside the repository", err)
        self.assertFalse(target.exists())

    def test_save_frame_outside_repo_writes_a_jpeg(self):
        target = self.dir / "sub" / "frame.jpg"
        with FakeViewer() as v:
            code, *_ = self.run_smoke(v, "--no-move", "--save-frame", str(target))
        self.assertEqual(code, 0)
        data = target.read_bytes()
        self.assertEqual((data[:2], data[-2:]), (b"\xff\xd8", b"\xff\xd9"))

    def test_non_loopback_url_refused(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = smoke.main(["--url", "http://192.0.2.1:8080"])
        self.assertEqual(code, 2)

    def run_smoke_raw(self, viewer, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = smoke.main(["--url", f"http://127.0.0.1:{viewer.port}"] + list(extra))
        return code, out.getvalue(), err.getvalue(), None


class SourceRules(unittest.TestCase):
    def test_smoke_never_sends_credentials_to_anything(self):
        src = (Path(smoke.__file__)).read_text(encoding="utf-8")
        for banned in ("rtsp_url", "Authorization", "OnvifClient", "import socket", "subprocess"):
            self.assertNotIn(banned, src)

    def test_stdlib_only(self):
        src = Path(smoke.__file__).read_text(encoding="utf-8")
        imports = {line.split()[1].split(".")[0] for line in src.splitlines()
                   if line.startswith(("import ", "from ")) and "__future__" not in line}
        self.assertLessEqual(imports, {"argparse", "http", "json", "re", "sys", "tempfile", "time", "urllib",
                                       "pathlib", "config"})


if __name__ == "__main__":
    unittest.main()
