#!/usr/bin/env python3
"""Offline checks for Heimdall's CI pipelines and test gates. No CI server, no network.

Checks:
  * pipeline hygiene, GitHub Actions (.github/workflows/*.yml|yaml):
      - top-level `permissions:`, least privilege: no `write-all`, and no `write` scope unless the file says
        why: `# ci-check: allow write <reason>`;
      - every job (except reusable-workflow calls) has its own job-level `timeout-minutes:`;
      - every `uses:` action is pinned to a full 40-character commit SHA (supply chain);
      - no `pull_request_target` unless justified: `# ci-check: allow pull_request_target <reason>`;
      - no secret-looking literals (private keys, AWS access keys, GitHub tokens);
      - actionlint, when installed.
  * pipeline hygiene, Jenkins (Jenkinsfile, *.Jenkinsfile, jenkins/**/Jenkinsfile*): declarative
    `pipeline { }` with a `timeout(...)`; no secret-looking literals (also in jenkins/**/*.groovy).
  * gates (docs/testing/gates.json, owned by test-architect): each gate is valid, and every required gate
    is wired at its stage, as a step or stage named `gate:<id>`.
      GitHub Actions: a workflow's stages come from its `on:` triggers: pull_request(_target) -> pre-merge,
      push with branches (or no filter) -> post-merge, push with tags / release -> release,
      schedule -> nightly. A reusable workflow (`on: workflow_call`) gets the stages of every workflow that
      calls it (`jobs.<id>.uses: ./.github/workflows/<file>`), transitively.
      Jenkins: per `stage('gate:<id>')`, from its `when { }`: changeRequest() -> pre-merge,
      branch 'main' -> post-merge, buildingTag() / tag -> release; no `when` -> every stage the pipeline
      runs at (nightly only if the pipeline has a cron trigger). A `when` the check can't read (not, anyOf,
      allOf, expression, other branches) gives no stage and a warning.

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
    (r"\bgithub_pat_[A-Za-z0-9_]{60,}\b", "GitHub fine-grained token"),
]
SHA = re.compile(r"^[0-9a-f]{40}$")
GATE_NAME = re.compile(r"gate:([a-z0-9][a-z0-9-]*)")
LOCAL_CALL = re.compile(r"^\s+uses:\s*['\"]?\./\.github/workflows/([\w.-]+)", re.M)


@dataclass
class Pipeline:
    path: Path
    kind: str                                   # "github" | "jenkins"
    text: str
    unclear: list[str] = field(default_factory=list)                # jenkins gates with an unreadable when
    stages: set[str] = field(default_factory=set)
    triggers: dict[str, str] = field(default_factory=dict)          # github: event -> its sub-block
    gate_stages: dict[str, set[str]] = field(default_factory=dict)  # gate id -> stages it runs at


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- YAML-ish helpers

def strip_comments(text: str) -> str:
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            out.append("")
            continue
        out.append(re.sub(r"\s+#.*$", "", line))
    return "\n".join(out) + "\n"


def indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def block(lines: list[str], start: int) -> list[str]:
    """Lines belonging to the key on line `start` (more indented than it), blank lines included."""
    base, out = indent(lines[start]), []
    for line in lines[start + 1:]:
        if line.strip() and indent(line) <= base:
            break
        out.append(line)
    return out


def child_keys(lines: list[str]) -> list[tuple[str, int]]:
    """(key, index) of the first-level keys in a block."""
    body = [(i, ln) for i, ln in enumerate(lines) if ln.strip()]
    if not body:
        return []
    level = min(indent(ln) for _, ln in body)
    # sequence items (`- uses: ...` in a compact `steps:` list) are list entries, not keys of this mapping
    return [(m.group(1), i) for i, ln in body
            if indent(ln) == level and (m := re.match(r"\s*['\"]?([\w-]+)['\"]?\s*:", ln))]


def top_key(lines: list[str], *names: str) -> int | None:
    for i, ln in enumerate(lines):
        if re.match(rf"^(?:{'|'.join(map(re.escape, names))}):", ln):
            return i
    return None


# ------------------------------------------------------------------------------- GitHub

def github_triggers(text: str) -> dict[str, str]:
    """Event name -> the text of its configuration (empty when it has none)."""
    lines = strip_comments(text).splitlines()
    i = top_key(lines, "on", '"on"', "'on'")
    if i is None:
        return {}
    inline = lines[i].split(":", 1)[1].strip()
    if inline:  # on: push   /   on: [push, pull_request]
        return {e: "" for e in re.findall(r"[\w-]+", inline)}
    sub = block(lines, i)
    return {name: "\n".join(block(sub, j)) for name, j in child_keys(sub)}


def github_stages(triggers: dict[str, str]) -> set[str]:
    stages = set()
    if "pull_request" in triggers or "pull_request_target" in triggers:
        stages.add("pre-merge")
    if "push" in triggers:
        keys = {k for k, _ in child_keys(triggers["push"].splitlines())}
        if keys & {"branches", "branches-ignore"} or not keys & {"tags"}:
            stages.add("post-merge")
        if "tags" in keys:
            stages.add("release")
    if "schedule" in triggers:
        stages.add("nightly")
    if "release" in triggers:
        stages.add("release")
    return stages


def github_jobs(text: str) -> list[tuple[str, list[str]]]:
    lines = strip_comments(text).splitlines()
    i = top_key(lines, "jobs")
    if i is None:
        return []
    sub = block(lines, i)
    return [(name, block(sub, j)) for name, j in child_keys(sub)]


def permission_problems(text: str) -> list[str]:
    lines = strip_comments(text).splitlines()
    i = top_key(lines, "permissions")
    if i is None:
        return ["no top-level `permissions:`; set least privilege (e.g. contents: read)"]
    inline = lines[i].split(":", 1)[1].strip()
    justified = re.search(r"ci-check: allow write[ \t]+\S+", text)  # the reason on the same line
    if inline == "write-all":
        return ["`permissions: write-all` gives the token every write scope; list the scopes you need"]
    writes = [ln.strip() for ln in block(lines, i) if re.search(r":\s*write\b", ln)]
    if writes and not justified:
        return [f"top-level write scope ({', '.join(writes)}); grant writes per job, or add "
                "`# ci-check: allow write <reason>`"]
    return []


# ------------------------------------------------------------------------------ Jenkins

def brace_block(text: str, start: int) -> str:
    """Text from the first `{` at or after `start` to its matching `}`."""
    open_at = text.find("{", start)
    if open_at < 0:
        return ""
    depth = 0
    for k in range(open_at, len(text)):
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        if depth == 0:
            return text[open_at:k + 1]
    return text[open_at:]


def when_stages(when: str) -> set[str]:
    stages = set()
    if "changeRequest()" in when:
        stages.add("pre-merge")
    if re.search(r"branch\s*\(?\s*['\"]main['\"]", when):
        stages.add("post-merge")
    if re.search(r"buildingTag\(\)|\btag\s*\(?\s*['\"]", when):
        stages.add("release")
    return stages


def jenkins_pipeline_stages(text: str) -> set[str]:
    m = re.search(r"\btriggers\s*\{", text)
    nightly = bool(m and "cron(" in brace_block(text, m.start()))
    return {"pre-merge", "post-merge", "release"} | ({"nightly"} if nightly else set())


def jenkins_gate_stages(text: str, unclear: list[str] | None = None) -> dict[str, set[str]]:
    """Stages per `stage('gate:<id>')`. A `when { }` the check can't read gives no stage (and is listed in
    `unclear`), so a gate is never counted as wired where it may not run."""
    default = jenkins_pipeline_stages(text)
    out = {}
    for m in re.finditer(r"stage\s*\(\s*['\"]gate:([a-z0-9][a-z0-9-]*)['\"]\s*\)", text):
        body = brace_block(text, m.end())
        w = re.search(r"\bwhen\s*\{", body)
        if not w:
            out[m.group(1)] = set(default)
            continue
        when = brace_block(body, w.start())
        stages = set() if re.search(r"\b(not|anyOf|allOf|expression)\s*\{", when) else when_stages(when)
        if not stages and unclear is not None:
            unclear.append(m.group(1))
        out[m.group(1)] = stages
    return out


# ----------------------------------------------------------------------------- discovery

def find_pipelines(root: Path) -> list[Pipeline]:
    found = []
    wf = root / ".github" / "workflows"
    if wf.is_dir():
        for p in sorted(list(wf.glob("*.yml")) + list(wf.glob("*.yaml"))):
            text = p.read_text(encoding="utf-8", errors="replace")
            pl = Pipeline(p, "github", text, triggers=github_triggers(text))
            pl.stages = github_stages(pl.triggers)
            found.append(pl)
    jenkins = set(root.glob("Jenkinsfile")) | set(root.glob("*.Jenkinsfile"))
    if (root / "jenkins").is_dir():
        jenkins |= set((root / "jenkins").rglob("Jenkinsfile*"))
    for p in sorted(jenkins):
        text = p.read_text(encoding="utf-8", errors="replace")
        pl = Pipeline(p, "jenkins", text)
        pl.gate_stages = jenkins_gate_stages(text, pl.unclear)
        pl.stages = set().union(*pl.gate_stages.values()) if pl.gate_stages else jenkins_pipeline_stages(text)
        found.append(pl)
    inherit_reusable_stages(found)
    for pl in found:
        if pl.kind == "github":
            pl.gate_stages = {g: set(pl.stages) for g in GATE_NAME.findall(pl.text)}
    return found


def inherit_reusable_stages(pipelines: list[Pipeline]) -> None:
    """A reusable workflow runs at every stage of the workflows that call it (to a fixed point)."""
    by_name = {p.path.name: p for p in pipelines if p.kind == "github"}
    changed = True
    while changed:
        changed = False
        for caller in by_name.values():
            for name in LOCAL_CALL.findall(strip_comments(caller.text)):
                callee = by_name.get(name)
                if callee and not caller.stages <= callee.stages:
                    callee.stages |= caller.stages
                    changed = True


# ----------------------------------------------------------------------------- hygiene

def check_secrets(pl: Pipeline, rep: Report) -> None:
    for pattern, what in SECRET_PATTERNS:
        if re.search(pattern, pl.text):
            rep.errors.append(f"{rel(pl)}: looks like a {what}: use the CI secret store, never a literal")


def check_github(pl: Pipeline, rep: Report) -> None:
    rep.errors += [f"{rel(pl)}: {p}" for p in permission_problems(pl.text)]
    for name, body in github_jobs(pl.text):
        props = {k for k, _ in child_keys(body)}
        if "uses" in props:      # a reusable-workflow call: the callee's jobs carry the timeouts
            continue
        if "timeout-minutes" not in props:
            rep.errors.append(f"{rel(pl)}: job `{name}` has no job-level `timeout-minutes:`")
    for ref in re.findall(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s]+)", strip_comments(pl.text), re.M):
        if ref.startswith(("./", "docker://")):
            continue
        version = ref.rsplit("@", 1)[1] if "@" in ref else ""
        if not SHA.match(version):
            rep.errors.append(f"{rel(pl)}: `{ref}` is not pinned to a full commit SHA (use owner/repo@<sha> # vX)")
    if "pull_request_target" in pl.triggers and not re.search(r"ci-check: allow pull_request_target[ \t]+\S+", pl.text):
        rep.errors.append(f"{rel(pl)}: `pull_request_target` runs untrusted code with secrets; add "
                          "`# ci-check: allow pull_request_target <reason>` only after review")
    if not pl.stages and set(pl.triggers) != {"workflow_call"}:
        rep.warnings.append(f"{rel(pl)}: no pull_request, push, schedule or release trigger, and no caller; "
                            "it only runs by hand")


def check_jenkins(pl: Pipeline, rep: Report) -> None:
    if not re.search(r"^\s*pipeline\s*\{", pl.text, re.M):
        rep.errors.append(f"{rel(pl)}: not a declarative `pipeline {{ ... }}`")
    if "timeout(" not in pl.text:
        rep.errors.append(f"{rel(pl)}: no `timeout(...)` in options; a stuck build would hold an agent forever")
    for gid in pl.unclear:
        rep.warnings.append(f"{rel(pl)}: stage `gate:{gid}` has a `when {{ }}` the check can't read (use changeRequest(), "
                            "branch 'main' or buildingTag()); its stage is unknown, so it isn't counted as wired")


def actionlint(root: Path, pipelines: list[Pipeline], rep: Report) -> None:
    files = [str(p.path) for p in pipelines if p.kind == "github"]
    if not files:
        return
    tool = shutil.which("actionlint")
    if not tool:
        rep.notes.append("actionlint not installed: GitHub workflow syntax not checked (install it for full checks)")
        return
    try:
        r = subprocess.run([tool, *files], cwd=root, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        rep.errors.append(f"actionlint could not run: {exc}")
        return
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
        where = [rel(p) for p in pipelines if g["stage"] in p.gate_stages.get(g["id"], set())]
        wiring.append((g, where))
        if where:
            continue
        elsewhere = [rel(p) for p in pipelines if g["id"] in p.gate_stages]
        msg = (f"gate {g['id']} ({g['stage']}) is wired only in {', '.join(elsewhere)}, where it doesn't run at "
               f"{g['stage']}" if elsewhere else f"gate {g['id']} ({g['stage']}) is not wired: add a step or stage "
               f"named `gate:{g['id']}` running `{g.get('command', '')}`")
        (rep.errors if g.get("required") else rep.warnings).append(msg)
    known = {g["id"] for g in gates}
    for p in pipelines:
        for gid in sorted(set(p.gate_stages) - known):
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
    if (root / "jenkins").is_dir():  # shared-library code isn't a pipeline, but must not hold secrets either
        for p in sorted((root / "jenkins").rglob("*.groovy")):
            check_secrets(Pipeline(p, "jenkins", p.read_text(encoding="utf-8", errors="replace")), rep)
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
    listed = ", ".join(f"{rel(p)} [{','.join(sorted(p.stages)) or 'manual'}]" for p in pipelines) or "none"
    print(f"pipelines: {len(pipelines)} ({listed})")
    for title, items in (("error", rep.errors), ("warning", rep.warnings), ("note", rep.notes)):
        for item in items:
            print(f"{title}: {item}")
    failed = bool(rep.errors) or (a.strict and bool(rep.warnings))
    print("FAILED" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
