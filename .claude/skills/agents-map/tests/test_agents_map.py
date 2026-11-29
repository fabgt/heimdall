"""Tests for the agents-map skill script (stdlib unittest).

Run: python -m unittest discover -s .claude/skills/agents-map/tests -v
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import agents_map  # noqa: E402

REPO = Path(__file__).resolve().parents[4]

AGENT = """---
name: {name}
description: >-
  The {name} agent. Does {name} things.
model: {model}
tools: Read
---

Body.
"""


class AgentsMapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name, model in (("alpha", "opus"), ("beta", "sonnet")):
            p = self.root / ".claude/agents" / f"{name}.md"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(AGENT.format(name=name, model=model), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = agents_map.main(["--root", str(self.root), *args])
        return code, out.getvalue()

    def write_map(self, data: dict) -> None:
        p = self.root / agents_map.MAP_JSON
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")

    def good_map(self) -> dict:
        return {"nodes": {"human": {"group": "people", "role": "Decides.", "takes": ["decisions"]},
                          "alpha": {"group": "design", "role": "Designs <things> & more.", "takes": ["designs"]},
                          "beta": {"group": "build", "role": "Builds.", "takes": ["a", "b", "c", "d", "e"]}},
                "edges": [{"from": "alpha", "to": "beta", "label": "tasks"},
                          {"from": "beta", "to": "alpha", "label": "design gaps"},
                          {"from": "alpha", "to": "human", "label": "decisions"}]}

    def test_reads_agent_frontmatter(self):
        found = agents_map.agents(self.root)
        self.assertEqual(found["alpha"], {"model": "opus", "description": "The alpha agent. Does alpha things."})

    def test_init_creates_a_skeleton_once(self):
        self.assertEqual(self.run_main("init")[0], 0)
        data = json.loads((self.root / agents_map.MAP_JSON).read_text(encoding="utf-8"))
        self.assertEqual(set(data["nodes"]), {"human", "alpha", "beta"})
        self.assertEqual(data["nodes"]["alpha"]["role"], "The alpha agent.")
        self.assertEqual(data["nodes"]["alpha"]["group"], "design")  # guessed from the name
        self.assertEqual(self.run_main("init")[0], 1)  # never overwrites

    def test_renders_valid_svg_with_every_node_and_label(self):
        self.write_map(self.good_map())
        self.assertEqual(self.run_main()[0], 0)
        svg = (self.root / agents_map.MAP_SVG).read_text(encoding="utf-8")
        ET.fromstring(svg)  # well-formed XML, so escaping works
        for text in ("alpha", "beta", "human", "opus", "sonnet", "design gaps", "Designs &lt;things&gt; &amp; more.",
                     "+1 more"):
            self.assertIn(text, svg)
        edges = [line for line in svg.splitlines() if line.startswith("<path") and "url(#arrow-task)" in line]
        self.assertEqual(len(edges), 3)  # kind defaults to task (the legend's sample arrow is a <line>)

    def test_validation_errors(self):
        data = self.good_map()
        del data["nodes"]["beta"]
        data["nodes"]["ghost"] = {"group": "nowhere", "role": "", "takes": "x"}
        data["edges"] += [{"from": "alpha", "to": "alpha", "label": "self"},
                          {"from": "alpha", "to": "beta", "label": "dup"},
                          {"from": "alpha", "to": "nobody", "label": ""},
                          {"from": "beta", "to": "human", "label": "x", "kind": "gossip"}]
        errors = "\n".join(agents_map.validate(self.root, data))
        for fragment in ("agent beta has no node", "node ghost has no agent file", "group 'nowhere'",
                         "node ghost: role is empty", "takes must be a list", "from and to are the same",
                         "to 'nobody' is not a node", "label is empty", "kind 'gossip'"):
            self.assertIn(fragment, errors)
        self.write_map(data)
        self.assertEqual(self.run_main()[0], 1)

    def test_group_targets(self):
        data = self.good_map()
        data["edges"].append({"from": "human", "to": "group:build", "label": "goals", "kind": "coordination"})
        self.assertEqual(agents_map.validate(self.root, data), [])
        self.write_map(data)
        self.assertEqual(self.run_main()[0], 0)
        svg = (self.root / agents_map.MAP_SVG).read_text(encoding="utf-8")
        ET.fromstring(svg)
        self.assertIn("url(#arrow-coordination)", svg)
        for target, fragment in (("group:nowhere", "no band 'nowhere'"), ("group:coordination", "no band"),
                                 ("group:design", "points at its own band")):
            bad = self.good_map()
            bad["edges"].append({"from": "alpha", "to": target, "label": "x"})
            with self.subTest(target=target):
                self.assertTrue(any(fragment in e for e in agents_map.validate(self.root, bad)),
                                agents_map.validate(self.root, bad))

    def test_coordination_is_a_side_column(self):
        data = self.good_map()
        data["nodes"]["beta"]["group"] = "coordination"
        lay = agents_map.Layout(data)
        self.assertLess(lay.boxes["beta"][0] + agents_map.BOX_W, lay.main_x)  # left of the bands
        self.assertEqual(lay.boxes["beta"][1], lay.boxes["alpha"][1])          # beside the design row

    def test_routes_avoid_boxes(self):
        """An arrow between the top and bottom rows goes around the box in the middle row."""
        data = {"nodes": {"human": {"group": "people", "role": "r", "takes": []},
                          "alpha": {"group": "build", "role": "r", "takes": []},
                          "beta": {"group": "review", "role": "r", "takes": []}},
                "edges": [{"from": "beta", "to": "human", "label": "around"}]}
        report = agents_map.layout_report(self.root, data)
        self.assertEqual(report["arrow_through_box"], 0, report)

    def test_sync_adds_new_agents_and_drops_removed_ones(self):
        data = self.good_map()
        data["nodes"]["ghost"] = {"group": "build", "role": "Gone.", "takes": []}
        data["edges"].append({"from": "ghost", "to": "alpha", "label": "old"})
        self.write_map(data)
        p = self.root / ".claude/agents/code-reviewer.md"
        p.write_text(AGENT.format(name="code-reviewer", model="opus"), encoding="utf-8")
        code, out = self.run_main("sync")
        self.assertEqual(code, 0)
        synced = json.loads((self.root / agents_map.MAP_JSON).read_text(encoding="utf-8"))
        self.assertEqual(synced["nodes"]["code-reviewer"]["group"], "review")
        self.assertNotIn("ghost", synced["nodes"])
        self.assertFalse(any("ghost" in (e["from"], e["to"]) for e in synced["edges"]))
        self.assertIn("added code-reviewer", out)
        self.assertIn("removed ghost and its 1 edge(s)", out)

    def test_node_and_edge_commands_edit_safely(self):
        self.write_map(self.good_map())
        self.assertEqual(self.run_main("node", "beta", "--role", "Builds  things.", "--takes", "x", "y")[0], 0)
        self.assertEqual(self.run_main("edge", "beta", "group:design", "--label", "questions",
                                       "--kind", "coordination")[0], 0)
        self.assertEqual(self.run_main("edge", "alpha", "beta", "--label", "work")[0], 0)  # update
        self.assertEqual(self.run_main("edge", "alpha", "human", "--remove")[0], 0)
        data = json.loads((self.root / agents_map.MAP_JSON).read_text(encoding="utf-8"))
        self.assertEqual(data["nodes"]["beta"], {"group": "build", "role": "Builds things.", "takes": ["x", "y"]})
        self.assertIn({"from": "beta", "to": "group:design", "label": "questions", "kind": "coordination"},
                      data["edges"])
        self.assertEqual([e["label"] for e in data["edges"] if (e["from"], e["to"]) == ("alpha", "beta")], ["work"])
        self.assertFalse(any((e["from"], e["to"]) == ("alpha", "human") for e in data["edges"]))
        before = (self.root / agents_map.MAP_JSON).read_bytes()
        for args in (("node", "nobody", "--role", "x"), ("node", "beta", "--role", " "),
                     ("edge", "alpha", "nobody", "--label", "x"), ("edge", "alpha", "group:design", "--label", "x"),
                     ("edge", "human", "beta", "--remove"), ("edge", "alpha", "beta")):
            with self.subTest(args=args):  # unknown node, empty role, bad target, own band, no such edge, no label
                self.assertEqual(self.run_main(*args)[0], 1)
                self.assertEqual((self.root / agents_map.MAP_JSON).read_bytes(), before)  # nothing written

    def test_lint_finds_and_fixes_fan_outs(self):
        data = self.good_map()
        data["nodes"]["gamma"] = {"group": "build", "role": "x " * 80, "takes": []}
        (self.root / ".claude/agents/gamma.md").write_text(AGENT.format(name="gamma", model="haiku"), encoding="utf-8")
        data["edges"] = [{"from": "alpha", "to": "beta", "label": "priorities", "kind": "coordination"},
                         {"from": "alpha", "to": "gamma", "label": "priorities", "kind": "coordination"},
                         {"from": "human", "to": "alpha", "label": "a label that is far too long to read", "kind": "task"}]
        self.write_map(data)
        codes = {code for code, _ in agents_map.lint(data)}
        self.assertTrue({"fan-out", "role", "content", "label", "takes"} <= codes, codes)
        code, out = self.run_main("lint", "--fix")
        self.assertEqual(code, 0)
        self.assertIn("alpha -> group:build ('priorities') replaces 2 edges", out)
        fixed = json.loads((self.root / agents_map.MAP_JSON).read_text(encoding="utf-8"))
        self.assertIn({"from": "alpha", "to": "group:build", "label": "priorities", "kind": "coordination"},
                      fixed["edges"])
        self.assertFalse(any(e["to"] in ("beta", "gamma") for e in fixed["edges"]))

    def test_order_finds_fewer_crossings(self):
        """Two crossing hand-offs get uncrossed by swapping one row."""
        for name in ("gamma", "delta"):
            (self.root / f".claude/agents/{name}.md").write_text(AGENT.format(name=name, model="sonnet"),
                                                                 encoding="utf-8")
        role = {"role": "r", "takes": ["t"]}
        data = {"nodes": {"human": {"group": "people", **role},
                          "alpha": {"group": "design", **role}, "beta": {"group": "design", **role},
                          "gamma": {"group": "build", **role}, "delta": {"group": "build", **role}},
                "edges": [{"from": "alpha", "to": "delta", "label": "a"},
                          {"from": "beta", "to": "gamma", "label": "b"}]}
        self.write_map(data)
        best, current, cheapest = agents_map.best_order(self.root, data)
        self.assertLess(cheapest, current)
        self.assertEqual(self.run_main("order", "--apply")[0], 0)
        applied = json.loads((self.root / agents_map.MAP_JSON).read_text(encoding="utf-8"))
        self.assertEqual(agents_map.cost(self.root, applied)[0], cheapest)

    def test_status_reports_problems(self):
        self.write_map(self.good_map())
        code, out = self.run_main("status")
        self.assertEqual(code, 1)
        self.assertIn("stale:", out)  # no SVG yet
        self.run_main("render")
        code, out = self.run_main("status")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.strip().endswith("ok"))

    def test_preview_uses_a_headless_browser(self):
        self.write_map(self.good_map())

        def fake_run(cmd, **kwargs):
            shot = next(c for c in cmd if c.startswith("--screenshot="))[len("--screenshot="):]
            Path(shot).write_bytes(b"png")
            return mock.Mock(returncode=0)
        with mock.patch.object(agents_map, "find_browser", return_value="edge"), \
                mock.patch.object(agents_map.subprocess, "run", side_effect=fake_run) as run:
            code, out = self.run_main("preview")
        self.assertEqual(code, 0, out)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[0], "edge")
        self.assertIn("--headless=new", cmd)
        self.assertTrue(cmd[-1].startswith("file:"))
        self.assertTrue((self.root / agents_map.PREVIEW_PNG).is_file())
        with mock.patch.object(agents_map, "find_browser", return_value=None):
            self.assertEqual(self.run_main("preview")[0], 1)

    def test_written_json_is_one_line_per_node_and_edge(self):
        self.write_map(self.good_map())
        self.run_main("node", "alpha", "--role", "Designs.")
        text = (self.root / agents_map.MAP_JSON).read_text(encoding="utf-8")
        self.assertEqual(json.loads(text)["nodes"]["alpha"]["role"], "Designs.")
        # "{", "nodes": {, 3 nodes, }, "edges": [, 3 edges, ], "}"
        self.assertEqual(len(text.splitlines()), 1 + 1 + 3 + 1 + 1 + 3 + 1 + 1)

    def test_duplicate_edges_are_rejected(self):
        data = self.good_map()
        data["edges"].append({"from": "alpha", "to": "beta", "label": "more tasks"})
        self.assertTrue(any("duplicate edge" in e for e in agents_map.validate(self.root, data)))

    def test_check_detects_a_stale_svg(self):
        self.write_map(self.good_map())
        self.assertEqual(self.run_main("render", "--check")[0], 1)  # no SVG yet
        self.run_main()
        self.assertEqual(self.run_main("render", "--check")[0], 0)
        data = self.good_map()
        data["nodes"]["beta"]["role"] = "Builds and tests."
        self.write_map(data)
        self.assertEqual(self.run_main("render", "--check")[0], 1)

    def test_repository_map_is_complete_and_current(self):
        """Once the map exists, every agent must be on it and the SVG must match the JSON."""
        if not (REPO / agents_map.MAP_JSON).exists():
            self.skipTest("agents map not created yet")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = agents_map.main(["--root", str(REPO), "render", "--check"])
        self.assertEqual(code, 0, out.getvalue())

    def test_repository_map_has_no_overlaps(self):
        """Labels never cover boxes or each other, and no arrow runs through a box."""
        if not (REPO / agents_map.MAP_JSON).exists():
            self.skipTest("agents map not created yet")
        data = json.loads((REPO / agents_map.MAP_JSON).read_text(encoding="utf-8"))
        report = agents_map.layout_report(REPO, data)
        self.assertEqual({k: report[k] for k in ("label_on_box", "label_on_label", "arrow_through_box")},
                         {"label_on_box": 0, "label_on_label": 0, "arrow_through_box": 0}, report)


if __name__ == "__main__":
    unittest.main()
