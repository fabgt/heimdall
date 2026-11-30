#!/usr/bin/env python3
"""Offline checks for Heimdall's CI pipelines and test gates. No CI server, no network.

Checks:
  * pipeline hygiene, GitHub Actions (.github/workflows/*.yml|yaml):
      - top-level `permissions:` (least privilege; no implicit write-all token);
      - every job has `timeout-minutes:`;
      - every `uses:` action is pinned to a full 40-character commit SHA (supply chain);
      - no `pull_request_target` unless the file says why: `# ci-check: allow pull_request_target <reason>`;
      - no secret-looking literals (private keys, AWS access keys, GitHub tokens);
      - actionlint, when installed.
  * pipeline hygiene, Jenkins (Jenkinsfile, *.Jenkinsfile, jenkins/**/*.groovy):
      - declarative `pipeline { ... }`;
      - a `timeout(` in options;
      - no secret-looking literals.
  * gates (docs/testing/gates.json, owned by test-architect): each gate is valid, and every required
    gate is wired into a pipeline of its stage: a step or stage named `gate:<id>`.
      GitHub Actions stage of a workflow, from its triggers: pull_request -> pre-merge, push -> post-merge,
      schedule -> nightly, release / tags -> release. Jenkins: `changeRequest()` -> pre-merge,
      `branch 'main'` -> post-merge, `cron(` -> nightly, `tag` -> release; no condition -> every stage.

Usage:
  python tools/ci/ci_check.py [--root DIR] [--strict]      # exit 1 on errors (and warnings with --strict)
  python tools/ci/ci_check.py gates                         # list gates and where each one is wired

Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATES = Path("docs/testing/gates.json")
STAGES = ("pre-merge", "post-merge", "nightly", "release")
SECRET_PATTERNS = [
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "private key"),
    (r"\bAKIA[0-9A-Z]{16}\b", "AWS access key id"),
    (r"\bgh[pousr]_[A-Za-z0-9]{36,}\b", "GitHub token"),
]
SHA = re.compile(r"^[0-9a-f]{40}$")


@dataclass
class Pipeline:
    path: Path
    kind: str                     # "github" | "jenkins"
    text: str
    stages: set[str] = field(default_factory=set)
    gates: set[str] = field(default_factory=set)


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# ----------------------------------------------------------------------------- discovery

def find_pipelines(root: Path) -> list[Pipeline]:
    found = []
    wf = root / ".github" / "workflows"
    if wf.is_dir():
        for p in sorted(list(wf.glob("*.yml")) + list(wf.glob("*.yaml"))):
            found.append(Pipeline(p, "github", p.read_text(encoding="utf-8", errors="replace")))
    jenkins = {p for p in root.glob("Jenkinsfile")} | set(root.glob("*.Jenkinsfile"))
    if (root / "jenkins").is_dir():
        jenkins |= set((root / "jenkins").rglob("*.groovy")) | set((root / "jenkins").rglob("Jenkinsfile*"))
    for p in sorted(jenkins):
        found.append(Pipeline(p, "jenkins", p.read_text(encoding="utf-8", errors="replace")))
    for pl in found:
        pl.stages = github_stages(pl.text) if pl.kind == "github" else jenkins_stages(pl.text)
        pl.gates = set(re.findall(r"gate:([a-z0-9][a-z0-9-]*)", pl.text))
    return found


def strip_comments(text: str) -> str:
    return "\n".join(line.split(" #")[0] if not line.lstrip().startswith("#") else "" for line in text.splitlines())


def github_on_block(text: str) -> str:
    """The `on:` trigger section (inline value or indented block)."""
    m = re.search(r"^(?:on|\"on\"|'on'):[ \t]*(.*)(?:\n((?:[ \t]+.*\n?|[ \t]*\n)*))?", strip_comments(text), re.M)
    return (m.group(1) + "\n" + (m.group(2) or "")) if m else ""


def github_stages(text: str) -> set[str]:
    on = github_on_block(text)
    stages = set()
    if re.search(r"\bpull_request(_target)?\b", on):
        stages.add("pre-merge")
    if re.search(r"\bpush\b", on):  # approximate: `branches` / `tags` anywhere in the trigger block
        has_tags, has_branches = bool(re.search(r"\btags\b", on)), bool(re.search(r"\bbranches\b", on))
        if has_branches or not has_tags:
            stages.add("post-merge")
        if has_tags:
            stages.add("release")
    if re.search(r"\bschedule\b", on):
        stages.add("nightly")
    if re.search(r"\brelease\b", on):
        stages.add("release")
    return stages


def jenkins_stages(text: str) -> set[str]:
    stages = set()
    if "changeRequest()" in text:
        stages.add("pre-merge")
    if re.search(r"branch\s+['\"]main['\"]", text):
        stages.add("post-merge")
    if "cron(" in text:
        stages.add("nightly")
    if re.search(r"\btag\b|buildingTag\(\)", text):
        stages.add("release")
    return stages or set(STAGES)  # no condition: runs for every build


# ----------------------------------------------------------------------------- hygiene

def check_secrets(pl: Pipeline, rep: Report) -> None:
    for pattern, what in SECRET_PATTERNS:
        if re.search(pattern, pl.text):
            rep.errors.append(f"{rel(pl)}: looks like a {what}: use the CI secret store, never a literal")


def check_github(pl: Pipeline, rep: Report) -> None:
    text = strip_comments(pl.text)
    if not re.search(r"^permissions:", text, re.M):
        rep.errors.append(f"{rel(pl)}: no top-level `permissions:`; set least privilege (e.g. contents: read)")
    jobs = len(re.findall(r"^\s+runs-on:", text, re.M))
    timeouts = len(re.findall(r"^\s+timeout-minutes:", text, re.M))
    if jobs and timeouts < jobs:
        rep.errors.append(f"{rel(pl)}: {jobs - timeouts} job(s) without `timeout-minutes:`")
    for ref in re.findall(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s]+)", text, re.M):
        if ref.startswith(("./", "docker://")):
            continue
        version = ref.rsplit("@", 1)[1] if "@" in ref else ""
        if not SHA.match(version):
            rep.errors.append(f"{rel(pl)}: `{ref}` is not pinned to a full commit SHA (use owner/repo@<sha> # vX)")
    if "pull_request_target" in text and "ci-check: allow pull_request_target" not in pl.text:
        rep.errors.append(f"{rel(pl)}: `pull_request_target` runs untrusted code with secrets; add "
                          "`# ci-check: allow pull_request_target <reason>` only after review")
    if not pl.stages:
        rep.warnings.append(f"{rel(pl)}: no pull_request, push, schedule or release trigger; it only runs by hand")


def check_jenkins(pl: Pipeline, rep: Report) -> None:
    if not re.search(r"^\s*pipeline\s*\{", pl.text, re.M) and pl.path.suffix != ".groovy":
        rep.errors.append(f"{rel(pl)}: not a declarative `pipeline {{ ... }}`")
    if pl.path.suffix != ".groovy" and "timeout(" not in pl.text:
        rep.errors.append(f"{rel(pl)}: no `timeout(...)` in options; a stuck build would hold an agent forever")


def actionlint(root: Path, pipelines: list[Pipeline], rep: Report) -> None:
    files = [str(p.path) for p in pipelines if p.kind == "github"]
    if not files:
        return
    tool = shutil.which("actionlint")
    if not tool:
        rep.notes.append("actionlint not installed: GitHub workflow syntax not checked (install it for full checks)")
        return
    r = subprocess.run([tool, *files], cwd=root, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        rep.errors += [f"actionlint: {line}" for line in (r.stdout + r.stderr).strip().splitlines()]


# ----------------------------------------------------------------------------- gates

def load_gates(root: Path, rep: Report) -> list[dict]:
    p = root / GATES
    if not p.is_file():
        rep.notes.append(f"{GATES.as_posix()} not written yet (test-architect owns it): no gates checked")
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        rep.errors.append(f"{GATES.as_posix()}: invalid JSON: {exc}")
        return []
    gates = data.get("gates") if isinstance(data, dict) else None
    if not isinstance(gates, list):
        rep.errors.append(f"{GATES.as_posix()}: expected {{\"gates\": [...]}}")
        return []
    seen, valid = set(), []
    for i, g in enumerate(gates):
        where = f"{GATES.as_posix()} gate {i}"
        if not isinstance(g, dict):
            rep.errors.append(f"{where}: must be an object")
            continue
        gid = g.get("id")
        if not isinstance(gid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", gid):
            rep.errors.append(f"{where}: id must be lowercase letters, digits and dashes")
            continue
        if gid in seen:
            rep.errors.append(f"{where}: duplicate id {gid}")
        seen.add(gid)
        if g.get("stage") not in STAGES:
            rep.errors.append(f"{where} ({gid}): stage must be one of {', '.join(STAGES)}")
            continue
        if not isinstance(g.get("command"), str) or not g["command"].strip():
            rep.errors.append(f"{where} ({gid}): command is empty")
        if not isinstance(g.get("required"), bool):
            rep.errors.append(f"{where} ({gid}): required must be true or false")
        valid.append(g)
    return valid


def check_gates(gates: list[dict], pipelines: list[Pipeline], rep: Report) -> list[tuple[dict, list[str]]]:
    wiring = []
    for g in gates:
        where = [rel(p) for p in pipelines if g["id"] in p.gates and g["stage"] in p.stages]
        wiring.append((g, where))
        if where:
            continue
        elsewhere = [rel(p) for p in pipelines if g["id"] in p.gates]
        msg = (f"gate {g['id']} ({g['stage']}) is wired only in {', '.join(elsewhere)}, which doesn't run at "
               f"{g['stage']}" if elsewhere else f"gate {g['id']} ({g['stage']}) is not wired: add a step or stage "
               f"named `gate:{g['id']}` running `{g.get('command', '')}`")
        (rep.errors if g.get("required") else rep.warnings).append(msg)
    known = {g["id"] for g in gates}
    for p in pipelines:
        for gid in sorted(p.gates - known):
            rep.warnings.append(f"{rel(p)}: `gate:{gid}` is not in {GATES.as_posix()} (ask test-architect)")
    return wiring


# ------------------------------------------------------------------------------- main

_ROOT_FOR_REL: list[Path] = [ROOT]


def rel(pl: Pipeline) -> str:
    try:
        return pl.path.relative_to(_ROOT_FOR_REL[0]).as_posix()
    except ValueError:
        return str(pl.path)


def run_checks(root: Path) -> tuple[Report, list[Pipeline], list[tuple[dict, list[str]]]]:
    _ROOT_FOR_REL[0] = root
    rep = Report()
    pipelines = find_pipelines(root)
    if not pipelines:
        rep.notes.append("no pipelines yet (.github/workflows/ or Jenkinsfile)")
    for pl in pipelines:
        check_secrets(pl, rep)
        (check_github if pl.kind == "github" else check_jenkins)(pl, rep)
    actionlint(root, pipelines, rep)
    wiring = check_gates(load_gates(root, rep), pipelines, rep)
    return rep, pipelines, wiring


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
    ap.add_argument("command", nargs="?", choices=("check", "gates"), default="check")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--strict", action="store_true", help="warnings fail too")
    a = ap.parse_args(argv)
    root = a.root.resolve()
    rep, pipelines, wiring = run_checks(root)
    if a.command == "gates":
        if not wiring:
            print("no gates defined")
        for g, where in wiring:
            req = "required" if g.get("required") else "optional"
            print(f"{g['id']:<20} {g['stage']:<11} {req:<9} {', '.join(where) or 'NOT WIRED'}")
        return 0
    print(f"pipelines: {len(pipelines)} ({', '.join(rel(p) + ' [' + ','.join(sorted(p.stages)) + ']' for p in pipelines) or 'none'})")
    for title, items in (("error", rep.errors), ("warning", rep.warnings), ("note", rep.notes)):
        for item in items:
            print(f"{title}: {item}")
    failed = bool(rep.errors) or (a.strict and bool(rep.warnings))
    print("FAILED" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
