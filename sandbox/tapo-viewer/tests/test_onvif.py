import unittest
import xml.etree.ElementTree as ET

import helpers  # noqa: F401
import onvif

SOAP = '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body>%s</s:Body></s:Envelope>'
CAPS = SOAP % ('<tds:GetCapabilitiesResponse xmlns:tds="%s" xmlns:tt="%s"><tds:Capabilities>'
               "<tt:Media><tt:XAddr>http://cam:2020/onvif/media</tt:XAddr></tt:Media>"
               "<tt:PTZ><tt:XAddr>http://cam:2020/onvif/ptz</tt:XAddr></tt:PTZ>"
               "</tds:Capabilities></tds:GetCapabilitiesResponse>") % (onvif.NS_TDS, onvif.NS_TT)
PROFILES = SOAP % ('<trt:GetProfilesResponse xmlns:trt="%s"><trt:Profiles token="profile_1"/>'
                   "</trt:GetProfilesResponse>") % onvif.NS_TRT
OK = SOAP % "<x/>"
FAULT = SOAP % "<s:Fault><s:Code><s:Value>s:Sender</s:Value></s:Code><s:Reason><s:Text>%s</s:Text></s:Reason></s:Fault>"
TIME = SOAP % ("<tds:GetSystemDateAndTimeResponse xmlns:tds='%s' xmlns:tt='%s'><tds:SystemDateAndTime>"
               "<tt:UTCDateTime><tt:Time><tt:Hour>1</tt:Hour><tt:Minute>2</tt:Minute><tt:Second>3</tt:Second></tt:Time>"
               "<tt:Date><tt:Year>2020</tt:Year><tt:Month>1</tt:Month><tt:Day>2</tt:Day></tt:Date></tt:UTCDateTime>"
               "</tds:SystemDateAndTime></tds:GetSystemDateAndTimeResponse>") % (onvif.NS_TDS, onvif.NS_TT)


class DigestTests(unittest.TestCase):
    def test_known_vector_from_ws_security_spec(self):
        import base64
        nonce = base64.b64decode("LKqI6G/AikKCQrN0zqZFlg==")
        self.assertEqual(onvif.password_digest(nonce, "2010-09-16T07:50:45Z", "userpassword"),
                         "tuOSpGlFlIXsozq4HFNeeGeFLEI=")

    def test_header_and_envelope_are_valid_xml(self):
        header = onvif.security_header("bob", "pw", nonce=b"0123456789abcdef", created="2020-01-01T00:00:00Z")
        root = ET.fromstring(onvif.envelope("<Ping/>", header))
        text = ET.tostring(root, encoding="unicode")
        self.assertIn("PasswordDigest", text)
        self.assertIn("<ns1:Username" if "ns1:" in text else "Username", text)
        self.assertNotIn(">pw<", text)  # clear-text password never sent

    def test_username_is_escaped(self):
        header = onvif.security_header("a<b&c", "pw")
        ET.fromstring(onvif.envelope("<Ping/>", header))


class FakeCamera:
    """Scripted transport: records (url, body) and answers by SOAP action name."""

    def __init__(self, overrides=None):
        self.calls = []
        self.overrides = overrides or {}

    def __call__(self, url, body, timeout=5.0):
        self.calls.append((url, body))
        for action, response in self.overrides.items():
            if f"<{action} " in body or f"<{action}>" in body or f"<{action}/>" in body:
                r = response(body) if callable(response) else response
                if isinstance(r, Exception):
                    raise r
                return r
        defaults = {"GetCapabilities": (200, CAPS), "GetProfiles": (200, PROFILES)}
        for action, r in defaults.items():
            if f"<{action} " in body:
                return r
        return 200, OK

    def actions(self):
        import re
        out = []
        for _, body in self.calls:
            m = re.search(r"<s:Body><(\w+)", body)
            out.append(m.group(1))
        return out


def client(cam):
    return onvif.OnvifClient("cam", "bob", "pw", transport=cam, sleep=lambda s: None)


class ClientTests(unittest.TestCase):
    def test_move_discovers_then_continuous_move_and_stop(self):
        cam = FakeCamera()
        client(cam).move("left")
        self.assertEqual(cam.actions(), ["GetCapabilities", "GetProfiles", "ContinuousMove", "Stop"])
        move = [b for _, b in cam.calls if "<ContinuousMove" in b][0]
        self.assertIn('x="-0.5"', move)
        self.assertIn("profile_1", move)
        self.assertEqual(cam.calls[2][0], "http://cam:2020/onvif/ptz")
        self.assertEqual(cam.calls[1][0], "http://cam:2020/onvif/media")

    def test_discovery_is_cached(self):
        cam = FakeCamera()
        c = client(cam)
        c.move("up")
        c.move("down")
        self.assertEqual(cam.actions().count("GetCapabilities"), 1)

    def test_stop_sent_even_if_sleep_raises(self):
        cam = FakeCamera()

        def boom(_):
            raise KeyboardInterrupt
        c = onvif.OnvifClient("cam", "bob", "pw", transport=cam, sleep=boom)
        with self.assertRaises(KeyboardInterrupt):
            c.move("up")
        self.assertEqual(cam.actions()[-1], "Stop")

    def test_relative_move_fallback(self):
        cam = FakeCamera({"ContinuousMove": (500, FAULT % "ActionNotSupported")})
        client(cam).move("right")
        self.assertEqual(cam.actions()[-3:], ["ContinuousMove", "RelativeMove", "Stop"])

    def test_home_unsupported(self):
        cam = FakeCamera({"GotoHomePosition": (500, FAULT % "ActionNotSupported")})
        with self.assertRaises(onvif.OnvifUnsupported):
            client(cam).move("home")

    def test_auth_failed_http_401(self):
        cam = FakeCamera({"GetCapabilities": (401, "")})
        with self.assertRaises(onvif.OnvifAuthFailed):
            client(cam).move("up")

    def test_auth_failed_fault(self):
        cam = FakeCamera({"GetCapabilities": (400, FAULT % "Sender not Authorized"),
                          "GetSystemDateAndTime": (200, TIME)})
        with self.assertRaises(onvif.OnvifAuthFailed):
            client(cam).move("up")

    def test_clock_skew_retry_uses_camera_time(self):
        state = {"n": 0}

        def caps(body):
            state["n"] += 1
            return (400, FAULT % "Sender not Authorized") if state["n"] == 1 else (200, CAPS)
        cam = FakeCamera({"GetCapabilities": caps, "GetSystemDateAndTime": (200, TIME)})
        client(cam).move("up")
        retried = [b for _, b in cam.calls if "<GetCapabilities" in b][1]
        self.assertIn("2020-01-02T01:02:", retried)

    def test_unreachable(self):
        cam = FakeCamera({"GetCapabilities": onvif.OnvifUnreachable("x")})
        with self.assertRaises(onvif.OnvifUnreachable):
            client(cam).move("up")

    def test_no_ptz_service(self):
        empty = SOAP % "<tds:GetServicesResponse xmlns:tds='%s'/>" % onvif.NS_TDS
        cam = FakeCamera({"GetCapabilities": (200, SOAP % "<x/>"), "GetServices": (200, empty)})
        with self.assertRaises(onvif.OnvifUnsupported):
            client(cam).move("up")


def logins(cam):
    """Number of authenticated requests (each one is a login attempt the camera can count)."""
    return sum(1 for _, b in cam.calls if "UsernameToken" in b)


def time_now_response():
    from datetime import datetime, timezone
    n = datetime.now(timezone.utc)
    return (TIME
            .replace("<tt:Hour>1<", f"<tt:Hour>{n.hour}<")
            .replace("<tt:Minute>2<", f"<tt:Minute>{n.minute}<")
            .replace("<tt:Second>3<", f"<tt:Second>{n.second}<")
            .replace("2020", str(n.year))
            .replace("<tt:Month>1<", f"<tt:Month>{n.month}<")
            .replace("<tt:Day>2<", f"<tt:Day>{n.day}<"))


class LoginBudgetTests(unittest.TestCase):
    def test_wrong_password_correct_clock_costs_one_login(self):
        cam = FakeCamera({"GetCapabilities": (401, ""), "GetSystemDateAndTime": (200, time_now_response())})
        with self.assertRaises(onvif.OnvifAuthFailed):
            client(cam).ensure_ready()
        self.assertEqual(logins(cam), 1)

    def test_wrong_password_skewed_clock_costs_at_most_two_logins(self):
        cam = FakeCamera({"GetCapabilities": (401, ""), "GetSystemDateAndTime": (200, TIME)})
        with self.assertRaises(onvif.OnvifAuthFailed):
            client(cam).ensure_ready()
        self.assertEqual(logins(cam), 2)

    def test_second_attempt_with_known_offset_does_not_retry(self):
        cam = FakeCamera({"GetCapabilities": (401, ""), "GetSystemDateAndTime": (200, TIME)})
        c = client(cam)
        for _ in range(2):
            with self.assertRaises(onvif.OnvifAuthFailed):
                c.ensure_ready()
        self.assertEqual(logins(cam), 3)  # 2 for the first attempt, 1 for the second (offset unchanged)


class MalformedTimeTests(unittest.TestCase):
    def sync(self, response):
        cam = FakeCamera({"GetSystemDateAndTime": (200, response)})
        client(cam)._sync_clock()

    def test_missing_field_raises_onvif_error(self):
        self.sync_bad(TIME.replace("<tt:Minute>2</tt:Minute>", ""))

    def test_non_integer_raises_onvif_error(self):
        self.sync_bad(TIME.replace("<tt:Year>2020<", "<tt:Year>abcd<"))

    def test_out_of_range_raises_onvif_error(self):
        self.sync_bad(TIME.replace("<tt:Month>1<", "<tt:Month>13<"))

    def test_empty_field_raises_onvif_error(self):
        self.sync_bad(TIME.replace("<tt:Day>2</tt:Day>", "<tt:Day/>"))

    def sync_bad(self, response):
        with self.assertRaises(onvif.OnvifError):
            self.sync(response)

    def test_malformed_time_during_auth_retry_is_an_auth_failure_not_a_crash(self):
        cam = FakeCamera({"GetCapabilities": (401, ""),
                          "GetSystemDateAndTime": (200, TIME.replace("<tt:Year>2020<", "<tt:Year>x<"))})
        with self.assertRaises(onvif.OnvifAuthFailed):
            client(cam).ensure_ready()


if __name__ == "__main__":
    unittest.main()
