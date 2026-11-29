"""Tests for tools/tasks/board.py (stdlib unittest).

Run: python -m unittest discover -s tools/tasks/tests -v
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import board  # noqa: E402
import tasks  # noqa: E402

TODAY = dt.date(2026, 12, 1)


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def cmd(self, module, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = module.main(["--root", str(self.root), *args])
        return code, out.getvalue()

    def new(self, title: str, owner: str = "senior-developer", *extra: str) -> None:
        self.cmd(tasks, "new", "--title", title, "--owner", owner, "--from", "system-architect", *extra)

    def dates(self, ages: dict[str, int]):
        def git_dates(root, today):
            return {p.relative_to(root).as_posix(): today - dt.timedelta(days=ages.get(p.name[:6], 0))
                    for p in (root / "docs/tasks").glob("T-*.md")}
        return mock.patch.object(board, "git_dates", git_dates)

    def build(self, ages: dict[str, int] | None = None, today: dt.date = TODAY) -> str:
        with self.dates(ages or {}):
            code, _ = self.cmd(board, "--today", today.isoformat())
        self.assertEqual(code, 0)
        return (self.root / "docs/tasks/BOARD.md").read_text(encoding="utf-8")

    def test_tasks_land_in_the_right_columns(self):
        self.new("Platform", "infra-architect")                            # T-0001 in progress
        self.new("Service", "senior-developer", "--depends", "T-0001")     # T-0002 planned
        self.new("Tests", "senior-tester", "--priority", "P1")             # T-0003 ready
        self.new("Decide", "system-architect")                             # T-0004 needs-human
        self.new("Old", "senior-developer")                                # T-0005 cancelled
        self.cmd(tasks, "set", "T-0001", "--status", "in-progress")
        self.cmd(tasks, "set", "T-0004", "--status", "needs-human")
        self.cmd(tasks, "set", "T-0005", "--status", "cancelled")
        data = None
        with mock.patch.object(board, "git_dates", lambda r, t: {}):
            data = board.collect(self.root, TODAY)
        ids = {c: [x["task"]["id"] for x in data["columns"][c]] for c in board.COLUMNS}
        self.assertEqual(ids, {"Planned": ["T-0002"], "Ready": ["T-0003"], "In progress": ["T-0001"],
                               "Review": [], "Blocked": ["T-0004"], "Done": []})
        self.assertTrue(any("T-0004 needs a human decision" in a for a in data["attention"]))

    def test_markdown_board_and_stale_flag(self):
        self.new("Pipe | title", "infra-architect", "--milestone", "M3")
        self.cmd(tasks, "set", "T-0001", "--status", "in-progress")
        md = self.build({"T-0001": 5})
        self.assertIn("## Status", md)
        self.assertIn("_No status summary yet", md)
        self.assertIn("| 0 | 0 | 1 | 0 | 0 | 0 |", md)
        self.assertIn("[**T-0001**](T-0001-pipe-title.md) P2<br>Pipe \\| title<br>_infra-architect_ → code-reviewer"
                      "<br>M3<br>**stale 5 d**", md)
        self.assertIn("T-0001 has been in-progress for 5 days", md)
        html_page = (self.root / ".kanban/board.html").read_text(encoding="utf-8")
        self.assertIn("Pipe | title", html_page)
        self.assertIn("stale 5 d", html_page)

    def test_status_summary_is_included_and_escaped_in_html(self):
        (self.root / "docs/tasks").mkdir(parents=True)
        (self.root / "docs/tasks/status.md").write_text("M1 on track. <b>risk</b>: none.", encoding="utf-8")
        self.build()
        html_page = (self.root / ".kanban/board.html").read_text(encoding="utf-8")
        self.assertIn("&lt;b&gt;risk&lt;/b&gt;", html_page)
        self.assertIn("M1 on track.", (self.root / "docs/tasks/BOARD.md").read_text(encoding="utf-8"))

    def test_done_is_capped_and_most_recent_first(self):
        for i in range(12):
            self.new(f"Task {i}", "human")
        for i in range(1, 13):
            self.cmd(tasks, "set", f"T-{i:04d}", "--status", "review")
            self.cmd(tasks, "set", f"T-{i:04d}", "--status", "done", "--as", "human")
        md = self.build({f"T-{i:04d}": i for i in range(1, 13)})
        self.assertIn("_Done shows the 10 most recent of 12._", md)
        self.assertLess(md.index("T-0001**"), md.index("T-0010**"))
        self.assertNotIn("T-0012**", md)  # oldest

    def test_check_ignores_the_calendar(self):
        self.new("Old work", "infra-architect")
        self.cmd(tasks, "set", "T-0001", "--status", "in-progress")
        self.build({"T-0001": 4})
        later = (TODAY + dt.timedelta(days=6)).isoformat()
        with self.dates({"T-0001": 10}):  # six days later: new date stamp and stale age, no task change
            self.assertEqual(self.cmd(board, "--check", "--today", later)[0], 0)

    def test_check_ignores_a_task_turning_stale(self):
        self.new("Fresh work", "infra-architect")
        self.cmd(tasks, "set", "T-0001", "--status", "in-progress")
        md = self.build({"T-0001": 1})  # not stale yet: "Needs attention" says Nothing.
        self.assertIn("## Needs attention\n\nNothing.", md)
        later = (TODAY + dt.timedelta(days=3)).isoformat()
        with self.dates({"T-0001": 4}):  # now stale, nothing else changed
            self.assertEqual(self.cmd(board, "--check", "--today", later)[0], 0)

    def test_every_header_value_is_escaped_in_the_table(self):
        self.new("Pipes", "senior-developer", "--milestone", "M1 | M2")
        md = self.build()
        row = next(line for line in md.splitlines() if "T-0001**" in line)
        self.assertEqual(row.count(" | "), len(board.COLUMNS) - 1, row)
        self.assertIn("M1 \\| M2", row)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_git_dates_reads_the_whole_folder_in_one_go(self):
        env = {**os.environ, "GIT_COMMITTER_DATE": "2026-11-01T10:00:00", "GIT_AUTHOR_DATE": "2026-11-01T10:00:00"}
        run = lambda *a: subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True,  # noqa: E731
                                        env=env)
        run("init", "-q")
        run("config", "user.email", "t@example.com")
        run("config", "user.name", "T")
        run("config", "commit.gpgsign", "false")
        self.new("Committed")
        self.new("Changed later")
        run("add", "-A")
        run("commit", "-q", "-m", "tasks")
        self.cmd(tasks, "set", "T-0002", "--priority", "P1")  # uncommitted change
        with mock.patch.object(board.subprocess, "run", wraps=subprocess.run) as spy:
            dates = board.git_dates(self.root, TODAY)
        self.assertEqual(spy.call_count, 2)
        by_id = {k.split("/")[-1][:6]: v for k, v in dates.items()}
        self.assertEqual(by_id["T-0002"], TODAY)
        self.assertEqual(by_id["T-0001"], dt.date(2026, 11, 1))  # the commit's committer date

    def test_check_reports_an_outdated_board(self):
        self.new("One")
        with mock.patch.object(board, "git_dates", lambda r, t: {}):
            self.assertEqual(self.cmd(board, "--check", "--today", TODAY.isoformat())[0], 1)
            self.cmd(board, "--today", TODAY.isoformat(), "--no-html")
            self.assertEqual(self.cmd(board, "--check", "--today", TODAY.isoformat())[0], 0)
            self.new("Two")
            self.assertEqual(self.cmd(board, "--check", "--today", TODAY.isoformat())[0], 1)
        self.assertFalse((self.root / ".kanban").exists())

    def test_without_git_tasks_count_as_changed_today(self):
        self.new("No git")
        self.assertEqual(board.git_dates(self.root, TODAY), {})
        data = board.collect(self.root, TODAY)
        self.assertEqual(data["columns"]["Ready"][0]["changed"], TODAY)


if __name__ == "__main__":
    unittest.main()
