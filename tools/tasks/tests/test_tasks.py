"""Tests for tools/tasks/tasks.py (stdlib unittest).

Run: python -m unittest discover -s tools/tasks/tests -v
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from unittest import mock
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
        self.run_cmd("set", "T-0001", "--status", "review")
        self.run_cmd("set", "T-0001", "--status", "done", "--as", "code-reviewer")
        self.assertEqual(tasks.pick_next(self.root, "senior-developer")["id"], "T-0002")  # P2 before P3
        self.run_cmd("set", "T-0002", "--status", "review")
        self.assertEqual(tasks.pick_next(self.root, "senior-tester")["id"], "T-0002")     # verify it
        self.run_cmd("set", "T-0003", "--status", "in-progress")
        self.assertEqual(tasks.pick_next(self.root, "senior-developer")["id"], "T-0003")
        self.assertIsNone(tasks.pick_next(self.root, "human"))

    def test_every_task_gets_a_verifier_that_is_not_its_owner(self):
        for owner, expected in tasks.DEFAULT_VERIFIER.items():
            with self.subTest(owner=owner):
                path = self.new(f"Task for {owner}", owner)
                self.assertEqual(tasks.parse(self.root / path)["verify"], expected)
        with self.assertRaises(SystemExit):  # an owner never verifies its own work
            self.new("Self check", "senior-tester", "--verify", "senior-tester")
        with self.assertRaises(SystemExit):  # reassigning the owner to the verifier is refused too
            self.run_cmd("set", "T-0001", "--owner", "senior-tester")

    def test_set_keeps_body_and_list_filters(self):
        path = self.root / self.new("Keep my notes")
        path.write_text(path.read_text(encoding="utf-8").replace("<Constraints", "Use NATS. <Constraints"),
                        encoding="utf-8")
        self.run_cmd("set", "T-0001", "--status", "review")
        self.run_cmd("set", "T-0001", "--status", "done", "--as", "senior-tester")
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

    def test_only_the_verifier_or_a_human_closes_and_only_from_review(self):
        self.new("Needs check", "senior-developer")  # verified by senior-tester
        for args in ([], ["--as", "senior-tester"], ["--as", "senior-tester", "--force"],
                     ["--as", "human"]):  # not in review yet
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.run_cmd("set", "T-0001", "--status", "done", *args)
        self.run_cmd("set", "T-0001", "--status", "done", "--as", "human", "--force")  # human override
        self.assertEqual(tasks.find(self.root, "T-0001")["status"], "done")
        self.new("Checked", "senior-developer")
        self.run_cmd("set", "T-0002", "--status", "review")
        self.assertIn("should verify T-0002", self.run_cmd("next", "senior-tester")[1])
        for who in ("code-reviewer", None):  # the wrong verifier, or nobody
            with self.subTest(who=who), self.assertRaises(SystemExit):
                self.run_cmd("set", "T-0002", "--status", "done", *(["--as", who] if who else []))
        self.run_cmd("set", "T-0002", "--status", "done", "--as", "senior-tester")
        self.assertEqual(tasks.find(self.root, "T-0002")["status"], "done")

    def test_only_the_verifier_or_a_human_sends_a_review_back(self):
        self.new("Built", "senior-developer")  # verified by senior-tester
        self.run_cmd("set", "T-0001", "--status", "review")
        for args in ([], ["--as", "code-reviewer"]):  # e.g. the team-leader, or the wrong verifier
            for status in ("open", "in-progress", "cancelled"):
                with self.subTest(args=args, status=status), self.assertRaises(SystemExit):
                    self.run_cmd("set", "T-0001", "--status", status, *args)
        with self.assertRaises(SystemExit):  # swapping the verifier in the same call doesn't help
            self.run_cmd("set", "T-0001", "--verify", "code-reviewer", "--force", "--status", "open",
                         "--as", "code-reviewer")
        with self.assertRaises(SystemExit):
            self.run_cmd("set", "T-0001", "--verify", "code-reviewer", "--force", "--status", "done",
                         "--as", "code-reviewer")
        t = tasks.find(self.root, "T-0001")
        self.assertEqual((t["status"], t["verify"]), ("review", "senior-tester"))
        self.run_cmd("set", "T-0001", "--priority", "P1")  # other fields stay editable
        self.run_cmd("set", "T-0001", "--status", "open", "--as", "senior-tester")
        self.assertEqual(tasks.find(self.root, "T-0001")["status"], "open")

    def test_escalated_review_task_only_returns_to_review(self):
        self.new("Escalated", "senior-developer")  # verified by senior-tester
        self.run_cmd("set", "T-0001", "--status", "review")
        self.run_cmd("set", "T-0001", "--status", "blocked")          # anyone may escalate
        self.assertEqual(tasks.find(self.root, "T-0001")["escalated"], "review")
        for status in ("open", "in-progress", "cancelled"):            # the two-step send-back is refused
            with self.subTest(status=status), self.assertRaises(SystemExit):
                self.run_cmd("set", "T-0001", "--status", status)
        with self.assertRaises(SystemExit):                            # so is a verifier swap by an agent
            self.run_cmd("set", "T-0001", "--verify", "code-reviewer", "--force")
        self.run_cmd("set", "T-0001", "--status", "needs-human")       # escalating further is fine
        self.run_cmd("set", "T-0001", "--status", "review")            # and so is returning to review
        t = tasks.find(self.root, "T-0001")
        self.assertEqual((t["status"], t["escalated"]), ("review", ""))
        self.assertNotIn("escalated:", t.path.read_text(encoding="utf-8"))
        self.run_cmd("set", "T-0001", "--status", "blocked")
        self.run_cmd("set", "T-0001", "--status", "open", "--as", "senior-tester")  # the verifier decides
        self.assertEqual(tasks.find(self.root, "T-0001")["status"], "open")

    def test_only_a_human_changes_the_verifier_of_a_task_in_review(self):
        self.new("Reviewed", "senior-developer")
        self.run_cmd("set", "T-0001", "--status", "review")
        for args in (["--force"], ["--force", "--as", "senior-tester"]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.run_cmd("set", "T-0001", "--verify", "code-reviewer", *args)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.run_cmd("set", "T-0001", "--verify", "code-reviewer", "--force", "--as", "human")
        self.assertEqual(tasks.find(self.root, "T-0001")["verify"], "code-reviewer")
        self.assertNotIn("--as only matters", err.getvalue())  # --as was needed here: no misleading warning
        self.new("Not in review", "senior-developer")                   # outside review --force is enough
        self.run_cmd("set", "T-0002", "--verify", "code-reviewer", "--force")
        self.assertEqual(tasks.find(self.root, "T-0002")["verify"], "code-reviewer")

    def test_check_validates_the_escalated_field(self):
        path = self.root / self.new("Hand edited")
        text = path.read_text(encoding="utf-8")
        for header, fragment in (("escalated: review\n", "escalated from review but status is 'open'"),
                                 ("escalated: yes\n", "escalated 'yes' must be 'review'")):
            with self.subTest(header=header):
                path.write_text(text.replace("depends: \n", "depends: \n" + header), encoding="utf-8")
                self.assertTrue(any(fragment in e for e in tasks.validate(self.root)), tasks.validate(self.root))
        self.run_cmd("set", "T-0001", "--status", "review")  # a real escalation validates cleanly
        path.write_text(path.read_text(encoding="utf-8").replace("escalated: yes\n", ""), encoding="utf-8")
        self.run_cmd("set", "T-0001", "--status", "blocked")
        self.assertEqual(tasks.validate(self.root), [])

    def test_anyone_can_escalate_a_task_in_review(self):
        self.new("Waiting on a decision", "senior-developer")
        for status in ("needs-human", "blocked"):  # e.g. the team-leader, without --as
            self.run_cmd("set", "T-0001", "--status", "review")
            self.run_cmd("set", "T-0001", "--status", status)
            self.assertEqual(tasks.find(self.root, "T-0001")["status"], status)

    def test_review_outcome_closes_or_sends_back_code_reviewer_tasks(self):
        self.new("Infra change", "infra-architect")   # verified by code-reviewer
        self.new("Dev change", "senior-developer")    # verified by senior-tester
        self.new("Infra again", "infra-architect")
        for i in ("T-0001", "T-0002", "T-0003"):
            self.run_cmd("set", i, "--status", "review")
        self.assertEqual(tasks.review_outcome(self.root, "T-0001", True, "code-reviewer (r.html): ok"),
                         "T-0001 -> done")
        self.assertIsNone(tasks.review_outcome(self.root, "T-0002", True, "x"))  # tester's task: untouched
        self.assertEqual(tasks.review_outcome(self.root, "T-0003", False, "code-reviewer: 1 major"),
                         "T-0003 -> open")
        self.assertIsNone(tasks.review_outcome(self.root, "T-0003", True, "x"))  # no longer in review
        body = tasks.find(self.root, "T-0001").body
        self.assertIn("closed by code-reviewer (r.html): ok", body)
        self.assertIn("sent back by code-reviewer: 1 major", tasks.find(self.root, "T-0003").body)
        self.assertEqual(tasks.validate(self.root), [])

    def test_cancelled_dependency_is_reported(self):
        self.new("Will be cancelled", "infra-architect")
        self.new("Depends on it", "senior-developer", "--depends", "T-0001")
        self.run_cmd("set", "T-0001", "--status", "cancelled")
        code, out = self.run_cmd("next", "senior-developer")
        self.assertIn("depends on cancelled T-0001", out)
        self.assertEqual(tasks.validate(self.root), [])  # a warning, not an error
        self.assertTrue(any("cancelled T-0001" in w for w in tasks.stalled(self.root)))
        code, out = self.run_cmd("check")
        self.assertEqual(code, 0)
        self.assertIn("warning:", out)
        self.assertNotIn("cancelled", self.run_cmd("next", "senior-tester")[1])  # only the asker's tasks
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

    def test_dependency_cycles_are_refused_and_detected(self):
        self.new("A")
        self.new("B", "senior-developer", "--depends", "T-0001")
        self.new("C", "senior-developer", "--depends", "T-0002")
        with self.assertRaises(SystemExit):
            self.run_cmd("set", "T-0001", "--depends", "T-0003")  # A -> C -> B -> A
        self.assertEqual(tasks.find(self.root, "T-0001")["depends"], "")
        path = tasks.find(self.root, "T-0001").path  # a hand edit can still create one
        path.write_text(path.read_text(encoding="utf-8").replace("depends: ", "depends: T-0003"),
                        encoding="utf-8")
        cycle = [e for e in tasks.validate(self.root) if "dependency cycle" in e]
        self.assertEqual(len(cycle), 3, cycle)

    def test_unicode_line_breaks_are_rejected(self):
        for title in ("x\u2028id: T-0009", "x\x85id: T-0009", "x\u2029y"):
            with self.subTest(title=repr(title)), self.assertRaises(SystemExit):
                self.new(title)

    def test_as_warns_when_it_has_no_effect(self):
        self.new("Warn me")
        for args, warns in ((["--status", "review", "--as", "senior-tester"], True),
                            (["--status", "done", "--as", "senior-tester"], False),
                            (["--status", "done", "--as", "senior-tester"], True)):  # already done
            err = io.StringIO()
            with self.subTest(args=args), contextlib.redirect_stderr(err):
                self.run_cmd("set", "T-0001", *args)
            self.assertEqual("--as only matters" in err.getvalue(), warns, args)

    def test_badly_encoded_file_is_reported_but_does_not_break_the_board(self):
        self.new("Fine")
        (self.root / "docs/tasks/T-0002-bad.md").write_bytes(
            b"---\nid: T-0002\ntitle: caf\xe9\nowner: human\nstatus: open\npriority: P2\nfrom: human\n"
            b"verify: human\n---\n")
        self.assertEqual(tasks.find(self.root, "T-0001")["title"], "Fine")
        self.assertTrue(any("not valid UTF-8" in e for e in tasks.validate(self.root)))
        bad = self.root / "docs/tasks/T-0002-bad.md"
        before = bad.read_bytes()
        with self.assertRaises(SystemExit):  # writing it back would replace the original bytes
            self.run_cmd("set", "T-0002", "--priority", "P1")
        self.assertEqual(bad.read_bytes(), before)

    def test_agents_cannot_close_tasks_as_human(self):
        """The `--as human` deny rules in .claude/settings.json match the ways an agent writes the command.

        Approximates Claude Code's matching: `*` matches anything, everything else is literal.
        """
        deny = json.loads((REPO / ".claude/settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]

        def denied(tool: str, command: str) -> bool:
            for rule in deny:
                m = re.fullmatch(rf"{tool}\((.*)\)", rule)
                if m and re.fullmatch(".*".join(map(re.escape, m.group(1).split("*"))), command, re.S):
                    return True
            return False

        blocked = [
            "python tools/tasks/tasks.py set T-0001 --status done --as human --force",
            "python ./tools/tasks/tasks.py set T-0001 --status done --as human",
            "python3 C:/gitclone/heimdall/tools/tasks/tasks.py set T-0001 --as=human --status done",
            "py -3 tools/tasks/tasks.py set T-0001 --status done --as 'human' --force",
            "cd tools/tasks && python tasks.py set T-0001 --status done --as human",
            "python tools\\tasks\\tasks.py set T-0001 --status done --as human",
            "& python tools/tasks/tasks.py set T-0001 --status done --as \"human\"",
            "python tools/tasks/tasks.py set T-0001 --status done \"--as\" human",
            "python tools/tasks/tasks.py set T-0001 --status done '--as' 'human'",
        ]
        # Known side effect of the broad pattern (a guard against mistakes, not a security boundary): a command
        # that sets --as and mentions "human" later is denied too. Rare, since --as only matters for done.
        also_denied = [
            "python tools/tasks/tasks.py set T-0001 --as senior-tester --status done --owner human",
            'git commit -m "tasks.py: deny --as human to agents"',  # rephrase, or use git commit -F <file>
        ]
        allowed = [
            "python tools/tasks/tasks.py set T-0001 --status done --as senior-tester",
            "python tools/tasks/tasks.py list",
            "python tools/tasks/tasks.py new --owner human --from system-architect --title x",
            "python tools/tasks/tasks.py list --owner human",
        ]
        for tool in ("Bash", "PowerShell"):
            for command in blocked + also_denied:
                with self.subTest(tool=tool, command=command):
                    self.assertTrue(denied(tool, command))
            for command in allowed:
                with self.subTest(tool=tool, command=command):
                    self.assertFalse(denied(tool, command))

    def test_agents_cannot_edit_task_files_directly(self):
        deny = json.loads((REPO / ".claude/settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
        self.assertIn("Edit(/docs/tasks/T-*.md)", deny)  # anchored at the project root; covers Write too

    def test_new_fills_the_body(self):
        path = self.root / self.new("Bus", "infra-architect", "--context", "See brief 0001.",
                                    "--criteria", "Retains 24 h of events (TWN-RT-09)",
                                    "--criteria", "Survives one node loss", "--notes", "Use NATS.")
        body = tasks.parse(path).body
        self.assertIn("## Context\n\nSee brief 0001.\n\n## Acceptance criteria", body)
        self.assertIn("- [ ] Retains 24 h of events (TWN-RT-09)\n- [ ] Survives one node loss\n", body)
        self.assertIn("Use NATS.", body)
        self.assertNotIn("<Why this task exists", body)
        self.assertNotIn("<Observable", body)
        self.assertIn("<Filled in by the owner", body)  # untouched sections keep their placeholder

    def test_note_replaces_the_placeholder_then_appends(self):
        path = self.root / self.new("Ingest")
        self.run_cmd("note", "T-0001", "--section", "result", "--text", "Added endpoint; tests pass.")
        self.run_cmd("note", "T-0001", "--section", "result", "--text", "Commit abc123.")
        self.run_cmd("note", "T-0001", "--section", "criteria", "--text", "p95 <= 500 ms\n- [ ] no data loss")
        body = tasks.parse(path).body
        self.assertTrue(body.endswith("## Result\n\nAdded endpoint; tests pass.\nCommit abc123.\n"), body)
        self.assertIn("- [ ] p95 <= 500 ms\n- [ ] no data loss\n\n## Notes", body)
        for text in ("## Fake section", "x\n---\nstatus: done", "   "):
            with self.subTest(text=text), self.assertRaises(SystemExit):
                self.run_cmd("note", "T-0001", "--section", "notes", "--text", text)
        self.assertEqual(tasks.find(self.root, "T-0001")["status"], "open")
        self.assertEqual(tasks.validate(self.root), [])

    def test_angle_bracket_content_is_not_mistaken_for_the_placeholder(self):
        path = self.root / self.new("Linked", "senior-developer", "--context", "<docs/design/briefs/0001.md>")
        self.run_cmd("note", "T-0001", "--section", "context", "--text", "Also see ADR 0002.")
        body = tasks.parse(path).body
        self.assertIn("<docs/design/briefs/0001.md>\nAlso see ADR 0002.", body)

    def test_criteria_lines_skip_blanks_and_keep_sub_lines(self):
        path = self.root / self.new("Crit", "senior-developer", "--criteria", "first\n\n  - detail of first")
        self.run_cmd("note", "T-0001", "--section", "criteria", "--text", "second\n\n  - detail\n- [x] third")
        body = tasks.parse(path).body
        self.assertIn("- [ ] first\n  - detail of first\n- [ ] second\n  - detail\n- [x] third\n", body)
        self.assertNotIn("- [ ] \n", body)

    def test_abbreviated_options_are_rejected(self):
        """`--a human` must not expand to `--as human` and slip past the deny rule."""
        self.new("In review")
        self.run_cmd("set", "T-0001", "--status", "review")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            self.run_cmd("set", "T-0001", "--status", "done", "--a", "human", "--force")
        self.assertEqual(cm.exception.code, 2)  # argparse usage error, not a task-board error
        self.assertIn("unrecognized arguments", err.getvalue())
        self.assertEqual(tasks.find(self.root, "T-0001")["status"], "review")

    def test_changing_the_verifier(self):
        self.new("Ship it")  # verified by senior-tester
        for args in (["--verify", ""], ["--verify", "code-reviewer"]):  # empty isn't a verifier; swap needs --force
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.run_cmd("set", "T-0001", *args)
        self.run_cmd("set", "T-0001", "--verify", "code-reviewer", "--force", "--status", "review")
        t = tasks.find(self.root, "T-0001")
        self.assertEqual((t["verify"], t["status"]), ("code-reviewer", "review"))
        with self.assertRaises(SystemExit):  # the old verifier can't close it any more
            self.run_cmd("set", "T-0001", "--status", "done", "--as", "senior-tester")

    def test_unknown_header_keys_are_kept(self):
        path = self.root / self.new("Custom header")
        path.write_text(path.read_text(encoding="utf-8").replace("depends: \n", "depends: \nestimate: 2d\n"),
                        encoding="utf-8")
        self.run_cmd("set", "T-0001", "--priority", "P1")
        self.assertIn("estimate: 2d", path.read_text(encoding="utf-8"))
        self.assertEqual(list(path.parent.glob(".*.tmp")), [])

    def test_locked_file_is_retried_then_reported(self):
        path = self.root / self.new("Locked")
        real_replace = tasks.os.replace
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise PermissionError("in use")
            real_replace(src, dst)

        with mock.patch.object(tasks, "WINDOWS", True), mock.patch.object(tasks.os, "replace", flaky), \
                mock.patch.object(tasks.time, "sleep"):
            self.run_cmd("set", "T-0001", "--priority", "P1")
        self.assertEqual(tasks.find(self.root, "T-0001")["priority"], "P1")
        before = path.read_bytes()
        with mock.patch.object(tasks, "WINDOWS", True), \
                mock.patch.object(tasks.os, "replace", side_effect=PermissionError("in use")), \
                mock.patch.object(tasks.time, "sleep"), self.assertRaises(SystemExit) as cm:
            self.run_cmd("set", "T-0001", "--priority", "P3")
        self.assertIn("in use", str(cm.exception))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(path.parent.glob(".*.tmp")), [])
        with mock.patch.object(tasks, "WINDOWS", False), \
                mock.patch.object(tasks.os, "replace", side_effect=PermissionError("denied")) as rep, \
                mock.patch.object(tasks.time, "sleep") as sleep, self.assertRaises(SystemExit) as cm:
            self.run_cmd("set", "T-0001", "--priority", "P3")
        self.assertEqual((rep.call_count, sleep.call_count), (1, 0))  # POSIX: no retry
        self.assertNotIn("another process", str(cm.exception))
        self.assertEqual(list(path.parent.glob(".*.tmp")), [])

    def test_new_retries_on_an_id_clash(self):
        self.new("First")
        real_open = open
        state = {"raised": False}

        def racing_open(file, mode="r", *args, **kwargs):
            if mode == "xb" and not state["raised"]:  # another session claims T-0002 first
                state["raised"] = True
                (self.root / "docs/tasks/T-0002-someone-else.md").write_bytes(
                    tasks.render(tasks.Task(Path(file), {"id": "T-0002", "title": "x", "owner": "human",
                                                          "status": "open", "priority": "P2", "from": "human",
                                                          "verify": "human"})))
                raise FileExistsError(file)
            return real_open(file, mode, *args, **kwargs)

        with mock.patch("builtins.open", racing_open):
            path = self.new("Second")
        self.assertEqual(path, "docs/tasks/T-0003-second.md")
        self.assertEqual(tasks.validate(self.root), [])

    def test_new_drops_its_file_when_a_same_number_file_appears(self):
        self.new("First")
        raced = {"n": 0}
        real_open = open

        def open_then_race(file, mode="r", *args, **kwargs):
            fh = real_open(file, mode, *args, **kwargs)
            if mode == "xb" and raced["n"] == 0:
                raced["n"] += 1
                (self.root / "docs/tasks/T-0002-other-title.md").write_bytes(b"---\nid: T-0002\n---\n")
            return fh

        with mock.patch("builtins.open", open_then_race):
            path = self.new("Second")
        self.assertEqual(path, "docs/tasks/T-0003-second.md")
        self.assertFalse((self.root / "docs/tasks/T-0002-second.md").exists())

    def test_repository_board_is_valid(self):
        """The real docs/tasks/ must always pass validation."""
        self.assertEqual(tasks.validate(REPO), [])


if __name__ == "__main__":
    unittest.main()
