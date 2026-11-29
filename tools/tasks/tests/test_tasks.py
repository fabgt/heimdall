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

    def test_done_requires_review_when_verifier_set(self):
        self.new("Needs check", "senior-developer", "--verify", "senior-tester")
        with self.assertRaises(SystemExit):
            self.run_cmd("set", "T-0001", "--status", "done")
        self.run_cmd("set", "T-0001", "--status", "done", "--force")
        self.assertEqual(tasks.find(self.root, "T-0001")["status"], "done")
        self.new("Checked", "senior-developer", "--verify", "senior-tester")
        self.run_cmd("set", "T-0002", "--status", "review")
        self.assertIn("should verify T-0002", self.run_cmd("next", "senior-tester")[1])
        self.run_cmd("set", "T-0002", "--status", "done")
        self.assertEqual(tasks.find(self.root, "T-0002")["status"], "done")

    def test_cancelled_dependency_is_reported(self):
        self.new("Will be cancelled", "infra-architect")
        self.new("Depends on it", "senior-developer", "--depends", "T-0001")
        self.run_cmd("set", "T-0001", "--status", "cancelled")
        code, out = self.run_cmd("next", "senior-developer")
        self.assertIn("depends on cancelled T-0001", out)
        self.assertTrue(any("cancelled T-0001" in e for e in tasks.validate(self.root)))
        self.run_cmd("set", "T-0002", "--depends", "")
        self.assertIn("should work on T-0002", self.run_cmd("next", "senior-developer")[1])

    def test_set_validates_and_updates_fields(self):
        self.new("Edit me")
        for args in (["--owner", "bob"], ["--status", "bogus"], ["--priority", "P9"],
                     ["--depends", "T-0001"], ["--depends", "T-0042"], ["--verify", "bob"],
                     ["--milestone", "M3\nid: T-0009"]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.run_cmd("set", "T-0001", *args)
        with self.assertRaises(SystemExit):
            self.run_cmd("set", "T-0099", "--status", "done")
        with self.assertRaises(SystemExit):
            self.run_cmd("list", "--status", "bogus")
        self.run_cmd("set", "T-0001", "--priority", "P1", "--milestone", "M3", "--brief", "docs/x.md")
        t = tasks.find(self.root, "T-0001")
        self.assertEqual((t["priority"], t["milestone"], t["brief"]), ("P1", "M3", "docs/x.md"))
        self.assertIn("T-0001", self.run_cmd("list", "--status", "open")[1])

    def test_title_is_single_line_and_pipes_escaped(self):
        with self.assertRaises(SystemExit):
            self.new("x\nid: T-0001")
        self.new("a | b")
        self.assertIn("a \\| b", self.run_cmd("list")[1])

    def test_bom_and_crlf_files_are_read(self):
        path = self.root / self.new("Windows editor")
        text = path.read_text(encoding="utf-8").replace("\n", "\r\n")
        path.write_bytes("\ufeff".encode("utf-8") + text.encode("utf-8"))
        self.assertEqual(tasks.find(self.root, "T-0001")["title"], "Windows editor")

    def test_duplicate_ids_are_detected(self):
        self.new("One")
        dup = self.root / "docs/tasks/T-0001-other.md"
        dup.write_bytes((self.root / self.new("Two")).read_bytes().replace(b"id: T-0002", b"id: T-0001"))
        (self.root / "docs/tasks/T-0002-two.md").unlink()
        self.assertIn("duplicate id T-0001", tasks.validate(self.root))
        with self.assertRaises(SystemExit):
            tasks.find(self.root, "T-0001")
        self.assertEqual(self.new("Three"), "docs/tasks/T-0002-three.md")

    def test_self_dependency_is_an_error(self):
        path = self.root / self.new("Loop")
        path.write_text(path.read_text(encoding="utf-8").replace("depends: ", "depends: T-0001"),
                        encoding="utf-8")
        self.assertTrue(any("depends on itself" in e for e in tasks.validate(self.root)))

    def test_repository_board_is_valid(self):
        """The real docs/tasks/ must always pass validation."""
        self.assertEqual(tasks.validate(REPO), [])


if __name__ == "__main__":
    unittest.main()
