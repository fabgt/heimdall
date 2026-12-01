"""Person snapshots: save one camera frame 1 s after a person is detected, then wait 5 s before the next one.

Timeline for one snapshot:
    detection at t  ->  frame saved at t + DELAY  ->  detections ignored until (save time) + COOLDOWN
Detections that arrive while a snapshot is pending or during the cooldown are ignored (not queued).
If no fresh frame is available when the timer fires, nothing is saved and no cooldown starts.
After each save, the oldest person-*.jpg files beyond MAX_FILES are deleted (no other file is touched).

Pure logic with injectable clock, timer and wall clock, so tests need no real time or disk layout.
"""
from __future__ import annotations

import datetime
import sys
import threading
import time
from pathlib import Path
from typing import Callable

DELAY = 1.0  # seconds between the detection and the picture
COOLDOWN = 5.0  # seconds after a picture during which detections are ignored
MAX_FRAME_AGE = 2.0  # a frame older than this is not saved (stream stalled or closed)
MAX_FILES = 1000  # snapshots kept; at ~6 s apart this is about 1.7 h of continuous presence
DEFAULT_DIR = Path(__file__).resolve().parent / "snapshots"  # gitignored


class LatestFrame:
    """Thread-safe holder of the most recent frame from any open stream."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._frame: bytes | None = None
        self._at = 0.0

    def put(self, frame: bytes) -> None:
        with self._lock:
            self._frame, self._at = frame, self._clock()

    def get(self, max_age: float = MAX_FRAME_AGE) -> bytes | None:
        with self._lock:
            if self._frame is None or self._clock() - self._at > max_age:
                return None
            return self._frame


def snapshot_name(now: datetime.datetime) -> str:
    """person-20261201-142305-123.jpg (local time, milliseconds); sorts chronologically."""
    return now.strftime("person-%Y%m%d-%H%M%S-") + f"{now.microsecond // 1000:03d}.jpg"


class SnapshotScheduler:
    """Decides when to take a picture; `on_detection` returns what it did, for the API reply and tests."""

    def __init__(self, latest: LatestFrame, folder: Path = DEFAULT_DIR, delay: float = DELAY,
                 cooldown: float = COOLDOWN, clock: Callable[[], float] = time.monotonic,
                 timer: Callable[[float, Callable[[], None]], object] | None = None,
                 wall: Callable[[], datetime.datetime] = datetime.datetime.now, max_files: int = MAX_FILES,
                 log: Callable[[str], None] | None = None):
        self.latest = latest
        self.folder = Path(folder)
        self.delay, self.cooldown = delay, cooldown
        self.max_files = max_files
        self._log = log or (lambda msg: print(msg, file=sys.stderr))
        self._clock, self._wall = clock, wall
        self._timer = timer or self._thread_timer
        self._lock = threading.Lock()
        self._pending = None  # timer handle while a picture is scheduled
        self._quiet_until = 0.0  # monotonic time before which detections are ignored
        self.saved: list[Path] = []

    @staticmethod
    def _thread_timer(delay: float, fn: Callable[[], None]):
        t = threading.Timer(delay, fn)
        t.daemon = True
        t.start()
        return t

    def on_detection(self, persons: int) -> str:
        """Returns 'scheduled', 'pending', 'cooldown' or 'ignored' (no person)."""
        if persons < 1:
            return "ignored"
        with self._lock:
            if self._pending is not None:
                return "pending"
            if self._clock() < self._quiet_until:
                return "cooldown"
            self._pending = True  # placeholder until the timer handle exists (timer may fire at once in tests)
        handle = self._timer(self.delay, self._fire)
        with self._lock:
            if self._pending is True:
                self._pending = handle
        return "scheduled"

    def _fire(self) -> None:
        try:
            frame = self.latest.get()
            if frame is None:
                return
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / snapshot_name(self._wall())
            n = 1
            while path.exists():  # two pictures in the same millisecond (only possible in tests)
                path = path.with_name(f"{path.stem}-{n}.jpg")
                n += 1
            path.write_bytes(frame)
            with self._lock:
                self.saved.append(path)
                self._quiet_until = self._clock() + self.cooldown
            self._log(f"snapshot saved: {path.name}")
            self._prune(keep=path)  # handles its own errors: the picture is saved whatever happens here
        except OSError as exc:
            self._log(f"warning: snapshot not saved: {exc.strerror or exc}")
        finally:
            with self._lock:
                self._pending = None

    def _prune(self, keep: Path) -> None:
        """Delete the oldest person-*.jpg beyond max_files, never `keep` (the picture just saved).

        Names sort chronologically (snapshot_name) only while the local clock moves forward; after a DST fall-back
        or a clock reset the newest name can sort first, which is why the picture just saved is excluded explicitly.
        """
        try:
            others = sorted(f for f in self.folder.glob("person-*.jpg") if f.is_file() and f != keep)
        except OSError as exc:
            self._log(f"warning: old snapshots not checked: {exc.strerror or exc}")
            return
        for old in others[:max(0, len(others) - max(self.max_files - 1, 0))]:
            try:
                old.unlink()
            except OSError as exc:
                self._log(f"warning: old snapshot not deleted: {exc.strerror or exc}")

    def cancel(self) -> None:
        """Cancel a pending picture (server shutdown)."""
        with self._lock:
            handle, self._pending = self._pending, None
        if handle is not None and hasattr(handle, "cancel"):
            handle.cancel()
