import datetime
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import helpers
import snapshots


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class ManualTimer:
    """Records scheduled callbacks; the test fires them explicitly."""

    def __init__(self):
        self.calls = []

    def __call__(self, delay, fn):
        handle = Handle(delay, fn)
        self.calls.append(handle)
        return handle


class Handle:
    def __init__(self, delay, fn):
        self.delay, self.fn, self.cancelled = delay, fn, False

    def cancel(self):
        self.cancelled = True


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "snaps"
        self.clock, self.timer = Clock(), ManualTimer()
        self.latest = snapshots.LatestFrame(clock=self.clock)
        self.wall = datetime.datetime(2026, 12, 1, 14, 23, 5, 123456)
        self.logs = []
        self.sched = snapshots.SnapshotScheduler(self.latest, self.folder, clock=self.clock,
                                                 timer=self.timer, wall=lambda: self.wall, log=self.logs.append)

    def fire(self):
        self.timer.calls[-1].fn()

    def test_defaults_are_one_second_delay_and_five_second_cooldown(self):
        self.assertEqual((snapshots.DELAY, snapshots.COOLDOWN), (1.0, 5.0))

    def test_detection_schedules_picture_one_second_later(self):
        self.assertEqual(self.sched.on_detection(1), "scheduled")
        self.assertEqual(self.timer.calls[0].delay, 1.0)
        self.assertFalse(self.folder.exists())  # nothing saved before the timer fires
        self.clock.t += 1.0
        self.latest.put(helpers.FRAME)
        self.fire()
        files = list(self.folder.iterdir())
        self.assertEqual([f.name for f in files], ["person-20261201-142305-123.jpg"])
        self.assertEqual(files[0].read_bytes(), helpers.FRAME)

    def test_frame_taken_at_fire_time_not_at_detection(self):
        self.latest.put(b"\xff\xd8old\xff\xd9")
        self.sched.on_detection(2)
        self.latest.put(b"\xff\xd8new\xff\xd9")
        self.fire()
        self.assertEqual(self.sched.saved[0].read_bytes(), b"\xff\xd8new\xff\xd9")

    def test_zero_persons_ignored(self):
        self.assertEqual(self.sched.on_detection(0), "ignored")
        self.assertEqual(self.timer.calls, [])

    def test_detections_while_pending_are_not_queued(self):
        self.sched.on_detection(1)
        self.assertEqual(self.sched.on_detection(1), "pending")
        self.assertEqual(len(self.timer.calls), 1)

    def test_five_second_cooldown_after_picture(self):
        self.sched.on_detection(1)
        self.clock.t += 1.0
        self.latest.put(helpers.FRAME)
        self.fire()
        self.clock.t += 4.9
        self.assertEqual(self.sched.on_detection(1), "cooldown")
        self.clock.t += 0.1
        self.assertEqual(self.sched.on_detection(1), "scheduled")
        self.assertEqual(len(self.timer.calls), 2)

    def test_no_fresh_frame_saves_nothing_and_no_cooldown(self):
        self.latest.put(helpers.FRAME)
        self.clock.t += snapshots.MAX_FRAME_AGE + 0.1  # stream stalled
        self.sched.on_detection(1)
        self.fire()
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.sched.on_detection(1), "scheduled")

    def test_same_millisecond_does_not_overwrite(self):
        for _ in range(2):
            self.sched._quiet_until = 0
            self.latest.put(helpers.FRAME)
            self.sched.on_detection(1)
            self.fire()
        self.assertEqual(len(set(self.sched.saved)), 2)
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_cancel_stops_pending_picture(self):
        self.sched.on_detection(1)
        self.sched.cancel()
        self.assertTrue(self.timer.calls[0].cancelled)
        self.assertEqual(self.sched.on_detection(1), "scheduled")

    def test_disk_error_is_logged_and_clears_pending(self):
        self.folder.parent.joinpath("snaps").write_bytes(b"")  # a file where the folder should be
        self.latest.put(helpers.FRAME)
        self.sched.on_detection(1)
        self.fire()
        self.assertTrue(any("snapshot not saved" in m for m in self.logs))
        self.assertEqual(self.sched.saved, [])
        self.assertEqual(self.sched.on_detection(1), "scheduled")

    def test_saved_picture_is_logged_once_with_its_name_only(self):
        self.latest.put(helpers.FRAME)
        self.sched.on_detection(1)
        self.fire()
        self.assertEqual(self.logs, ["snapshot saved: person-20261201-142305-123.jpg"])

    def test_default_cap_is_1000(self):
        self.assertEqual(snapshots.MAX_FILES, 1000)
        self.assertEqual(self.sched.max_files, 1000)

    def test_oldest_snapshots_beyond_cap_are_deleted(self):
        self.sched.max_files = 3
        self.folder.mkdir(parents=True)
        old = [f"person-20261130-0000{i}0-000.jpg" for i in range(4)]  # older than the new picture
        for name in old:
            (self.folder / name).write_bytes(b"old")
        self.latest.put(helpers.FRAME)
        self.sched.on_detection(1)
        self.fire()
        kept = sorted(f.name for f in self.folder.iterdir())
        self.assertEqual(kept, [old[2], old[3], "person-20261201-142305-123.jpg"])

    def test_prune_never_touches_other_files(self):
        self.sched.max_files = 1
        self.folder.mkdir(parents=True)
        others = ["notes.txt", "a-person-1.jpg", "person-1.png", "keep.jpg"]
        for name in others:
            (self.folder / name).write_bytes(b"x")
        (self.folder / "person-20261130-000000-000.jpg").write_bytes(b"old")
        (self.folder / "person-sub.jpg").mkdir()  # a directory matching the pattern is not deleted
        self.latest.put(helpers.FRAME)
        self.sched.on_detection(1)
        self.fire()
        names = {f.name for f in self.folder.iterdir()}
        self.assertEqual(names, set(others) | {"person-sub.jpg", "person-20261201-142305-123.jpg"})

    def test_prune_error_is_logged_and_picture_still_saved(self):
        self.sched.max_files = 1
        self.folder.mkdir(parents=True)
        (self.folder / "person-20261130-000000-000.jpg").write_bytes(b"old")
        with mock.patch.object(Path, "unlink", side_effect=PermissionError(13, "Permission denied")):
            self.latest.put(helpers.FRAME)
            self.sched.on_detection(1)
            self.fire()
        self.assertEqual(len(self.sched.saved), 1)
        self.assertIn("warning: old snapshot not deleted: Permission denied", self.logs)
        self.assertEqual(self.sched.on_detection(1), "cooldown")  # the save counted

    def test_picture_just_saved_survives_a_clock_set_back(self):
        """DST fall-back or clock reset: the new name sorts before older ones but must not be deleted."""
        self.sched.max_files = 2
        self.folder.mkdir(parents=True)
        later = ["person-20261201-150000-000.jpg", "person-20261201-150500-000.jpg"]  # taken before the clock went back
        for name in later:
            (self.folder / name).write_bytes(b"old")
        self.latest.put(helpers.FRAME)
        self.sched.on_detection(1)
        self.fire()  # wall clock 14:23:05, sorts first
        kept = sorted(f.name for f in self.folder.iterdir())
        self.assertEqual(kept, ["person-20261201-142305-123.jpg", later[1]])
        self.assertEqual(self.logs, ["snapshot saved: person-20261201-142305-123.jpg"])

    def test_listing_error_during_prune_does_not_say_not_saved(self):
        self.latest.put(helpers.FRAME)
        real_glob = Path.glob

        def failing_glob(path, *a, **k):
            raise PermissionError(13, "Permission denied")

        Path.glob = failing_glob
        try:
            self.sched.on_detection(1)
            self.fire()
        finally:
            Path.glob = real_glob
        self.assertEqual(len(self.sched.saved), 1)
        self.assertEqual(self.logs, ["snapshot saved: person-20261201-142305-123.jpg",
                                     "warning: old snapshots not checked: Permission denied"])
        self.assertEqual(self.sched.on_detection(1), "cooldown")

    def test_cap_of_one_keeps_only_the_new_picture(self):
        self.sched.max_files = 1
        self.folder.mkdir(parents=True)
        (self.folder / "person-20261202-000000-000.jpg").write_bytes(b"old")  # newer name than the new picture
        self.latest.put(helpers.FRAME)
        self.sched.on_detection(1)
        self.fire()
        self.assertEqual([f.name for f in self.folder.iterdir()], ["person-20261201-142305-123.jpg"])

    def test_default_folder_is_gitignored_path(self):
        self.assertEqual(snapshots.DEFAULT_DIR, Path(snapshots.__file__).resolve().parent / "snapshots")

    def test_collisions_in_one_millisecond_count_up_without_suffix_pile_up(self):
        for _ in range(4):
            self.sched._quiet_until = 0
            self.latest.put(helpers.FRAME)
            self.sched.on_detection(1)
            self.fire()
        base = "person-20261201-142305-123"
        self.assertEqual(sorted(f.name for f in self.folder.iterdir()),
                         sorted([base + ".jpg", base + "-1.jpg", base + "-2.jpg", base + "-3.jpg"]))

    def test_failed_timer_start_clears_pending(self):
        def broken(delay, fn):
            raise RuntimeError("cannot start new thread")

        self.sched._timer = broken
        with self.assertRaises(RuntimeError):
            self.sched.on_detection(1)
        self.sched._timer = self.timer
        self.assertEqual(self.sched.on_detection(1), "scheduled")
        self.assertEqual(len(self.timer.calls), 1)

    def test_cancel_during_timer_creation_stops_that_timer(self):
        handles = []

        def timer(delay, fn):
            self.sched.cancel()  # between the placeholder and the stored handle
            handles.append(Handle(delay, fn))
            return handles[-1]

        self.sched._timer = timer
        self.sched.on_detection(1)
        self.assertTrue(handles[0].cancelled)
        self.assertEqual(self.sched.on_detection(1), "scheduled")  # not stuck pending

    def test_cancelled_timer_that_fires_anyway_saves_nothing_and_keeps_new_pending(self):
        self.latest.put(helpers.FRAME)
        self.sched.on_detection(1)
        stale = self.timer.calls[0]
        self.sched.cancel()
        self.sched.on_detection(1)  # a new schedule with a new token
        stale.fn()
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.sched.on_detection(1), "pending")  # the stale fire did not clear the new state


class RetentionTests(unittest.TestCase):
    NOW = 2_000_000_000.0
    DAY = 86400

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "snaps"
        self.folder.mkdir()
        self.clock, self.timer = Clock(), ManualTimer()
        self.latest = snapshots.LatestFrame(clock=self.clock)
        self.logs = []
        self.sched = snapshots.SnapshotScheduler(
            self.latest, self.folder, clock=self.clock, timer=self.timer, log=self.logs.append,
            wall=lambda: datetime.datetime(2026, 12, 1, 14, 23, 5, 123456), epoch=lambda: self.NOW)

    def make(self, name, age_days):
        path = self.folder / name
        path.write_bytes(b"x")
        mtime = self.NOW - age_days * self.DAY
        os.utime(path, (mtime, mtime))
        return path

    def save_one(self):
        self.latest.put(helpers.FRAME)
        self.sched.on_detection(1)
        self.timer.calls[-1].fn()

    def test_retention_is_seven_days(self):
        self.assertEqual(snapshots.RETENTION_DAYS, 7)

    def test_older_than_seven_days_deleted_newer_kept(self):
        self.make("person-20261120-000000-000.jpg", 7.01)
        self.make("person-20261121-000000-000.jpg", 30)
        keep = self.make("person-20261124-000000-000.jpg", 6.99)
        self.save_one()
        self.assertEqual(sorted(f.name for f in self.folder.iterdir()),
                         [keep.name, "person-20261201-142305-123.jpg"])

    def test_picture_just_saved_is_never_deleted_even_if_it_looks_old(self):
        self.sched._epoch = lambda: self.NOW + 30 * self.DAY  # everything, including the new file, is "old"
        self.save_one()
        self.assertEqual([f.name for f in self.folder.iterdir()], ["person-20261201-142305-123.jpg"])

    def test_retention_only_touches_regular_person_jpg_files(self):
        others = [self.make(n, 30) for n in ("notes.txt", "a-person-1.jpg", "person-1.png")]
        sub = self.folder / "person-sub.jpg"
        sub.mkdir()
        os.utime(sub, (self.NOW - 30 * self.DAY,) * 2)
        self.save_one()
        self.assertEqual({f.name for f in self.folder.iterdir()},
                         {o.name for o in others} | {"person-sub.jpg", "person-20261201-142305-123.jpg"})

    def test_retention_delete_error_is_logged_not_raised(self):
        self.make("person-20261101-000000-000.jpg", 30)
        with mock.patch.object(Path, "unlink", side_effect=PermissionError(13, "Permission denied")):
            self.save_one()
        self.assertIn("warning: old snapshot not deleted: Permission denied", self.logs)
        self.assertEqual(len(self.sched.saved), 1)

    def test_cap_still_applies_to_recent_files(self):
        self.sched.max_files = 2
        old = self.make("person-20261130-000000-000.jpg", 1)
        newer = self.make("person-20261130-000100-000.jpg", 1)
        self.save_one()
        self.assertEqual(sorted(f.name for f in self.folder.iterdir()),
                         [newer.name, "person-20261201-142305-123.jpg"])
        self.assertFalse(old.exists())

    def test_prune_now_applies_retention_and_cap(self):
        self.sched.max_files = 2
        self.make("person-20261101-000000-000.jpg", 30)
        self.make("person-20261129-000000-000.jpg", 2)
        newer = self.make("person-20261130-000000-000.jpg", 1)
        newest = self.make("person-20261130-000100-000.jpg", 1)
        self.sched.prune_now()
        self.assertEqual(sorted(f.name for f in self.folder.iterdir()), [newer.name, newest.name])

    def test_prune_now_deletes_expired_even_when_nothing_is_detected(self):
        self.make("person-20261101-000000-000.jpg", 30)
        self.sched.prune_now()
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(self.sched.saved, [])

    def test_prune_now_missing_folder_is_not_created(self):
        missing = self.folder / "nope"
        sched = snapshots.SnapshotScheduler(self.latest, missing, log=self.logs.append, epoch=lambda: self.NOW)
        sched.prune_now()
        self.assertFalse(missing.exists())

    def test_prune_now_never_raises_and_logs(self):
        with mock.patch.object(Path, "glob", side_effect=PermissionError(13, "Permission denied")):
            self.sched.prune_now()
        self.assertIn("warning: old snapshots not checked: Permission denied", self.logs)
        with mock.patch.object(self.sched, "_prune", side_effect=RuntimeError("boom")):
            self.sched.prune_now()
        self.assertTrue(any("boom" in m for m in self.logs))

    def test_vanished_file_is_skipped_and_scan_continues(self):
        gone = self.make("person-20261101-000000-000.jpg", 30)
        old = self.make("person-20261102-000000-000.jpg", 30)
        real_lstat = Path.lstat

        def lstat(path):
            if path.name == gone.name:
                raise FileNotFoundError(2, "No such file")
            return real_lstat(path)

        with mock.patch.object(Path, "lstat", lstat):
            self.sched.prune_now()
        self.assertFalse(old.exists())
        self.assertEqual(self.logs, [])

    def test_other_oserror_on_one_file_is_skipped_too(self):
        bad = self.make("person-20261101-000000-000.jpg", 30)
        old = self.make("person-20261102-000000-000.jpg", 30)
        real_lstat = Path.lstat

        def lstat(path):
            if path.name == bad.name:
                raise PermissionError(13, "Permission denied")
            return real_lstat(path)

        with mock.patch.object(Path, "lstat", lstat):
            self.sched.prune_now()
        self.assertFalse(old.exists())
        self.assertTrue(bad.exists())


class RealTimerTests(unittest.TestCase):
    def test_thread_timer_saves_after_delay(self):
        with tempfile.TemporaryDirectory() as tmp:
            latest = snapshots.LatestFrame()
            latest.put(helpers.FRAME)
            sched = snapshots.SnapshotScheduler(latest, Path(tmp), delay=0.05, log=lambda m: None)
            threads = []
            start = sched._thread_timer

            def timer(delay, fn):
                threads.append(start(delay, fn))
                return threads[-1]

            sched._timer = timer
            self.assertEqual(sched.on_detection(1), "scheduled")
            threads[0].join(5)  # returns when the whole timer function, including pruning, is done
            self.assertFalse(threads[0].is_alive())
            self.assertEqual(len(list(Path(tmp).glob("person-*.jpg"))), 1)


if __name__ == "__main__":
    unittest.main()
