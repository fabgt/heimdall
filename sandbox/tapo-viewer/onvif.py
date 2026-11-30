"""Minimal ONVIF PTZ client (SOAP + WS-Security UsernameToken PasswordDigest)."""
from __future__ import annotations

import base64
import hashlib
import os
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape

NS_SOAP = "http://www.w3.org/2003/05/soap-envelope"
NS_TDS = "http://www.onvif.org/ver10/device/wsdl"
NS_TRT = "http://www.onvif.org/ver10/media/wsdl"
NS_TPTZ = "http://www.onvif.org/ver20/ptz/wsdl"
NS_TT = "http://www.onvif.org/ver10/schema"
NS_WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
NS_WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
PW_DIGEST = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest"
B64_TYPE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"

SPEED = 0.5
MOVE_SECONDS = 0.4
VECTORS = {"up": (0.0, SPEED), "down": (0.0, -SPEED), "left": (-SPEED, 0.0), "right": (SPEED, 0.0)}
REL_STEP = 0.1
SKEW_CHANGE = timedelta(seconds=2)  # camera time has 1 s resolution; smaller differences are jitter


class OnvifError(Exception):
    """Generic camera/PTZ failure."""


class OnvifUnreachable(OnvifError):
    pass


class OnvifAuthFailed(OnvifError):
    pass


class OnvifUnsupported(OnvifError):
    pass


def password_digest(nonce: bytes, created: str, password: str) -> str:
    return base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()


def utc_stamp(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def security_header(user: str, password: str, nonce: bytes | None = None, created: str | None = None) -> str:
    nonce = os.urandom(16) if nonce is None else nonce
    created = created or utc_stamp(datetime.now(timezone.utc))
    return (f'<wsse:Security xmlns:wsse="{NS_WSSE}" xmlns:wsu="{NS_WSU}"><wsse:UsernameToken>'
            f"<wsse:Username>{escape(user)}</wsse:Username>"
            f'<wsse:Password Type="{PW_DIGEST}">{password_digest(nonce, created, password)}</wsse:Password>'
            f'<wsse:Nonce EncodingType="{B64_TYPE}">{base64.b64encode(nonce).decode()}</wsse:Nonce>'
            f"<wsu:Created>{created}</wsu:Created></wsse:UsernameToken></wsse:Security>")


def envelope(body: str, header: str = "") -> str:
    head = f"<s:Header>{header}</s:Header>" if header else ""
    return (f'<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="{NS_SOAP}">'
            f"{head}<s:Body>{body}</s:Body></s:Envelope>")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_all(root: ET.Element, name: str) -> list[ET.Element]:
    return [e for e in root.iter() if _local(e.tag) == name]


def urllib_transport(url: str, body: str, timeout: float = 5.0) -> tuple[int, str]:
    req = urllib.request.Request(url, data=body.encode(), method="POST",
                                 headers={"Content-Type": "application/soap+xml; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        raise OnvifUnreachable("camera unreachable") from exc


class OnvifClient:
    def __init__(self, host: str, user: str, password: str, port: int = 2020,
                 transport=urllib_transport, sleep=time.sleep):
        self.user, self.password = user, password
        self.device_url = f"http://{host}:{port}/onvif/device_service"
        self._transport, self._sleep = transport, sleep
        self._offset = timedelta(0)
        self._ptz_url: str | None = None
        self._media_url: str | None = None
        self._token: str | None = None
        self._lock = threading.Lock()

    # -- low level -------------------------------------------------------
    def _call(self, url: str, body: str, auth: bool = True) -> ET.Element:
        header = ""
        if auth:
            created = utc_stamp(datetime.now(timezone.utc) + self._offset)
            header = security_header(self.user, self.password, created=created)
        status, text = self._transport(url, envelope(body, header))
        if status == 401:
            raise OnvifAuthFailed("auth failed")
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise OnvifError(f"unparseable response (HTTP {status})") from exc
        faults = _find_all(root, "Fault")
        if faults or status >= 400:
            blob = " ".join(t for e in faults for t in e.itertext()).lower()
            if "notauthorized" in blob or "not authorized" in blob or "sender not" in blob:
                raise OnvifAuthFailed("auth failed")
            if "notsupported" in blob or "not supported" in blob or "nohome" in blob:
                raise OnvifUnsupported("not supported by camera")
            raise OnvifError(f"SOAP fault (HTTP {status})")
        return root

    def _sync_clock(self) -> bool:
        """Adopt the camera's clock. True if the offset changed noticeably (so a retry can help)."""
        old = self._offset
        root = self._call(self.device_url, f'<GetSystemDateAndTime xmlns="{NS_TDS}"/>', auth=False)
        utc = next(iter(_find_all(root, "UTCDateTime")), None)
        if utc is None:
            raise OnvifError("no camera time")

        def num(n: str) -> int:
            return int(next(e.text for e in _find_all(utc, n)))
        try:
            cam = datetime(num("Year"), num("Month"), num("Day"), num("Hour"), num("Minute"),
                           num("Second"), tzinfo=timezone.utc)
        except (StopIteration, TypeError, ValueError, OverflowError) as exc:
            raise OnvifError("malformed camera time") from exc
        self._offset = cam - datetime.now(timezone.utc)
        return abs(self._offset - old) >= SKEW_CHANGE

    def _authed(self, url: str, body: str) -> ET.Element:
        try:
            return self._call(url, body)
        except OnvifAuthFailed:
            # Possibly clock skew: adopt the camera's time and retry once.
            # Retry only if the offset really changed: a wrong password costs at most one extra login.
            try:
                changed = self._sync_clock()
            except OnvifError:
                raise OnvifAuthFailed("auth failed") from None
            if not changed:
                raise OnvifAuthFailed("auth failed") from None
            return self._call(url, body)

    # -- discovery -------------------------------------------------------
    def ensure_ready(self) -> None:
        with self._lock:
            self._ensure_ready()

    def _ensure_ready(self) -> None:
        if self._ptz_url and self._token:
            return
        ptz = media = None
        try:
            root = self._authed(self.device_url, f'<GetCapabilities xmlns="{NS_TDS}"><Category>All</Category></GetCapabilities>')
            for cap in _find_all(root, "Capabilities"):
                for child in cap:
                    xaddr = next((e.text for e in child if _local(e.tag) == "XAddr"), None)
                    if _local(child.tag) == "PTZ":
                        ptz = xaddr
                    elif _local(child.tag) == "Media":
                        media = xaddr
        except OnvifUnsupported:
            pass
        if not ptz:
            root = self._authed(self.device_url, f'<GetServices xmlns="{NS_TDS}"><IncludeCapability>false</IncludeCapability></GetServices>')
            for svc in _find_all(root, "Service"):
                ns = next((e.text for e in svc if _local(e.tag) == "Namespace"), "")
                xaddr = next((e.text for e in svc if _local(e.tag) == "XAddr"), None)
                if ns == NS_TPTZ:
                    ptz = xaddr
                elif ns == NS_TRT:
                    media = xaddr
        if not ptz:
            raise OnvifUnsupported("camera has no PTZ service")
        root = self._authed(media or self.device_url, f'<GetProfiles xmlns="{NS_TRT}"/>')
        token = next((e.get("token") for e in _find_all(root, "Profiles") if e.get("token")), None)
        if not token:
            raise OnvifError("no media profile")
        self._ptz_url, self._media_url, self._token = ptz, media, token

    # -- PTZ -------------------------------------------------------------
    def _continuous(self, pan: float, tilt: float) -> None:
        self._authed(self._ptz_url, (
            f'<ContinuousMove xmlns="{NS_TPTZ}" xmlns:t="{NS_TT}"><ProfileToken>{escape(self._token)}</ProfileToken>'
            f'<Velocity><t:PanTilt x="{pan}" y="{tilt}"/></Velocity></ContinuousMove>'))

    def _relative(self, pan: float, tilt: float) -> None:
        self._authed(self._ptz_url, (
            f'<RelativeMove xmlns="{NS_TPTZ}" xmlns:t="{NS_TT}"><ProfileToken>{escape(self._token)}</ProfileToken>'
            f'<Translation><t:PanTilt x="{pan * REL_STEP / SPEED}" y="{tilt * REL_STEP / SPEED}"/></Translation></RelativeMove>'))

    def _stop(self) -> None:
        self._authed(self._ptz_url, (
            f'<Stop xmlns="{NS_TPTZ}"><ProfileToken>{escape(self._token)}</ProfileToken>'
            f"<PanTilt>true</PanTilt><Zoom>true</Zoom></Stop>"))

    def move(self, direction: str) -> None:
        if direction == "stop":
            with self._lock:
                self._ensure_ready()
                self._stop()
            return
        if direction == "home":
            with self._lock:
                self._ensure_ready()
                self._authed(self._ptz_url, (f'<GotoHomePosition xmlns="{NS_TPTZ}"><ProfileToken>'
                                             f"{escape(self._token)}</ProfileToken></GotoHomePosition>"))
            return
        pan, tilt = VECTORS[direction]
        with self._lock:
            self._ensure_ready()
            try:
                try:
                    self._continuous(pan, tilt)
                    self._sleep(MOVE_SECONDS)
                except (OnvifAuthFailed, OnvifUnreachable):
                    raise
                except OnvifError:
                    self._relative(pan, tilt)
            finally:
                try:
                    self._stop()
                except OnvifError:
                    pass
