"""Tests for tools/tasks/tasks.py (stdlib unittest).

Run: python -m unittest discover -s tools/tasks/tests -v
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tasks  # noqa: E402

REPO = Path(__file__).resolve().parents[3]


class TaskBoardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cmd(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = tasks.main(["--root", str(self.root), *args])
        return code, out.getvalue()

    def new(self, title: str, owner: str = "senior-developer", *extra: str) -> str:
        code, out = self.run_cmd("new", "--title", title, "--owner", owner, "--from", "system-architect", *extra)
        self.assertEqual(code, 0)
        return out.strip()

    def test_new_numbers_and_slugs(self):
        self.assertEqual(self.new("Implement MQTT endpoint!"), "docs/tasks/T-0001-implement-mqtt-endpoint.md")
        self.assertEqual(self.new("Load test M3", "senior-tester"), "docs/tasks/T-0002-load-test-m3.md")
        t = tasks.find(self.root, "T-0002")
        self.assertEqual((t["owner"], t["status"], t["priority"]), ("senior-tester", "open", "P2"))
        self.assertIn("## Acceptance criteria", t.body)

    def test_new_rejects_bad_input(self):
        for args in (["--owner", "nobody"], ["--owner", "senior-developer", "--priority", "P9"],
                     ["--owner", "senior-developer", "--depends", "T-0042"],
                     ["--owner", "senior-developer", "--verify", "bob"]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.run_cmd("new", "--title", "x", "--from", "system-architect", *args)

    def test_next_respects_dependencies_priority_and_reviews(self):
        self.new("Platform bus", "infra-architect")                                       # T-0001
        self.new("Ingest service", "senior-developer", "--depends", "T-0001",
                 "--verify", "senior-tester")                                             # T-0002
        self.new("Low prio cleanup", "senior-developer", "--priority", "P3")              # T-0003
        self.assertEqual(tasks.pick_next(self.root, "senior-developer")["id"], "T-0003")  # T-0002 blocked
        self.run_cmd("set", "T-0001", "--status", "done")
        self.assertEqual(tasks.pick_next(self.root, "senior-developer")["id"], "T-0002")  # P2 before P3
        self.run_cmd("set", "T-0002", "--status", "review")
        self.assertEqual(tasks.pick_next(self.root, "senior-tester")["id"], "T-0002")     # verify it
        self.run_cmd("set", "T-0003", "--status", "in-progress")
        self.assertEqual(tasks.pick_next(self.root, "senior-developer")["id"], "T-0003")
        self.assertIsNone(tasks.pick_next(self.root, "human"))

    def test_review_needs_a_verifier(self):
        self.new("No verifier")
        with self.assertRaises(SystemExit):
            self.run_cmd("set", "T-0001", "--status", "review")

    def test_set_keeps_body_and_list_filters(self):
        path = self.root / self.new("Keep my notes")
        path.write_text(path.read_text(encoding="utf-8").replace("<Constraints", "Use NATS. <Constraints"),
                        encoding="utf-8")
        self.run_cmd("set", "T-0001", "--status", "done")
        self.assertIn("Use NATS.", path.read_text(encoding="utf-8"))
        self.assertIn("No matching", self.run_cmd("list")[1])
        self.assertIn("T-0001", self.run_cmd("list", "--all")[1])
        self.new("Tester task", "senior-tester")
        out = self.run_cmd("list", "--owner", "senior-tester")[1]
        self.assertIn("T-0002", out)
        self.assertNotIn("T-0001", out)

    def test_check_finds_errors(self):
        self.new("Good")
        bad = self.root / "docs/tasks/T-0002-bad.md"
        bad.write_text("---\nid: T-0009\ntitle: \nowner: bob\nstatus: open\npriority: P1\n"
                       "from: human\ndepends: T-0099\n---\n", encoding="utf-8")
        errors = tasks.validate(self.root)
        joined = "\n".join(errors)
        for fragment in ("doesn't match", "empty title", "owner 'bob'", "unknown dependency T-0099"):
            self.assertIn(fragment, joined)
        self.assertEqual(self.run_cmd("check")[0], 1)

    def test_repository_board_is_valid(self):
        """The real docs/tasks/ must always pass validation."""
        self.assertEqual(tasks.validate(REPO), [])


if __name__ == "__main__":
    unittest.main()
