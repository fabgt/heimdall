import http.client
import json
import threading
import unittest
import urllib.parse
from unittest import mock

import helpers
import config
import onvif
import server
import video


class StubOnvif:
    def __init__(self, error=None, ready_error=None):
        self.error, self.ready_error, self.moves = error, ready_error, []

    def move(self, d):
        self.moves.append(d)
        if self.error:
            raise self.error

    def ensure_ready(self):
        if self.ready_error:
            raise self.ready_error


CONFIG = config.Config("cam.local", "bob", "s3cretpw")


class ServerCase(unittest.TestCase):
    def start(self, **kw):
        kw.setdefault("onvif_client", StubOnvif())
        kw.setdefault("ffmpeg_check", lambda: True)
        kw.setdefault("reachable", lambda h, p: True)
        cfg = kw.pop("config", CONFIG)
        self.app = server.App(cfg, **kw)
        self.srv = server.make_server(self.app, 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self._stop)
        self.port = self.srv.server_address[1]

    def _stop(self):
        self.srv.shutdown()
        self.srv.server_close()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def ptz(self, direction):
        body = json.dumps({"direction": direction})
        status, data = self.request("POST", "/api/ptz", body, {"Content-Type": "application/json"})
        return status, json.loads(data)


class RouteTests(ServerCase):
    def test_binds_to_loopback_only(self):
        self.start()
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        self.assertEqual(server.BIND_HOST, "127.0.0.1")

    def test_index(self):
        self.start()
        status, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"/stream.mjpg", data)

    def test_404(self):
        self.start()
        self.assertEqual(self.request("GET", "/nope")[0], 404)
        self.assertEqual(self.request("POST", "/nope", "{}")[0], 404)

    def test_foreign_host_header_rejected(self):
        self.start()
        self.assertEqual(self.request("GET", "/api/status", headers={"Host": "evil.example"})[0], 403)

    def test_status_ok_and_no_secrets(self):
        self.start()
        status, data = self.request("GET", "/api/status")
        self.assertEqual(status, 200)
        j = json.loads(data)
        self.assertEqual((j["ffmpeg"], j["camera_reachable"], j["ptz"], j["stream"]),
                         (True, True, "ok", "stream1"))
        for secret in (b"s3cretpw", b"bob", b"cam.local"):
            self.assertNotIn(secret, data)

    def test_status_variants(self):
        self.start(ffmpeg_check=lambda: False, reachable=lambda h, p: False)
        j = json.loads(self.request("GET", "/api/status")[1])
        self.assertEqual((j["ffmpeg"], j["camera_reachable"], j["ptz"]), (False, False, "unreachable"))

    def test_status_auth_failed(self):
        self.start(onvif_client=StubOnvif(ready_error=onvif.OnvifAuthFailed()))
        self.assertEqual(json.loads(self.request("GET", "/api/status")[1])["ptz"], "auth_failed")

    def test_status_not_configured(self):
        self.start(config=config.Config(), onvif_client=None)
        j = json.loads(self.request("GET", "/api/status")[1])
        self.assertEqual((j["configured"], j["ptz"]), (False, "not_configured"))


class AuthLockoutTests(ServerCase):
    """A wrong password must not turn every status poll into camera logins (account lockout)."""

    def make_app(self, clock, password="pw"):
        import test_onvif as t
        self.cam = t.FakeCamera({"GetCapabilities": (401, ""), "GetSystemDateAndTime": (200, t.TIME)})
        self.logins = lambda: t.logins(self.cam)
        client = onvif.OnvifClient("cam", "bob", password, transport=self.cam, sleep=lambda s: None)
        return server.App(config.Config("cam.local", "bob", password), onvif_client=client,
                          ffmpeg_check=lambda: True, reachable=lambda h, p: True, clock=clock)

    def test_polls_within_window_cause_at_most_two_logins(self):
        now = [1000.0]
        app = self.make_app(lambda: now[0])
        for _ in range(20):
            self.assertEqual(app.status()["ptz"], "auth_failed")
            now[0] += 3
        self.assertLessEqual(self.logins(), 2)
        self.assertGreaterEqual(self.logins(), 1)

    def test_cache_expires_after_ttl(self):
        now = [1000.0]
        app = self.make_app(lambda: now[0])
        app.ptz_state()
        before = self.logins()
        now[0] += server.AUTH_FAIL_TTL - 1
        app.ptz_state()
        self.assertEqual(self.logins(), before)
        now[0] += 2
        self.assertEqual(app.ptz_state(), "auth_failed")
        self.assertGreater(self.logins(), before)

    def test_config_change_bypasses_cache(self):
        now = [1000.0]
        app = self.make_app(lambda: now[0])
        app.ptz_state()
        before = self.logins()
        app.config = config.Config("cam.local", "bob", "newpw")
        app.ptz_state()
        self.assertGreater(self.logins(), before)

    def test_ptz_command_after_failure_answers_401_without_contacting_camera(self):
        now = [1000.0]
        self.start()
        self.app = app = self.make_app(lambda: now[0])
        self.srv.RequestHandlerClass = server.make_handler(app)
        app.ptz_state()
        before = len(self.cam.calls)
        self.assertEqual(self.ptz("up"), (401, {"error": "auth_failed"}))
        self.assertEqual(len(self.cam.calls), before)

    def test_success_is_not_cached_as_failure(self):
        import test_onvif as t
        cam = t.FakeCamera()
        client = onvif.OnvifClient("cam", "bob", "pw", transport=cam, sleep=lambda s: None)
        app = server.App(CONFIG, onvif_client=client, clock=lambda: 1.0)
        self.assertEqual(app.ptz_state(), "ok")
        self.assertEqual(app.ptz_state(), "ok")


class IndexRetryTests(ServerCase):
    def test_no_automatic_stream_retry_after_auth_failure(self):
        self.start()
        html = self.request("GET", "/")[1].decode()
        self.assertIn('id="retry"', html)
        self.assertNotIn('fetch("/stream.mjpg")', html)


class StalledBodyTests(ServerCase):
    """A client that announces a body and never sends it must not hang a handler thread (T-0009)."""

    def raw(self, head_lines, body=b""):
        import socket
        import time
        self.start()
        crlf = chr(13) + chr(10)
        lines = [head_lines[0], f"Host: 127.0.0.1:{self.port}", *head_lines[1:], "", ""]
        t0 = time.monotonic()
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            s.sendall(crlf.join(lines).encode() + body)
            data = b""
            while (crlf * 2).encode() not in data:
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
        return data, time.monotonic() - t0

    def test_wrong_content_type_with_unsent_body_gets_415_quickly(self):
        data, took = self.raw(["POST /api/ptz HTTP/1.1", "Content-Type: text/plain", "Content-Length: 500"])
        self.assertTrue(data.startswith(b"HTTP/1.1 415"), data[:40])
        self.assertLess(took, 2.0)

    def test_huge_content_length_unsent_body_gets_415_quickly(self):
        data, took = self.raw(["POST /api/ptz HTTP/1.1", "Content-Type: text/plain",
                               "Content-Length: 99999999999999999999"])
        self.assertTrue(data.startswith(b"HTTP/1.1 415"), data[:40])
        self.assertLess(took, 2.0)

    def test_foreign_origin_and_unknown_path_with_unsent_body_reply_quickly(self):
        data, took = self.raw(["POST /api/ptz HTTP/1.1", "Content-Type: application/json",
                               "Origin: https://evil.example", "Content-Length: 500"])
        self.assertTrue(data.startswith(b"HTTP/1.1 403"), data[:40])
        self.assertLess(took, 2.0)
        data, took = self.raw(["POST /nope HTTP/1.1", "Content-Length: 500"])
        self.assertTrue(data.startswith(b"HTTP/1.1 404"), data[:40])
        self.assertLess(took, 2.0)

    def test_json_body_shorter_than_announced_gets_400_quickly(self):
        data, took = self.raw(["POST /api/ptz HTTP/1.1", "Content-Type: application/json",
                               "Content-Length: 500"], b'{"direction"')
        self.assertTrue(data.startswith(b"HTTP/1.1 400"), data[:40])
        self.assertLess(took, 3.0)

    def test_unread_body_closes_connection_so_leftover_is_not_parsed(self):
        """404 and 400 replies with a body larger than the drain limit must close, not parse the rest as a request."""
        import socket
        crlf = chr(13) + chr(10)
        self.start()
        tail = f"GET /api/status HTTP/1.1{crlf}Host: 127.0.0.1:{self.port}{crlf}{crlf}".encode()
        body = b"x" * 1024 + tail
        for path, ctype, expected in (("/nope", "application/json", b"404"),
                                      ("/api/ptz", "application/json", b"400")):
            head = crlf.join([f"POST {path} HTTP/1.1", f"Host: 127.0.0.1:{self.port}",
                              f"Content-Type: {ctype}", f"Content-Length: {len(body)}", "", ""]).encode()
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
                s.sendall(head + body[:1024])
                data = b""
                while (crlf * 2).encode() not in data:
                    chunk = s.recv(4096)
                    self.assertTrue(chunk)
                    data += chunk
                self.assertIn(expected, data[:15])
                try:
                    s.sendall(body[1024:])
                except OSError:
                    pass
                s.settimeout(2)
                try:
                    while True:
                        chunk = s.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                except OSError:
                    pass
            self.assertEqual(data.count(b"HTTP/1.1"), 1, path)


class FetchMetadataTests(ServerCase):
    def test_cross_site_get_rejected_for_status_and_stream(self):
        self.start()
        for path in ("/api/status", "/stream.mjpg"):
            for site in ("cross-site", "same-site", "bogus"):
                status, data = self.request("GET", path, headers={"Sec-Fetch-Site": site})
                self.assertEqual(status, 403, (path, site))
                self.assertEqual(json.loads(data)["error"], "forbidden_site")

    def test_same_origin_none_and_absent_allowed(self):
        self.start(stream_factory=lambda: (f for f in [helpers.FRAME]))
        for headers in ({"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}, {}):
            self.assertEqual(self.request("GET", "/api/status", headers=headers)[0], 200, headers)
        self.assertEqual(self.request("GET", "/stream.mjpg", headers={"Sec-Fetch-Site": "same-origin"})[0], 200)

    def test_cross_site_stream_does_not_start_ffmpeg(self):
        started = []
        self.start(stream_factory=lambda: started.append(1) or (f for f in [helpers.FRAME]))
        self.request("GET", "/stream.mjpg", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(started, [])


class StreamCapTests(ServerCase):
    def open_stream(self):
        import socket
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.sendall(b"GET /stream.mjpg HTTP/1.1\r\nHost: localhost\r\n\r\n")
        return sock, sock.recv(400)

    def factory(self):
        self.procs = []

        def make():
            proc = helpers.FakeProc(endless=True)
            self.procs.append(proc)
            return video.stream_frames(["ffmpeg"], popen=lambda *a, **k: proc)
        return make

    def test_excess_streams_get_503_busy_and_slot_is_released(self):
        self.start(stream_factory=self.factory())
        self.assertEqual(self.app.max_streams, 2)
        a, ra = self.open_stream()
        b, rb = self.open_stream()
        self.assertIn(b"200", ra)
        self.assertIn(b"200", rb)
        status, data = self.request("GET", "/stream.mjpg")
        self.assertEqual((status, json.loads(data)["error"]), (503, "busy"))
        self.assertEqual(len(self.procs), 2)  # no third ffmpeg
        a.close()
        import time
        deadline = time.monotonic() + 5
        while True:
            c, rc = self.open_stream()
            if b"200" in rc or time.monotonic() > deadline:
                break
            c.close()
            time.sleep(0.1)
        self.assertIn(b"200", rc)
        c.close()
        b.close()

    def test_failed_stream_start_releases_slot(self):
        def factory():
            def gen():
                raise video.StreamError("camera_unreachable")
                yield
            return gen()
        self.start(stream_factory=factory)
        for _ in range(5):
            status, data = self.request("GET", "/stream.mjpg")
            self.assertEqual((status, json.loads(data)["error"]), (503, "camera_unreachable"))


class MalformedCameraTimeTests(ServerCase):
    def test_client_gets_json_error_not_dropped_connection(self):
        import test_onvif as t
        cam = t.FakeCamera({"GetCapabilities": (401, ""),
                            "GetSystemDateAndTime": (200, t.TIME.replace("<tt:Year>2020<", "<tt:Year>x<"))})
        client = onvif.OnvifClient("cam", "bob", "pw", transport=cam, sleep=lambda s: None)
        self.start(onvif_client=client)
        status, j = self.ptz("up")
        self.assertIn(status, (401, 502))
        self.assertIn("error", j)


class StaticTests(ServerCase):
    def raw(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("GET", path, skip_host=bool(headers and "Host" in headers))
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        conn.endheaders()
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def test_people_js_served_as_javascript(self):
        self.start()
        resp, data = self.raw("/static/people.js")
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "text/javascript; charset=utf-8")
        self.assertIn(b"createCounter", data)

    def test_people_js_query_string_ok(self):
        self.start()
        self.assertEqual(self.raw("/static/people.js?v=1")[0].status, 200)

    def test_other_static_paths_404(self):
        self.start()
        for path in ("/static/", "/static", "/static/index.html", "/static/server.py",
                     "/static/../server.py", "/static/%2e%2e/server.py", "/static/..%2fserver.py",
                     "/static/people.js/", "/static/people.js/../server.py", "/static//people.js",
                     "/static/people.jsx", r"/static/..\server.py"):
            with self.subTest(path=path):
                self.assertEqual(self.raw(path)[0].status, 404)

    def test_static_foreign_host_403(self):
        self.start()
        self.assertEqual(self.raw("/static/people.js", {"Host": "evil.example"})[0].status, 403)

    def test_no_csp_header(self):
        self.start()
        for path in ("/", "/static/people.js"):
            self.assertIsNone(self.raw(path)[0].getheader("Content-Security-Policy"))


class IndexPageTests(ServerCase):
    def page(self):
        self.start()
        return self.request("GET", "/")[1].decode()

    def test_cdn_scripts_pinned_with_sri(self):
        import re
        html = self.page()
        tags = [t for t in re.findall(r"<script\b[^>]*>", html) if "cdn.jsdelivr.net" in t]
        self.assertEqual(len(tags), 2)
        for tag in tags:
            self.assertRegex(tag, r'integrity="sha384-[A-Za-z0-9+/]{64}"')
            self.assertIn('crossorigin="anonymous"', tag)
        urls = [re.search(r'src="([^"]+)"', t).group(1) for t in tags]
        self.assertEqual(urls[0], "https://cdn.jsdelivr.net/npm/@tensorflow/tfjs@4.22.0/dist/tf.min.js")
        self.assertEqual(urls[1], "https://cdn.jsdelivr.net/npm/@tensorflow-models/coco-ssd@2.2.3/dist/coco-ssd.min.js")

    def test_no_unpinned_cdn_reference(self):
        html = self.page()
        self.assertNotIn("@latest", html)
        self.assertEqual(html.count("cdn.jsdelivr.net"), 2)

    def test_counter_ui_present(self):
        html = self.page()
        for text in ("In view now", "Peak since page opened", "Show boxes", "Detection unavailable", "no video"):
            self.assertIn(text, html)
        self.assertIn("/static/people.js", html)

    def test_logo_svg_present_and_labelled(self):
        import re
        html = self.page()
        m = re.search(r"<svg\b[^>]*>", html)
        self.assertIsNotNone(m)
        self.assertIn('role="img"', m.group(0))
        self.assertRegex(m.group(0), r'aria-label="[^"]*Heimdall[^"]*"')
        for text in ("HEIMDALL", "SURVEILLANCE CONSOLE"):
            self.assertIn(">" + text + "<", html)
        self.assertNotIn("<image", html)
        self.assertNotIn("<img src", html)

    def test_favicon_is_inline_data_uri(self):
        import re
        html = self.page()
        m = re.search(r'<link rel="icon"[^>]*href="([^"]+)"', html)
        self.assertIsNotNone(m)
        self.assertTrue(m.group(1).startswith("data:image/svg+xml,"))

    def test_no_font_files_or_extra_origins(self):
        import re
        html = self.page()
        self.assertNotIn("@import", html)
        self.assertNotIn("@font-face", html)
        self.assertIsNone(re.search(r"\.(woff2?|ttf|otf|eot)\b", html, re.I))
        origins = set(re.findall(r"https?://([^/\s\"')]+)", html))
        # www.w3.org is only the SVG namespace string inside the favicon data URI
        favicon = re.search(r'<link rel="icon"[^>]*href="([^"]+)"', html).group(1)
        rest = html.replace(favicon, "")
        self.assertEqual(set(re.findall(r"https?://([^/\s\"')]+)", rest)), {"cdn.jsdelivr.net"})
        self.assertLessEqual(origins, {"cdn.jsdelivr.net", "www.w3.org"})
        self.assertIsNone(re.search(r"https?:", urllib.parse.unquote(favicon).replace("http://www.w3.org/2000/svg", "")))

    def test_viewport_and_responsive_layout(self):
        html = self.page()
        self.assertIn('name="viewport"', html)
        self.assertIn("@media", html)

    def test_no_detection_data_leaves_browser(self):
        html = self.page()
        for word in ("localStorage", "indexedDB", "sendBeacon", "XMLHttpRequest"):
            self.assertNotIn(word, html)


class PtzTests(ServerCase):
    def test_all_directions(self):
        self.start()
        for d in ("up", "down", "left", "right", "stop"):
            self.assertEqual(self.ptz(d), (200, {"ok": True}))
        self.assertEqual(self.app.onvif.moves, ["up", "down", "left", "right", "stop"])

    def test_unknown_direction_400(self):
        self.start()
        status, j = self.ptz("sideways")
        self.assertEqual((status, j["error"]), (400, "unknown_direction"))
        self.assertEqual(self.app.onvif.moves, [])

    def test_bad_body_400(self):
        self.start()
        js = {"Content-Type": "application/json"}
        self.assertEqual(self.request("POST", "/api/ptz", "not json", js)[0], 400)
        self.assertEqual(self.request("POST", "/api/ptz", "", js)[0], 400)
        self.assertEqual(self.request("POST", "/api/ptz", "[1]", js)[0], 400)

    def test_non_json_content_type_415(self):
        self.start()
        body = json.dumps({"direction": "left"})
        for ctype in ("text/plain", "application/x-www-form-urlencoded", None):
            headers = {"Content-Type": ctype} if ctype else {}
            self.assertEqual(self.request("POST", "/api/ptz", body, headers)[0], 415, ctype)
        self.assertEqual(self.app.onvif.moves, [])

    def test_early_reply_with_body_already_sent_is_readable(self):
        """415/403 are sent without parsing the body; a body that arrives after the reply must not turn the close into an RST."""
        import socket
        import time
        crlf = chr(13) + chr(10)
        self.start()
        body = b"x" * 900
        cases = [(["Content-Type: text/plain"], 415),
                 (["Content-Type: application/json", "Origin: https://evil.example"], 403)]
        for extra, expected in cases:
            lines = ["POST /api/ptz HTTP/1.1", f"Host: 127.0.0.1:{self.port}", *extra,
                     f"Content-Length: {len(body)}", "", ""]
            head = crlf.join(lines).encode()
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
                s.sendall(head)
                time.sleep(0.3)  # the server decides on the headers alone; the body arrives afterwards
                s.sendall(body)
                data = b""
                while (crlf * 2).encode() not in data:
                    chunk = s.recv(4096)
                    self.assertTrue(chunk, "connection closed before a response")
                    data += chunk
            self.assertTrue(data.startswith(f"HTTP/1.1 {expected}".encode()), data[:40])

    def test_json_content_type_with_charset_ok(self):
        self.start()
        h = {"Content-Type": "application/json; charset=utf-8"}
        self.assertEqual(self.request("POST", "/api/ptz", '{"direction": "up"}', h)[0], 200)

    def test_foreign_origin_403(self):
        self.start()
        body = json.dumps({"direction": "left"})
        for origin in ("https://evil.example", "http://127.0.0.1:1", "http://localhost.evil.com", "null"):
            h = {"Content-Type": "application/json", "Origin": origin}
            self.assertEqual(self.request("POST", "/api/ptz", body, h)[0], 403, origin)
        self.assertEqual(self.app.onvif.moves, [])

    def test_same_origin_ok(self):
        self.start()
        body = json.dumps({"direction": "left"})
        for host in ("127.0.0.1", "localhost"):
            h = {"Content-Type": "application/json", "Origin": f"http://{host}:{self.port}"}
            self.assertEqual(self.request("POST", "/api/ptz", body, h)[0], 200, host)

    def test_no_origin_ok(self):
        self.start()
        self.assertEqual(self.ptz("up"), (200, {"ok": True}))

    def test_error_mapping(self):
        cases = [(onvif.OnvifAuthFailed(), 401, "auth_failed"),
                 (onvif.OnvifUnreachable(), 502, "camera_unreachable"),
                 (onvif.OnvifUnsupported(), 501, "unsupported"),
                 (onvif.OnvifError("x"), 502, "ptz_error")]
        for exc, code, name in cases:
            with self.subTest(name):
                self.start(onvif_client=StubOnvif(error=exc))
                status, j = self.ptz("home")
                self.assertEqual((status, j["error"]), (code, name))

    def test_not_configured_503(self):
        self.start(config=config.Config(), onvif_client=None)
        self.assertEqual(self.ptz("up")[0], 503)


class StreamAuthFailureTests(ServerCase):
    """RTSP auth failures are cached like ONVIF ones (same key, TTL, clock) so reloads cannot lock the account (T-0016)."""

    def setUp(self):
        self.now = [1000.0]
        self.spawned = 0

    def factory(self, error="auth_failed"):
        def make():
            self.spawned += 1

            def gen():
                if error:
                    raise video.StreamError(error)
                yield helpers.FRAME
            return gen()
        return make

    def status(self):
        return json.loads(self.request("GET", "/api/status")[1])

    def test_failure_cached_second_request_refused_without_ffmpeg(self):
        self.start(stream_factory=self.factory(), clock=lambda: self.now[0])
        self.assertEqual(self.request("GET", "/stream.mjpg")[0], 503)
        self.assertEqual(self.spawned, 1)
        for _ in range(3):
            status, data = self.request("GET", "/stream.mjpg")
            self.assertEqual((status, json.loads(data)["error"]), (401, "auth_failed"))
        self.assertEqual(self.spawned, 1)

    def test_works_when_onvif_is_fine(self):
        self.start(stream_factory=self.factory(), clock=lambda: self.now[0])
        self.request("GET", "/stream.mjpg")
        s = self.status()
        self.assertEqual((s["ptz"], s["stream_state"]), ("ok", "auth_failed"))

    def test_cache_expires_after_ttl(self):
        self.start(stream_factory=self.factory(), clock=lambda: self.now[0])
        self.request("GET", "/stream.mjpg")
        self.now[0] += server.AUTH_FAIL_TTL - 1
        self.assertEqual(self.request("GET", "/stream.mjpg")[0], 401)
        self.assertEqual(self.spawned, 1)
        self.now[0] += 2
        self.assertEqual(self.request("GET", "/stream.mjpg")[0], 503)
        self.assertEqual(self.spawned, 2)
        self.assertEqual(self.status()["stream_state"], "auth_failed")

    def test_credential_change_bypasses_cache(self):
        self.start(stream_factory=self.factory(), clock=lambda: self.now[0])
        self.request("GET", "/stream.mjpg")
        self.app.config = config.Config("cam.local", "bob", "newpw")
        self.assertEqual(self.status()["stream_state"], "unknown")
        self.request("GET", "/stream.mjpg")
        self.assertEqual(self.spawned, 2)

    def test_status_keeps_existing_fields_and_adds_stream_state(self):
        self.start(stream_factory=self.factory(), clock=lambda: self.now[0])
        s = self.status()
        self.assertEqual(s, {"ffmpeg": True, "configured": True, "camera_reachable": True, "ptz": "ok",
                             "stream": "stream1", "stream_state": "unknown"})

    def test_stream_state_ok_unreachable_busy(self):
        self.start(stream_factory=self.factory(error=None), clock=lambda: self.now[0])
        self.request("GET", "/stream.mjpg")
        self.assertEqual(self.status()["stream_state"], "ok")
        self.app.stream_factory = self.factory("camera_unreachable")
        self.request("GET", "/stream.mjpg")
        self.assertEqual(self.status()["stream_state"], "unreachable")
        for _ in range(self.app.max_streams):
            self.app._streams.acquire()
        status, data = self.request("GET", "/stream.mjpg")
        self.assertEqual((status, json.loads(data)["error"]), (503, "busy"))
        self.assertEqual(self.status()["stream_state"], "busy")

    def test_success_clears_failure(self):
        self.start(stream_factory=self.factory(), clock=lambda: self.now[0])
        self.request("GET", "/stream.mjpg")
        self.now[0] += server.AUTH_FAIL_TTL + 1
        self.app.stream_factory = self.factory(error=None)
        self.request("GET", "/stream.mjpg")
        self.assertEqual(self.status()["stream_state"], "ok")
        self.assertEqual(self.request("GET", "/stream.mjpg")[0], 200)


class StreamTests(ServerCase):
    def test_ffmpeg_missing_503(self):
        self.start(ffmpeg_check=lambda: False)
        status, data = self.request("GET", "/stream.mjpg")
        self.assertEqual((status, json.loads(data)["error"]), (503, "ffmpeg_missing"))

    def test_camera_error_503(self):
        def factory():
            def gen():
                raise video.StreamError("auth_failed")
                yield
            return gen()
        self.start(stream_factory=factory)
        status, data = self.request("GET", "/stream.mjpg")
        self.assertEqual((status, json.loads(data)["error"]), (503, "auth_failed"))

    def test_multipart_frames(self):
        proc = helpers.FakeProc([helpers.FRAME * 2])
        self.start(stream_factory=lambda: video.stream_frames(["ffmpeg"], popen=lambda *a, **k: proc))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/stream.mjpg")
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "multipart/x-mixed-replace; boundary=frame")
        body = resp.read()
        conn.close()
        self.assertEqual(body.count(b"--frame"), 2)
        self.assertIn(helpers.FRAME, body)

    def test_ffmpeg_killed_on_client_disconnect(self):
        proc = helpers.FakeProc(endless=True)
        self.start(stream_factory=lambda: video.stream_frames(["ffmpeg"], popen=lambda *a, **k: proc))
        import socket
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.sendall(b"GET /stream.mjpg HTTP/1.1\r\nHost: localhost\r\n\r\n")
        self.assertIn(b"200", sock.recv(200))
        sock.close()
        self.assertTrue(proc.terminated.wait(5), "ffmpeg was not terminated after client disconnect")


class StubScheduler:
    def __init__(self):
        self.calls, self.cancelled = [], False

    def on_detection(self, persons):
        self.calls.append(persons)
        return "scheduled"

    def cancel(self):
        self.cancelled = True


class DetectionTests(ServerCase):
    def detect(self, body, headers=None):
        h = {"Content-Type": "application/json", **(headers or {})}
        status, data = self.request("POST", "/api/detection", body, h)
        return status, json.loads(data)

    def test_detection_forwarded_to_scheduler(self):
        sched = StubScheduler()
        self.start(snapshot_scheduler=sched)
        self.assertEqual(self.detect(json.dumps({"persons": 2})), (200, {"snapshot": "scheduled"}))
        self.assertEqual(sched.calls, [2])

    def test_bad_persons_400(self):
        sched = StubScheduler()
        self.start(snapshot_scheduler=sched)
        for bad in ({}, {"persons": "1"}, {"persons": -1}, {"persons": 1.5}, {"persons": True}, {"persons": 10**6}):
            self.assertEqual(self.detect(json.dumps(bad)), (400, {"error": "bad_persons"}), bad)
        self.assertEqual(self.detect("[1]")[0], 400)
        self.assertEqual(sched.calls, [])

    def test_foreign_origin_and_wrong_content_type_refused(self):
        sched = StubScheduler()
        self.start(snapshot_scheduler=sched)
        body = json.dumps({"persons": 1})
        self.assertEqual(self.detect(body, {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.request("POST", "/api/detection", body, {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(sched.calls, [])

    def test_streamed_frames_feed_latest_frame(self):
        procs = []

        def factory():
            proc = helpers.FakeProc([helpers.FRAME])
            procs.append(proc)
            return video.stream_frames(["ffmpeg"], popen=lambda *a, **k: proc)

        self.start(stream_factory=factory)
        status, data = self.request("GET", "/stream.mjpg")
        self.assertEqual(status, 200)
        self.assertEqual(self.app.latest_frame.get(), helpers.FRAME)

    def test_ptz_still_works_after_refactor(self):
        self.start(snapshot_scheduler=StubScheduler())
        self.assertEqual(self.ptz("left"), (200, {"ok": True}))
        status, j = self.request("POST", "/api/ptz", json.dumps({"x": 1}), {"Content-Type": "application/json"})
        self.assertEqual(json.loads(j)["error"], "unknown_direction")


class DetectionPageTests(ServerCase):
    def test_page_reports_detections_from_inside_the_detection_script(self):
        self.start()
        html = self.request("GET", "/")[1].decode()
        end = html.index("</html>")
        self.assertEqual(html[end:].strip(), "</html>")  # nothing after the document
        module = html[html.index('<script type="module">'):end]
        self.assertIn('fetch("/api/detection"', module)
        tick = module[module.index("async function tick()"):]
        self.assertIn("if(persons.length>0)reportDetection(persons.length);", tick)

    def test_detection_runs_on_full_resolution_frame_not_on_the_img(self):
        """tf.js sizes an <img> by its displayed size: boxes would be in screen units and drawn shrunk to the top-left."""
        self.start()
        html = self.request("GET", "/")[1].decode()
        module = html[html.index('<script type="module">'):html.index("</html>")]
        self.assertNotIn("model.detect(vid", module)
        self.assertIn("model.detect(frame,", module)
        self.assertIn("frameCtx.drawImage(vid,0,0,nw,nh)", module)
        self.assertIn("lastNatural=[nw,nh]", module)


class MainStartupPruneTests(unittest.TestCase):
    """main() prunes the snapshot folder once before serving; no camera, ffmpeg or real signal handler is involved."""

    def run_main(self):
        events = []

        class FakeSnapshots:
            def prune_now(self):
                events.append("prune")

            def cancel(self):
                events.append("cancel")

        class FakeServer:
            def serve_forever(self):
                events.append("serve")

            def server_close(self):
                events.append("close")

        app = mock.Mock(snapshots=FakeSnapshots())
        with (
            mock.patch.object(server.cfg, "load_config", return_value=CONFIG),
            mock.patch.object(server.video, "ffmpeg_available", return_value=True),
            mock.patch.object(server.video, "kill_all"),
            mock.patch.object(server, "App", return_value=app),
            mock.patch.object(server, "make_server", return_value=FakeServer()),
            mock.patch.object(server.signal, "signal") as set_handler,
        ):
            code = server.main([])
        return code, events, set_handler

    def test_prunes_once_before_serving(self):
        code, events, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(events, ["prune", "serve", "close", "cancel"])

    def test_ctrl_c_during_prune_stops_the_real_server_cleanly(self):
        """A real Ctrl+C during the startup prune calls the installed SIGINT handler (it raises nothing). The real
        server's serve_forever() must then return at once, and main() close the server and cancel the timer."""
        events, handlers = [], {}

        class Snapshots:
            def prune_now(self):
                events.append("prune")
                # what Ctrl+C does now that main() installed its handler; same signature as the signal module uses
                handlers[server.signal.SIGINT](server.signal.SIGINT, None)

            def cancel(self):
                events.append("cancel")

        app = mock.Mock(snapshots=Snapshots())
        real = server.make_server(app, 0)  # real ThreadingHTTPServer on a free loopback port
        self.addCleanup(real.server_close)
        result = {}

        def record_handler(sig, fn):
            handlers[sig] = fn

        # Patches are applied in this thread and undone only after the worker has stopped, so a regression where
        # main() keeps serving cannot leak patched modules or a bound socket into later tests.
        with (
            mock.patch.object(server.cfg, "load_config", return_value=CONFIG),
            mock.patch.object(server.video, "ffmpeg_available", return_value=True),
            mock.patch.object(server.video, "kill_all"),
            mock.patch.object(server, "App", return_value=app),
            mock.patch.object(server, "make_server", return_value=real),
            mock.patch.object(server.signal, "signal", side_effect=record_handler),
        ):
            t = threading.Thread(target=lambda: result.update(code=server.main([])), daemon=True)
            t.start()
            t.join(5)
            hung = t.is_alive()
            if hung:  # tear down before the patches are undone
                threading.Thread(target=real.shutdown, daemon=True).start()
                t.join(5)
        self.assertFalse(hung, "main() kept serving after Ctrl+C during the prune")
        self.assertEqual(result.get("code"), 0)
        self.assertEqual(events, ["prune", "cancel"])
        self.assertEqual(real.socket.fileno(), -1)  # server_close() ran


if __name__ == "__main__":
    unittest.main()
