"""ffmpeg RTSP -> MJPEG frames. ffmpeg is spawned without a shell and always cleaned up."""
from __future__ import annotations

import collections
import shutil
import subprocess
import threading
from typing import Callable, Iterator

SOI, EOI = b"\xff\xd8", b"\xff\xd9"


class StreamError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


class FrameSplitter:
    """Split a concatenated JPEG byte stream into frames (SOI .. EOI)."""

    def __init__(self) -> None:
        self._buf = b""

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        frames = []
        while True:
            start = self._buf.find(SOI)
            if start < 0:
                # keep a trailing 0xFF: its 0xD8 may arrive in the next read
                self._buf = self._buf[-1:] if self._buf.endswith(SOI[:1]) else b""
                break
            end = self._buf.find(EOI, start + 2)
            if end < 0:
                self._buf = self._buf[start:]
                break
            frames.append(self._buf[start:end + 2])
            self._buf = self._buf[end + 2:]
        return frames


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


RTSP_TIMEOUT_US = 5_000_000  # ffmpeg has no default: a dead or wrong host would hang forever


def build_command(url: str) -> list[str]:
    return ["ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp",
            "-timeout", str(RTSP_TIMEOUT_US), "-i", url,
            "-f", "mjpeg", "-q:v", "5", "-r", "10", "pipe:1"]


_active: set = set()
_active_lock = threading.Lock()


def kill_process(proc) -> None:
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
                proc.wait(timeout=2)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    with _active_lock:
        _active.discard(proc)


def kill_all() -> None:
    with _active_lock:
        procs = list(_active)
    for p in procs:
        kill_process(p)


def classify_stderr(text: str) -> str:
    low = text.lower()
    if "401" in low or "unauthorized" in low or "authorization" in low:
        return "auth_failed"
    return "camera_unreachable"


def stream_frames(cmd: list[str], redact: Callable[[str], str] = lambda s: s,
                  popen=subprocess.Popen) -> Iterator[bytes]:
    """Yield JPEG frames. The child is killed when the generator is closed or fails."""
    try:
        proc = popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False)
    except FileNotFoundError:
        raise StreamError("ffmpeg_missing", "ffmpeg not found") from None
    with _active_lock:
        _active.add(proc)
    tail: collections.deque[str] = collections.deque(maxlen=10)

    def drain() -> None:
        try:
            for line in iter(proc.stderr.readline, b""):
                tail.append(redact(line.decode("utf-8", "replace").strip()))
        except Exception:
            pass

    drain_thread = threading.Thread(target=drain, daemon=True)
    drain_thread.start()
    splitter, got_frame = FrameSplitter(), False
    reader = proc.stdout.read1 if hasattr(proc.stdout, "read1") else proc.stdout.read
    try:
        while True:
            chunk = reader(65536)
            if not chunk:
                break
            for frame in splitter.feed(chunk):
                got_frame = True
                yield frame
        if not got_frame:
            drain_thread.join(timeout=2)  # let a late '401' line arrive before classifying
            raise StreamError(classify_stderr(" ".join(tail)), "; ".join(tail))
    finally:
        kill_process(proc)
