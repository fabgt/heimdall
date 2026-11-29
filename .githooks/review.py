#!/usr/bin/env python3
"""Heimdall review pipeline: rules, caching, review agents and HTML reports.

Token strategy (see AGENTS.md, "Defaults for every agent"):
  * Everything deterministic happens here, not in the model: git data, filtering,
    size caps, rule-based decisions, caching, verdicts and HTML rendering.
  * A model is called only when rules cannot decide. It receives a size-capped diff,
    has read-only tools, and returns compact JSON validated by a schema.
  * Results are cached per commit, and every model run logs its cost.

Usage:
  review.py run <event> <base|-> <head> [--mode triage|deep]   one review (manual use)
  review.py hook post-commit                                   quick triage of HEAD
  review.py hook pre-push <remote>                             deep review of what is pushed (stdin from git)

Environment:
  SKIP_REVIEW=1     skip everything           REVIEW_BLOCK=0   don't block the push on critical findings
  FORCE_REVIEW=1    no rule/cache shortcuts   CLAUDE_BIN=path  Claude Code CLI to use
  TRIAGE_MODEL      default sonnet            REVIEW_MODEL     default opus
  ALLOW_FABLE=1     permit a fable model (otherwise replaced by opus)
  REVIEW_DEBUG=1    print a traceback when the reviewer itself fails (hooks still let git continue)
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import html
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
ZERO_SHA = "0" * 40

MODES = {
    "triage": {"agent": "commit-triage", "model_env": "TRIAGE_MODEL", "model": "sonnet", "effort": "low", "max_diff": 60_000},
    "deep": {"agent": "code-reviewer", "model_env": "REVIEW_MODEL", "model": "opus", "effort": "high", "max_diff": 300_000},
}

# Never sent to the model: generated or lock files.
DIFF_EXCLUDES = [
    ":(exclude,glob)**/*.lock",
    ":(exclude,glob)**/package-lock.json",
    ":(exclude,glob)**/pnpm-lock.yaml",
    ":(exclude,glob)**/*.min.js",
    ":(exclude,glob)**/*.min.css",
]

# Rule-based triage: a small change is merged without a model call only when EVERY file
# is on this allowlist of plain documentation: .md/.rst under docs/, plus service READMEs
# (services/<name>/README.md). Everything else goes to the model, notably *.txt (e.g.
# requirements.txt), agent instructions at any depth, .github/, docs/adr/, docs/design/, docs/infra/ and docs/testing/ (decisions)
# and the root README.md (the specification).
TRIVIAL_DOC_SUFFIXES = {".md", ".rst"}
TRIVIAL_DOC_DIRS = ("docs/",)
AGENT_INSTRUCTION_NAMES = {"AGENTS.md", "CLAUDE.md"}
NEVER_TRIVIAL_PREFIXES = (".github/", ".claude/", ".githooks/", "docs/adr/", "docs/design/", "docs/infra/", "docs/testing/")  # decisions
TRIVIAL_MAX_LINES = 40

_STR_LIST = {"type": "array", "items": {"type": "string"}}

TRIAGE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["decision", "risk", "reason", "changes", "risk_areas", "spotted", "questions"],
    "properties": {
        "decision": {"type": "string", "enum": ["merge", "deep-review"]},
        "risk": {"type": "string", "enum": ["low", "medium", "high"]},
        "reason": {"type": "string"},
        "changes": _STR_LIST,
        "risk_areas": _STR_LIST,
        "spotted": _STR_LIST,
        "questions": _STR_LIST,
    },
}

DEEP_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "findings", "positives", "not_checked", "questions"],
    "properties": {
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["severity", "category", "file", "line", "title", "code", "problem", "suggestion", "requirement"],
                "properties": {
                    "severity": {"type": "string", "enum": ["critical", "major", "minor", "nit"]},
                    "category": {"type": "string"},
                    "file": {"type": "string"},
                    "line": {"type": "integer"},
                    "title": {"type": "string"},
                    "code": {"type": "string"},
                    "problem": {"type": "string"},
                    "suggestion": {"type": "string"},
                    "requirement": {"type": "string"},
                },
            },
        },
        "positives": _STR_LIST,
        "not_checked": _STR_LIST,
        "questions": _STR_LIST,
        "tasks": {  # only when the prompt lists tasks for you to verify
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "criteria_met", "note"],
                "properties": {
                    "id": {"type": "string"},
                    "criteria_met": {"type": "boolean"},
                    "note": {"type": "string"},
                },
            },
        },
    },
}

SEVERITIES = ["critical", "major", "minor", "nit"]
TASK_REF = re.compile(r"\bT-\d{4}\b")
TASK_CRITERIA_MAX = 1500  # characters of acceptance criteria per task in the prompt


# --------------------------------------------------------------------------- git

def git(*args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def short(sha: str) -> str:
    return git("rev-parse", "--short", sha).strip()


def parent_of(sha: str) -> str:
    return git("rev-parse", "-q", "--verify", f"{sha}~1", check=False).strip() or "-"


def commit_list(base: str, head: str) -> list[dict]:
    rng = head if base == "-" else f"{base}..{head}"
    out = git("log", "--format=%H%x1f%h%x1f%an%x1f%ad%x1f%s", "--date=short", rng)
    keys = ("sha", "short", "author", "date", "subject")
    return [dict(zip(keys, line.split("\x1f"))) for line in out.splitlines() if line]


def changed_files(base: str, head: str) -> list[dict]:
    status = {}
    for line in git("diff", "--name-status", "--no-renames", base, head).splitlines():
        code, path = line.split("\t", 1)
        status[path] = {"A": "added", "D": "deleted", "M": "modified"}.get(code[0], code)
    files = []
    for line in git("diff", "--numstat", "--no-renames", base, head).splitlines():
        added, deleted, path = line.split("\t", 2)
        binary = added == "-"
        files.append({
            "path": path,
            "status": status.get(path, "modified"),
            "added": 0 if binary else int(added),
            "deleted": 0 if binary else int(deleted),
            "binary": binary,
        })
    return files


def is_trivial_doc(path: str) -> bool:
    """True only for allowlisted documentation that may be merged by rule (see above)."""
    p = PurePosixPath(path)
    if p.name in AGENT_INSTRUCTION_NAMES or path.startswith(NEVER_TRIVIAL_PREFIXES):
        return False
    if p.suffix.lower() not in TRIVIAL_DOC_SUFFIXES:
        return False
    if path.startswith(TRIVIAL_DOC_DIRS):
        return True
    return len(p.parts) == 3 and p.parts[0] == "services" and p.name == "README.md"


def looks_like_doc(path: str) -> bool:
    """Prose files: only used to put them after code when the diff is size-capped."""
    return PurePosixPath(path).suffix.lower() in {".md", ".rst"}


def capped_diff(base: str, head: str, max_bytes: int) -> tuple[str, list[str]]:
    """Diff with noise excluded, capped at file boundaries. Source files first, docs last."""
    diff = git("diff", "--no-renames", base, head, "--", ".", *DIFF_EXCLUDES)
    chunks = [c for c in re.split(r"(?m)^(?=diff --git )", diff) if c.strip()]

    def path_of(chunk: str) -> str:
        m = re.match(r"diff --git a/(.*?) b/", chunk)
        return m.group(1) if m else ""

    chunks.sort(key=lambda c: looks_like_doc(path_of(c)))  # stable: code before docs
    kept, skipped, size = [], [], 0
    for chunk in chunks:
        if size + len(chunk.encode()) <= max_bytes:
            kept.append(chunk)
            size += len(chunk.encode())
        else:
            skipped.append(path_of(chunk))
    return "".join(kept), skipped


# ------------------------------------------------------------------------ claude

def find_claude() -> list[str] | None:
    """Command to run the Claude Code CLI. CLAUDE_BIN may be a path or a command with arguments."""
    env = os.environ.get("CLAUDE_BIN")
    if env:
        if os.path.exists(env):
            return [env]
        parts = shlex.split(env)
        return parts if parts and shutil.which(parts[0]) else None
    found = shutil.which("claude")
    if found:
        return [found]
    pattern = str(Path.home() / ".vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude*")

    def version(p: str) -> tuple[int, ...]:
        m = re.search(r"claude-code-(\d+)\.(\d+)\.(\d+)", p)
        return tuple(int(x) for x in m.groups()) if m else (0,)

    candidates = sorted(glob.glob(pattern), key=version)
    return [candidates[-1]] if candidates else None


def pick_model(mode: str, warn: bool = False) -> str:
    cfg = MODES[mode]
    model = os.environ.get(cfg["model_env"]) or cfg["model"]
    if "fable" in model.lower() and os.environ.get("ALLOW_FABLE") != "1":
        if warn:
            log(f"review: '{model}' is reserved for rare, explicit use (set ALLOW_FABLE=1). Using opus instead.")
        model = "opus"
    return model


def run_agent(mode: str, prompt: str, log_path: Path) -> tuple[dict, dict]:
    claude = find_claude()
    if not claude:
        raise RuntimeError("Claude Code CLI not found; set CLAUDE_BIN or install it")
    cfg = MODES[mode]
    model = pick_model(mode)
    schema = TRIAGE_SCHEMA if mode == "triage" else DEEP_SCHEMA
    cmd = [
        *claude, "-p",
        "--agent", cfg["agent"],
        "--model", model,
        "--effort", cfg["effort"],
        "--output-format", "json",
        "--json-schema", json.dumps(schema),
        "--permission-mode", "dontAsk",          # anything not allowed below is denied
        "--allowedTools", "Read,Grep,Glob,StructuredOutput",  # read-only: the agents never write
        "--no-session-persistence",
    ]
    started = time.monotonic()
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=1800)
    log_path.write_text(r.stdout + "\n--- stderr ---\n" + r.stderr, encoding="utf-8")
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"no JSON from claude (exit {r.returncode}); see {log_path}") from None
    result = data.get("structured_output")
    if not isinstance(result, dict):
        result = json_from_text(data.get("result") or "")  # fallback: JSON written as text
    if data.get("is_error") or not isinstance(result, dict) or not set(schema["required"]) <= set(result):
        raise RuntimeError(f"agent failed ({data.get('subtype')}); see {log_path}")
    usage = data.get("usage") or {}
    meta = {
        "model": model,
        "cost": data.get("total_cost_usd") or 0.0,
        "seconds": round(time.monotonic() - started),
        "tokens_in": (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
        + (usage.get("cache_read_input_tokens") or 0),
        "tokens_out": usage.get("output_tokens") or 0,
    }
    return result, meta


def json_from_text(text: str) -> dict | None:
    """Last JSON object in a text reply (fenced or bare), or None."""
    candidates = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S) or [text[text.find("{"):text.rfind("}") + 1]]
    for chunk in reversed(candidates):
        try:
            obj = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


# ------------------------------------------------------------------------ prompt

def build_prompt(mode: str, event: str, base: str, head: str, commits: list[dict], files: list[dict],
                 tasks: list | None = None) -> str:
    diff, skipped = capped_diff(base if base != "-" else EMPTY_TREE, head, MODES[mode]["max_diff"])
    lines = [
        f"Event: {event}. Range: {short_or_empty(base)}..{short(head)}. Branch: {current_branch()}.",
        "",
        "Commits:",
        *[f"- {c['short']} {c['subject']}" for c in commits],
        "",
        "Changed files (+added -deleted):",
        *[f"- {f['path']} ({f['status']}, {line_delta(f)})" for f in files],
    ]
    if skipped:
        lines += ["", "Not included in the diff below because of the size cap (read them only if needed):",
                  *[f"- {p}" for p in skipped]]
    if mode == "deep":
        lines += task_prompt(tasks_to_verify(base, head) if tasks is None else tasks)
    lines += ["", "Lock and minified files are excluded from the diff.", "", "Diff:", "```diff", diff, "```"]
    return "\n".join(lines)


# ------------------------------------------------------------------------- tasks

def task_module():
    """tools/tasks/tasks.py of the repository under review, or None when it has none."""
    path = Path(git("rev-parse", "--show-toplevel").strip()) / "tools" / "tasks" / "tasks.py"
    if not path.is_file():
        return None
    name = "heimdall_tasks"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look their module up here
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return mod


def referenced_task_ids(base: str, head: str) -> list[str]:
    rng = head if base == "-" else f"{base}..{head}"
    return sorted(set(TASK_REF.findall(git("log", "--format=%B", rng, check=False))))


def tasks_to_verify(base: str, head: str) -> list:
    """Tasks mentioned in the commits that code-reviewer verifies and that wait for review.

    Never raises: a broken board (bad encoding, broken tasks.py) must not stop or skip the review.
    """
    try:
        return _tasks_to_verify(base, head)
    except Exception as exc:  # noqa: BLE001
        log(f"review: task board ignored ({type(exc).__name__}): {exc}")
        return []


def _tasks_to_verify(base: str, head: str) -> list:
    ids = referenced_task_ids(base, head)
    mod = task_module() if ids else None
    if mod is None:
        return []
    root = Path(git("rev-parse", "--show-toplevel").strip())
    found = []
    for task_id in ids:
        try:
            t = mod.find(root, task_id)
        except SystemExit:
            continue
        if t["verify"] == "code-reviewer" and t["status"] == "review":
            found.append(t)
    return found


def task_prompt(tasks: list) -> list[str]:
    if not tasks:
        return []
    lines = ["", "Tasks to verify (you are their verifier). For each, add an entry to `tasks` with its id, "
             "`criteria_met` (true only if this change demonstrably meets every acceptance criterion) and a "
             "one-sentence `note`:"]
    for t in tasks:
        m = re.search(r"## Acceptance criteria\s*\n(.*?)(?:\n## |\Z)", t.body, re.S)
        criteria = (m.group(1).strip() if m else "(no acceptance criteria section)")[:TASK_CRITERIA_MAX]
        lines += ["", f"{t['id']}: {t['title']} ({t.path.name})", criteria]
    return lines


def apply_task_verdicts(summary: dict) -> None:
    """Close (or send back) the code-reviewer tasks the review judged. Deterministic: no model call."""
    if os.environ.get("REVIEW_TASKS") == "0" or not summary.get("tasks"):
        return
    mod = task_module()
    if mod is None:
        return
    root = Path(git("rev-parse", "--show-toplevel").strip())
    clean = summary.get("critical", 1) == 0 and summary.get("major", 1) == 0
    changed, paths = [], []
    for t in summary["tasks"]:
        ok = clean and t["criteria_met"]
        why = t["note"] or ("acceptance criteria met" if t["criteria_met"] else "acceptance criteria not met")
        if not clean:
            why = f"{summary['critical']} critical and {summary['major']} major findings; {why}"
        try:
            outcome = mod.review_outcome(root, t["id"], ok, f"code-reviewer ({summary['report']}): {why}")
        except SystemExit as exc:
            log(f"review: task {t['id']}: {exc}")
            continue
        if outcome:
            changed.append(outcome)
            paths.append(mod.find(root, t["id"]).path.relative_to(root).as_posix())
    if changed:
        log(f"review: tasks updated: {', '.join(changed)}. Commit them to record it. "
            f"If the remote rejects this push, undo only these with: git checkout -- {' '.join(paths)}")


def line_delta(f: dict) -> str:
    return "binary" if f["binary"] else "+%d -%d" % (f["added"], f["deleted"])


def short_or_empty(base: str) -> str:
    return "(root)" if base == "-" else short(base)


def current_branch() -> str:
    return git("rev-parse", "--abbrev-ref", "HEAD", check=False).strip() or "?"


# ------------------------------------------------------------------------ review

def reviews_dir() -> Path:
    d = Path(git("rev-parse", "--show-toplevel").strip()) / ".reviews"
    (d / "logs").mkdir(parents=True, exist_ok=True)
    (d / "cache").mkdir(parents=True, exist_ok=True)
    return d


def deep_cache_path(base: str, head: str) -> Path:
    return reviews_dir() / "cache" / f"deep-{base[:12]}-{head[:12]}.json"


def cache_path(head: str) -> Path:
    return reviews_dir() / "cache" / f"{git('rev-parse', head).strip()}.json"


def run_review(event: str, base: str, head: str, mode: str) -> dict | None:
    """Run one review. Returns the summary dict, or None if it could not run."""
    rdir = reviews_dir()
    head_full = git("rev-parse", head).strip()
    base_full = "-" if base == "-" else git("rev-parse", base).strip()
    diff_base = EMPTY_TREE if base_full == "-" else base_full
    commits = commit_list(base_full, head_full)
    files = changed_files(diff_base, head_full)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}-{mode if mode == 'triage' else event}-{head_full[:7]}"
    report = rdir / f"{name}.html"
    ctx = {"event": event, "range": f"{short_or_empty(base_full)}..{head_full[:7]}", "branch": current_branch(),
           "date": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "commits": commits, "files": files}

    if mode == "triage":
        decided = None if os.environ.get("FORCE_REVIEW") == "1" else rule_triage(files)
        if decided:
            result, meta = decided, {"model": "rules (no model call)", "cost": 0.0, "seconds": 0, "tokens_in": 0, "tokens_out": 0}
        else:
            log(f"review: triage of {ctx['range']} with {pick_model(mode, warn=True)} ...")
            result, meta = call_agent(mode, event, base_full, head_full, commits, files, rdir / "logs" / f"{name}.log")
            if result is None:
                return None
        deep_base = "-" if base_full == "-" else base_full[:7]
        ctx["deep_command"] = f"sh .githooks/review.sh manual {deep_base} {head_full[:7]}"
        write_atomic(report, render_triage(ctx, result, meta))
        summary = {"kind": "TRIAGE", "decision": result["decision"], "risk": result["risk"],
                   "questions": len(result["questions"]), "cost": meta["cost"], "report": rel(report)}
        if base_full == parent_of(head_full) or (base_full == "-" and parent_of(head_full) == "-"):
            write_atomic(cache_path(head_full), json.dumps({**summary, "reason": result["reason"],
                                                            "source": meta["model"]}))
    else:
        cached = deep_cache_path(base_full, head_full)
        if os.environ.get("FORCE_REVIEW") != "1" and cached.exists():
            try:
                summary = json.loads(cached.read_text(encoding="utf-8"))
                if (rdir.parent / summary["report"]).exists():
                    print(format_summary(summary))
                    log(f"review: same range already reviewed; reusing {summary['report']} (FORCE_REVIEW=1 to redo)")
                    return summary
            except (OSError, ValueError, KeyError, TypeError):
                pass  # corrupt cache entry: review again
        log(f"review: deep review of {ctx['range']} with {pick_model(mode, warn=True)} (a few minutes) ...")
        to_verify = tasks_to_verify(base_full, head_full)  # read once: the prompt and the filter use the same list
        result, meta = call_agent(mode, event, base_full, head_full, commits, files,
                                  rdir / "logs" / f"{name}.log", to_verify)
        if result is None:
            return None
        listed = {t["id"] for t in to_verify}
        extra = [t["id"] for t in result["tasks"] if t["id"] not in listed]
        if extra:
            log(f"review: ignoring verdicts for tasks not listed in the prompt: {', '.join(extra)}")
        result["tasks"] = [t for t in result["tasks"] if t["id"] in listed]
        result["tasks_missing"] = sorted(listed - {t["id"] for t in result["tasks"]})
        if result["tasks_missing"]:
            log(f"review: no verdict for {', '.join(result['tasks_missing'])}; they stay in review "
                "(FORCE_REVIEW=1 to review again)")
        counts = {s: sum(1 for f in result["findings"] if f["severity"] == s) for s in SEVERITIES}
        verdict = "blocking" if counts["critical"] else "changes-requested" if counts["major"] else "ok"
        summary = {"kind": "REVIEW", "verdict": verdict, **counts, "questions": len(result["questions"]),
                   "cost": meta["cost"], "report": rel(report), "tasks": result["tasks"]}
        try:  # the verdict (which may block the push) must survive any problem writing files
            write_atomic(report, render_deep(ctx, result, meta, counts, verdict))
            write_atomic(deep_cache_path(base_full, head_full), json.dumps(summary))
        except OSError as exc:
            log(f"review: could not write the report ({exc}); verdict: {verdict}")
            print(format_summary(summary))
            return summary

    try:  # convenience copy only (may be locked by a viewer on Windows): never lose the verdict over it
        write_atomic(rdir / "latest.html", report.read_text(encoding="utf-8"))
    except OSError as exc:
        log(f"review: could not update .reviews/latest.html ({exc}); open {rel(report)} instead")
    print(format_summary(summary))
    log(f"review: report at {rel(report)} (also .reviews/latest.html)")
    return summary


def _text(value: object) -> str:
    return "" if value is None else str(value)


def _texts(value: object) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [_text(v) for v in value if v is not None]
    return [_text(value)] if value else []


def _int(value: object) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def normalize_triage(r: dict) -> dict:
    """Coerce model output to the triage shape. Unknown values fall back to the safe choice."""
    decision = _text(r.get("decision")).strip().lower()
    risk = _text(r.get("risk")).strip().lower()
    return {
        "decision": decision if decision in ("merge", "deep-review") else "deep-review",
        "risk": risk if risk in ("low", "medium", "high") else "medium",
        "reason": _text(r.get("reason")) or "No reason given.",
        **{k: _texts(r.get(k)) for k in ("changes", "risk_areas", "spotted", "questions")},
    }


def normalize_deep(r: dict) -> dict:
    """Coerce model output to the deep-review shape before verdicts and rendering."""
    questions = _texts(r.get("questions"))
    findings = []
    for f in r.get("findings") or []:
        if not isinstance(f, dict):
            continue
        severity = _text(f.get("severity")).strip().lower()
        if severity == "question":  # some models file questions as findings
            questions.append(_text(f.get("title")) or _text(f.get("problem")))
            continue
        findings.append({
            "severity": severity if severity in SEVERITIES else "major",  # unknown: treat as a real issue
            "line": _int(f.get("line")),
            **{k: _text(f.get(k)) for k in ("category", "file", "title", "code", "problem", "suggestion", "requirement")},
        })
    return {
        "summary": _text(r.get("summary")),
        "findings": findings,
        "positives": _texts(r.get("positives")),
        "not_checked": _texts(r.get("not_checked")),
        "questions": questions,
        "tasks": [{"id": _text(t.get("id")).strip(), "criteria_met": t.get("criteria_met") is True,
                   "note": _text(t.get("note"))}
                  for t in r.get("tasks") or []
                  if isinstance(t, dict) and TASK_REF.fullmatch(_text(t.get("id")).strip())],
    }


def write_atomic(path: Path, text: str) -> None:
    """Write via a temp file + os.replace, so readers never see a half-written file."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def call_agent(mode, event, base, head, commits, files, log_path, tasks=None):
    prompt = build_prompt(mode, event, base, head, commits, files, tasks)
    try:
        result, meta = run_agent(mode, prompt, log_path)
        return (normalize_triage(result) if mode == "triage" else normalize_deep(result)), meta
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
        log(f"review: failed: {exc}")
        return None, None


def rule_triage(files: list[dict]) -> dict | None:
    if not files:
        return triage_result("merge", "low", "Empty change: nothing to review.")
    total = sum(f["added"] + f["deleted"] for f in files)
    if total <= TRIVIAL_MAX_LINES and all(is_trivial_doc(f["path"]) and not f["binary"] for f in files):
        return triage_result("merge", "low", f"Small change ({total} lines) to allowlisted documentation only "
                                             "(docs/ or service READMEs).")
    return None


def triage_result(decision: str, risk: str, reason: str) -> dict:
    return {"decision": decision, "risk": risk, "reason": reason, "changes": [], "risk_areas": [],
            "spotted": [], "questions": []}


def format_summary(s: dict) -> str:
    if s["kind"] == "TRIAGE":
        body = f"decision={s['decision']} risk={s['risk']} questions={s['questions']}"
    else:
        body = (f"verdict={s['verdict']} " + " ".join(f"{k}={s[k]}" for k in SEVERITIES)
                + f" questions={s['questions']}")
    return f"{s['kind']}: {body} cost=${s['cost']:.3f} report={s['report']}"


def rel(p: Path) -> str:
    return p.relative_to(Path(git("rev-parse", "--show-toplevel").strip())).as_posix()


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ------------------------------------------------------------------------- hooks

def hook_post_commit(sha: str | None) -> int:
    # The hook passes the SHA it saw: HEAD may have moved by the time this background job runs.
    head = git("rev-parse", sha or "HEAD").strip()
    run_review("post-commit", parent_of(head), head, "triage")
    return 0


def hook_pre_push(remote: str) -> int:
    blocked = False
    for line in sys.stdin.read().splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        local_ref, local_sha, _remote_ref, remote_sha = parts
        if local_sha == ZERO_SHA:
            continue  # branch deletion
        if remote_sha != ZERO_SHA and subprocess.run(["git", "cat-file", "-e", remote_sha]).returncode == 0:
            base = remote_sha
        else:
            default = git("symbolic-ref", "-q", "--short", f"refs/remotes/{remote}/HEAD", check=False).strip() \
                or f"{remote}/main"
            base = git("merge-base", local_sha, default, check=False).strip() or "-"
        shas = [c["sha"] for c in commit_list(base, local_sha)]
        if not shas:
            continue
        if os.environ.get("FORCE_REVIEW") != "1" and all_triaged_trivial(shas):
            waiting = [t["id"] for t in tasks_to_verify(base, local_sha)]
            if not waiting or os.environ.get("REVIEW_TASKS") == "0":
                log(f"review: all {len(shas)} commit(s) were triaged as trivial; deep review skipped "
                    "(FORCE_REVIEW=1 to run it).")
                continue
            log(f"review: commits are trivial, but {', '.join(waiting)} wait for code-reviewer: "
                "running the deep review to verify them.")
        try:
            summary = run_review("pre-push", base, local_sha, "deep")
        except Exception as exc:  # noqa: BLE001 - reviewer failure never blocks, but keeps earlier blocks
            log(f"review: error reviewing {local_ref} ({type(exc).__name__}): {exc}")
            continue
        if summary:
            try:
                apply_task_verdicts(summary)
            except Exception as exc:  # noqa: BLE001 - task bookkeeping never changes the push outcome
                log(f"review: could not update tasks ({type(exc).__name__}): {exc}")
        if summary and os.environ.get("REVIEW_BLOCK", "1") != "0" and summary["verdict"] == "blocking":
            log(f"review: push blocked: critical findings in {local_ref.removeprefix('refs/heads/')}. "
                "Fix them, or push anyway with REVIEW_BLOCK=0. See .reviews/latest.html")
            blocked = True
    return 1 if blocked else 0


def all_triaged_trivial(shas: list[str]) -> bool:
    for sha in shas:
        p = reviews_dir() / "cache" / f"{sha}.json"
        try:
            decision = json.loads(p.read_text(encoding="utf-8")).get("decision")
        except (OSError, ValueError, AttributeError):  # missing, unreadable or corrupt: not proven trivial
            return False
        if decision != "merge":
            return False
    return True


# ------------------------------------------------------------------------- HTML

def e(text: object) -> str:
    return html.escape(str(text), quote=True)


CSS = """
:root{--bg:#fff;--fg:#1f2328;--muted:#59636e;--border:#d1d9e0;--card:#f6f8fa;--code:#eff2f5;
--critical:#cf222e;--major:#bc4c00;--minor:#9a6700;--nit:#59636e;--question:#8250df;--ok:#1a7f37}
@media (prefers-color-scheme:dark){:root{--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--border:#3d444d;
--card:#151b23;--code:#1f2630;--critical:#ff7b72;--major:#ffa657;--minor:#d29922;--nit:#9198a1;
--question:#d2a8ff;--ok:#3fb950}}
*{box-sizing:border-box}
body{margin:0;padding:24px 16px 64px;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1000px;margin:0 auto}
h1{font-size:1.45rem;margin:0 0 4px}
h2{font-size:1.1rem;margin:28px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--border)}
.meta{color:var(--muted);font-size:.9rem}
code,pre{font-family:ui-monospace,"Cascadia Code",Consolas,monospace}
code{background:var(--code);padding:1px 5px;border-radius:4px;font-size:.88em}
pre{background:var(--code);padding:12px;border-radius:6px;overflow-x:auto;font-size:.85rem;margin:8px 0}
pre code{background:none;padding:0}
.badge{display:inline-block;margin-top:12px;padding:4px 12px;border-radius:999px;font-weight:600;color:#fff;background:var(--accent)}
.ok,.merge{--accent:var(--ok)} .changes-requested,.deep-review{--accent:var(--major)} .blocking{--accent:var(--critical)}
.counts{display:flex;flex-wrap:wrap;gap:8px;margin:16px 0}
.count{border:1px solid var(--border);border-radius:6px;padding:8px 14px;min-width:96px;background:var(--card)}
.count b{display:block;font-size:1.4rem;color:var(--sev)}
.table-wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.9rem}
th,td{text-align:left;padding:6px 10px;border-bottom:1px solid var(--border);vertical-align:top}
th{color:var(--muted);font-weight:600}
.card{border:1px solid var(--border);border-left:4px solid var(--sev,var(--accent));border-radius:6px;padding:12px 16px;margin:12px 0;background:var(--card)}
.card h3{margin:0 0 4px;font-size:1rem}
.card p{margin:8px 0}
.where{color:var(--muted);font-size:.85rem}
.sev{display:inline-block;font-size:.75rem;font-weight:700;text-transform:uppercase;color:var(--sev);border:1px solid var(--sev);border-radius:4px;padding:0 6px;margin-right:6px}
.critical{--sev:var(--critical)} .major{--sev:var(--major)} .minor{--sev:var(--minor)} .nit{--sev:var(--nit)} .question{--sev:var(--question)}
ul{padding-left:22px}
footer{margin-top:40px;color:var(--muted);font-size:.8rem}
"""


def page(title: str, body: str, meta: dict) -> str:
    cost = f"${meta['cost']:.3f}" if meta["cost"] else "no cost"
    tokens = f" · {meta['tokens_in']:,} tokens in / {meta['tokens_out']:,} out" if meta["tokens_in"] else ""
    footer = (f"<footer>{e(meta['model'])} · {cost} · {meta['seconds']} s{tokens}. "
              "Rendered by <code>.githooks/review.py</code>. Not committed (.reviews/ is gitignored).</footer>")
    return (f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{e(title)}</title><style>{CSS}</style></head><body><main>{body}{footer}</main></body></html>\n")


def ul(items: list[str], empty: str = "None.") -> str:
    return "<ul>" + "".join(f"<li>{e(i)}</li>" for i in items) + "</ul>" if items else f"<p>{e(empty)}</p>"


def header(kind: str, ctx: dict, title: str) -> str:
    return (f"<h1>{e(kind)}: {e(title)}</h1><div class=\"meta\">Event <code>{e(ctx['event'])}</code> · "
            f"Range <code>{e(ctx['range'])}</code> · Branch <code>{e(ctx['branch'])}</code> · {e(ctx['date'])}</div>")


def render_triage(ctx: dict, r: dict, meta: dict) -> str:
    subject = ctx["commits"][0]["subject"] if len(ctx["commits"]) == 1 else f"{len(ctx['commits'])} commits"
    label = "Trivial: OK to merge" if r["decision"] == "merge" else "Deeper review recommended"
    command = (f"<p>Run the full review:</p><pre><code>{e(ctx['deep_command'])}</code></pre>"
               if r["decision"] == "deep-review" else "")
    body = (header("Commit triage", ctx, subject)
            + f"<div class=\"card {e(r['decision'])}\"><span class=\"badge\">{e(label)}</span>"
            + f"<p>{e(r['reason'])} <span class=\"meta\">(risk: {e(r['risk'])})</span></p>{command}</div>"
            + (f"<h2>Questions for you</h2>{ul(r['questions'])}" if r["questions"] else "")
            + f"<h2>What changed</h2>{ul(r['changes'] or [f['path'] for f in ctx['files']])}"
            + f"<h2>Risk areas</h2>{ul(r['risk_areas'])}"
            + f"<h2>Spotted in passing</h2>{ul(r['spotted'], 'Nothing obvious.')}")
    return page(f"Triage {ctx['range']}: {label}", body, meta)


def task_section(r: dict) -> str:
    if not r.get("tasks") and not r.get("tasks_missing"):
        return ""
    items = ["%s: %s. %s" % (t["id"], "criteria met" if t["criteria_met"] else "not met", t["note"])
             for t in r.get("tasks", [])]
    items += ["%s: no verdict from the reviewer; it stays in review." % i for i in r.get("tasks_missing", [])]
    return "<h2>Tasks verified</h2>" + ul(items)


def render_deep(ctx: dict, r: dict, meta: dict, counts: dict, verdict: str) -> str:
    findings = sorted(r["findings"], key=lambda f: (SEVERITIES.index(f["severity"]), f["file"], f["line"]))
    cards = "".join(
        f"<section class=\"card {e(f['severity'])}\"><h3><span class=\"sev\">{e(f['severity'])}</span>{e(f['title'])}</h3>"
        f"<div class=\"where\"><code>{e(f['file'])}{':' + str(f['line']) if f['line'] else ''}</code> · {e(f['category'])}"
        f"{' · ' + e(f['requirement']) if f['requirement'] else ''}</div>"
        + (f"<pre><code>{e(f['code'])}</code></pre>" if f["code"].strip() else "")
        + f"<p><b>Problem:</b> {e(f['problem'])}</p><p><b>Suggestion:</b> {e(f['suggestion'])}</p></section>"
        for f in findings) or "<p>No findings.</p>"
    count_boxes = "".join(f"<div class=\"count {s}\"><b>{counts[s]}</b>{s}</div>" for s in SEVERITIES)
    count_boxes += f"<div class=\"count question\"><b>{len(r['questions'])}</b>questions</div>"
    per_file = {f["path"]: 0 for f in ctx["files"]}
    for f in r["findings"]:
        per_file[f["file"]] = per_file.get(f["file"], 0) + 1
    commit_rows = "".join(f"<tr><td><code>{e(c['short'])}</code></td><td>{e(c['author'])}</td><td>{e(c['subject'])}</td></tr>"
                          for c in ctx["commits"])
    file_rows = "".join(f"<tr><td><code>{e(f['path'])}</code></td><td>{e(f['status'])}</td>"
                        f"<td>{line_delta(f)}</td><td>{per_file.get(f['path'], 0)}</td></tr>"
                        for f in ctx["files"])
    body = (header("Code review", ctx, ctx["commits"][0]["subject"] if len(ctx["commits"]) == 1 else f"{len(ctx['commits'])} commits")
            + f"<div class=\"{verdict}\"><span class=\"badge\">{e(verdict)}</span></div>"
            + f"<div class=\"counts\">{count_boxes}</div>"
            + f"<h2>Summary</h2><p>{e(r['summary'])}</p>"
            + (f"<h2>Questions for you</h2>{ul(r['questions'])}" if r["questions"] else "")
            + task_section(r)
            + f"<h2>Findings</h2>{cards}"
            + f"<h2>Commits</h2><div class=\"table-wrap\"><table><tr><th>Commit</th><th>Author</th><th>Message</th></tr>{commit_rows}</table></div>"
            + f"<h2>Files</h2><div class=\"table-wrap\"><table><tr><th>File</th><th>Change</th><th>Lines</th><th>Findings</th></tr>{file_rows}</table></div>"
            + f"<h2>What is good</h2>{ul(r['positives'])}"
            + f"<h2>Not checked</h2>{ul(r['not_checked'])}")
    return page(f"Review {ctx['range']}: {verdict}", body, meta)


# -------------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    if os.environ.get("SKIP_REVIEW") == "1":
        log("review: skipped (SKIP_REVIEW=1)")
        return 0
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("event")
    run.add_argument("base")
    run.add_argument("head")
    run.add_argument("--mode", choices=sorted(MODES), default="deep")
    hook = sub.add_parser("hook")
    hook.add_argument("name", choices=["post-commit", "pre-push"])
    hook.add_argument("arg", nargs="?", help="post-commit: commit SHA; pre-push: remote name")
    args = parser.parse_args(argv)

    os.chdir(git("rev-parse", "--show-toplevel").strip())
    try:
        if args.cmd == "run":
            summary = run_review(args.event, args.base, args.head, args.mode)
            if summary and args.mode == "deep":
                apply_task_verdicts(summary)
            return 0 if summary else 2
        if args.name == "post-commit":
            return hook_post_commit(args.arg)
        return hook_pre_push(args.arg or "origin")
    except Exception as exc:  # noqa: BLE001 - never break a commit or push because of the reviewer itself
        log(f"review: error ({type(exc).__name__}): {exc}")
        if os.environ.get("REVIEW_DEBUG") == "1":
            import traceback
            traceback.print_exc()
        return 0 if args.cmd == "hook" else 2


if __name__ == "__main__":
    sys.exit(main())
