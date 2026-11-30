#!/usr/bin/env python3
"""Task board for Heimdall agents: one Markdown file per task in docs/tasks/.

Agents can't call each other. They hand work over through task files, and a human or the
main session dispatches them ("run the next task for senior-developer"). This script does the
mechanical part, so no model tokens are spent on numbering, listing or status changes.

Usage:
  python tools/tasks/tasks.py new --owner senior-developer --from system-architect \
      --title "Implement sensor-ingest MQTT endpoint" [--priority P1] [--brief PATH] \
      [--depends T-0001,T-0002] [--verify senior-tester] [--milestone M3] [--requirements TWN-RT-01]
  python tools/tasks/tasks.py list [--owner NAME] [--status STATUS] [--all]
  python tools/tasks/tasks.py next NAME        # the task NAME should work on now
  python tools/tasks/tasks.py set T-0003 --status review [--owner NAME] [--priority P1] [--depends ...]
  python tools/tasks/tasks.py note T-0003 --section result --text "Added X; tests pass"
  python tools/tasks/tasks.py check            # validate every task file (exit 1 on errors)

Agents can't edit task files with the file tools (.claude/settings.json denies Edit on docs/tasks/T-*.md): they
write the body with `new --context/--criteria/--notes` and `note`, and the header with `set`.

Status flow: open -> in-progress -> review -> done. A task leaves review only through its verifier or
a human (--as), to done or back to open. No agent closes its own work: every task has a
verifier (senior-tester, code-reviewer or human; by default chosen from the owner), and only the
verifier or a human can set done, from review:
  python tools/tasks/tasks.py set T-0003 --status done --as senior-tester
Tasks verified by code-reviewer are closed (or sent back) by the pre-push review in
.githooks/review.py, from commits that mention the task ID. A human may close any task without
review with --as human --force. Changing an existing verifier needs --force; for a task in review, or
escalated from it, only a human can (--as human --force). Anyone may escalate a task in review to
blocked or needs-human; it is then marked `escalated: review` and returns only to review unless its
verifier or a human decides otherwise.
Also: blocked (waiting on something outside the board), needs-human, cancelled. Tasks that depend
on a cancelled task stay open but never become ready; `check` and `next` warn about them so
someone re-plans them. Dependency cycles are refused by `set` and reported as errors by `check`.
Stdlib only.
"""

from __future__ import annotations

import argparse
import os
import random
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = os.name == "nt"  # replace() on an open file fails only there: retry
OWNERS = ("system-architect", "test-architect", "infra-architect", "ci-engineer", "senior-developer",
          "senior-tester", "human")
VERIFIERS = ("senior-tester", "code-reviewer", "human")
DEFAULT_VERIFIER = {  # who checks the work when --verify isn't given; never the owner
    "senior-developer": "senior-tester",
    "senior-tester": "code-reviewer",
    "infra-architect": "code-reviewer",
    "system-architect": "code-reviewer",
    "test-architect": "code-reviewer",
    "ci-engineer": "code-reviewer",
    "human": "human",
}
STATUSES = ("open", "in-progress", "review", "done", "blocked", "needs-human", "cancelled")
CLOSED = ("done", "cancelled")
PRIORITIES = ("P1", "P2", "P3")
FIELDS = ("id", "title", "owner", "status", "priority", "from", "verify", "milestone",
          "requirements", "brief", "depends")
TASK_FILE = re.compile(r"^T-(\d{4})-[a-z0-9-]+\.md$")

BODY = """
## Context

<Why this task exists. Link the brief, ADR or failing test. Keep it short: the owner reads the linked files.>

## Acceptance criteria

- [ ] <Observable, testable result, with requirement IDs (e.g. "p95 latency <= 500 ms at M3 load, TWN-RT-01")>

## Notes

<Constraints, hints, things not to do.>

## Result

<Filled in by the owner when done: what changed (files, commits), how it was verified, follow-up tasks created.>
"""
SECTIONS = {"context": "Context", "criteria": "Acceptance criteria", "notes": "Notes", "result": "Result"}


def template_text(section: str) -> str:
    m = re.search(rf"^## {re.escape(SECTIONS[section])}[ \t]*\n(.*?)(?=^## |\Z)", BODY, re.S | re.M)
    return m.group(1).strip() if m else ""


def criteria_lines(text: str) -> str:
    """One checkbox per criterion: skip blank lines, keep checkboxes and indented sub-lines as they are."""
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        out.append(line if line.startswith(("- [", " ", "\t")) else f"- [ ] {line}")
    return "\n".join(out)


def add_to_section(body: str, section: str, text: str) -> str:
    """Append `text` to a body section, replacing the template placeholder the first time."""
    heading = f"## {SECTIONS[section]}"
    m = re.search(rf"^{re.escape(heading)}[ \t]*\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    if not m:
        return body.rstrip("\n") + f"\n\n{heading}\n\n{text.strip()}\n"
    current = m.group(1).strip()
    content = text.strip() if current in ("", template_text(section)) else f"{current}\n{text.strip()}"
    trailer = "\n" if m.end() < len(body) else ""
    return body[:m.start(1)] + f"\n{content}\n{trailer}" + body[m.end():]


def body_text(text: str, what: str) -> str:
    """Body text may span lines, but must not start a new section or close the header."""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise SystemExit(f"error: {what} is empty")
    if re.search(r"^(## |---\s*$)", text, re.M):
        raise SystemExit(f"error: {what} must not contain '## ' headings or '---' lines")
    return text


@dataclass
class Task:
    path: Path
    meta: dict[str, str] = field(default_factory=dict)
    body: str = ""
    bad_encoding: bool = False  # read leniently; writing it back would lose the original bytes

    def __getitem__(self, key: str) -> str:
        return self.meta.get(key, "")

    @property
    def deps(self) -> list[str]:
        return [d.strip() for d in self["depends"].split(",") if d.strip()]


# ------------------------------------------------------------------------------ files

def tasks_dir(root: Path) -> Path:
    return root / "docs" / "tasks"


def slug(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return s[:50].rstrip("-") or "task"


def parse(path: Path) -> Task:
    raw = path.read_bytes()
    try:
        raw.decode("utf-8")
        bad = False
    except UnicodeDecodeError:
        bad = True
    text = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not m:
        return Task(path, {}, text, bad)
    meta = {}
    for line in m.group(1).split("\n"):  # only \n ends a header line (see clean())
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return Task(path, meta, m.group(2), bad)


def render(task: Task) -> bytes:
    keys = [*FIELDS, *(k for k in task.meta if k not in FIELDS)]  # keep header keys a human added
    head = "\n".join(f"{k}: {task.meta.get(k, '')}" for k in keys)
    return f"---\n{head}\n---\n{task.body}".encode("utf-8")


def dump(task: Task) -> None:
    """Atomic rewrite: readers never see a half-written file."""
    if task.bad_encoding:
        raise SystemExit(f"error: {task.path.name} is not valid UTF-8; re-save it as UTF-8 before changing it")
    tmp = task.path.with_name(f".{task.path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(render(task))
        for attempt in range(20):  # Windows: replace fails while another process has the file open
            try:
                os.replace(tmp, task.path)
                break
            except PermissionError as e:
                if not WINDOWS or attempt == 19:
                    hint = "; another process may have it open, try again" if WINDOWS else ""
                    raise SystemExit(f"error: can't write {task.path.name} ({e}){hint}")
                time.sleep(0.05)
    finally:
        tmp.unlink(missing_ok=True)


def load_all(root: Path) -> list[Task]:
    d = tasks_dir(root)
    if not d.is_dir():
        return []
    return [parse(p) for p in sorted(d.iterdir()) if TASK_FILE.match(p.name)]


def find(root: Path, task_id: str) -> Task:
    matches = [t for t in load_all(root) if t["id"] == task_id]
    if len(matches) > 1:
        raise SystemExit(f"error: {task_id} is ambiguous: " + ", ".join(t.path.name for t in matches))
    if not matches:
        raise SystemExit(f"error: no task {task_id}")
    return matches[0]


def clean(text: str, what: str) -> str:
    """Header values are single lines: reject control characters and every Unicode line break."""
    if any(ord(c) < 32 for c in text) or "".join(text.splitlines()) != text:
        raise SystemExit(f"error: {what} must be a single line without control characters")
    return text.strip()


def reaches(by_id: dict[str, Task], start: str, target: str, override: dict[str, list[str]] | None = None) -> bool:
    """True if `target` can be reached from `start` by following dependencies."""
    deps = lambda i: (override or {}).get(i, by_id[i].deps if i in by_id else [])  # noqa: E731
    seen, stack = set(), list(deps(start))
    while stack:
        i = stack.pop()
        if i == target:
            return True
        if i not in seen:
            seen.add(i)
            stack.extend(deps(i))
    return False


# ---------------------------------------------------------------------------- commands

def cmd_new(root: Path, a: argparse.Namespace) -> int:
    for name, value, allowed in (("owner", a.owner, OWNERS), ("from", a.source, OWNERS),
                                 ("priority", a.priority, PRIORITIES)):
        if value not in allowed:
            raise SystemExit(f"error: --{name} must be one of {', '.join(allowed)}")
    verify = a.verify or DEFAULT_VERIFIER[a.owner]
    if verify not in VERIFIERS:
        raise SystemExit(f"error: --verify must be one of {', '.join(VERIFIERS)}")
    if verify == a.owner and a.owner != "human":
        raise SystemExit(f"error: {a.owner} can't verify its own task; pick another --verify")
    title = clean(a.title, "--title")
    if not title:
        raise SystemExit("error: --title is empty")
    for name in ("milestone", "requirements", "brief", "depends"):
        clean(getattr(a, name) or "", f"--{name}")
    existing = load_all(root)
    known = {t["id"] for t in existing}
    deps = [d.strip() for d in (a.depends or "").split(",") if d.strip()]
    missing = [d for d in deps if d not in known]
    if missing:
        raise SystemExit(f"error: unknown dependencies: {', '.join(missing)}")
    d = tasks_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    meta = {"title": title, "owner": a.owner, "status": "open", "priority": a.priority, "from": a.source,
            "verify": verify, "milestone": (a.milestone or "").strip(),
            "requirements": (a.requirements or "").strip(), "brief": (a.brief or "").strip(),
            "depends": ", ".join(deps)}
    body = BODY
    if a.context:
        body = add_to_section(body, "context", body_text(a.context, "--context"))
    if a.criteria:
        items = [criteria_lines(body_text(c, "--criteria")) for c in a.criteria]
        body = add_to_section(body, "criteria", "\n".join(items))
    if a.notes:
        body = add_to_section(body, "notes", body_text(a.notes, "--notes"))

    def numbers() -> list[int]:
        return [int(m.group(1)) for p in d.iterdir() if (m := TASK_FILE.match(p.name))]

    for attempt in range(100):  # parallel `new` calls: claim the number atomically, retry on a clash
        if attempt:
            time.sleep(random.uniform(0.01, 0.05))
        number = max(numbers(), default=0) + 1
        task_id = f"T-{number:04d}"
        task = Task(d / f"{task_id}-{slug(title)}.md", {"id": task_id, **meta}, body)
        try:
            with open(task.path, "xb") as fh:
                fh.write(render(task))
        except FileExistsError:
            continue
        if numbers().count(number) > 1:  # another title took the same number at the same time
            task.path.unlink()
            continue
        print(task.path.relative_to(root).as_posix())
        return 0
    raise SystemExit("error: could not allocate a task number")


def row(t: Task) -> str:
    extra = f" (verify: {t['verify']})" if t["verify"] else ""
    deps = f" after {t['depends']}" if t["depends"] else ""
    title = t["title"].replace("|", "\\|")
    return (f"| {t['id']} | {t['priority']} | {t['status']} | {t['owner']}{extra} | {title}{deps} "
            f"| {t.path.name} |")


def cmd_list(root: Path, a: argparse.Namespace) -> int:
    tasks = [t for t in load_all(root)
             if (a.all or a.status or t["status"] not in CLOSED)
             and (not a.owner or a.owner in (t["owner"], t["verify"]))
             and (not a.status or t["status"] == a.status)]
    if not tasks:
        print("No matching tasks.")
        return 0
    tasks.sort(key=lambda t: (t["priority"], t["id"]))
    print("| ID | Prio | Status | Owner | Title | File |\n|---|---|---|---|---|---|")
    print("\n".join(row(t) for t in tasks))
    return 0


def ready(t: Task, by_id: dict[str, Task]) -> bool:
    return all(by_id.get(d) is not None and by_id[d]["status"] == "done" for d in t.deps)


def pick_next(root: Path, owner: str) -> Task | None:
    """In-progress first (finish what you started), then reviews to verify, then open tasks."""
    tasks = load_all(root)
    by_id = {t["id"]: t for t in tasks}
    order = lambda t: (t["priority"], t["id"])  # noqa: E731
    groups = (
        [t for t in tasks if t["owner"] == owner and t["status"] == "in-progress"],
        [t for t in tasks if t["verify"] == owner and t["status"] == "review"],
        [t for t in tasks if t["owner"] == owner and t["status"] == "open" and ready(t, by_id)],
    )
    for group in groups:
        if group:
            return sorted(group, key=order)[0]
    return None


def stalled(root: Path, owner: str | None = None) -> list[str]:
    """Warnings: open tasks that can never become ready because a dependency was cancelled."""
    tasks = load_all(root)
    by_id = {t["id"]: t for t in tasks}
    return [f"{t.path.name}: depends on cancelled {d}; re-plan it (change depends or cancel it)"
            for t in tasks if t["status"] not in CLOSED and (owner is None or t["owner"] == owner)
            for d in t.deps if d in by_id and by_id[d]["status"] == "cancelled"]


def cmd_next(root: Path, a: argparse.Namespace) -> int:
    t = pick_next(root, a.owner)
    if t is None:
        print(f"No task ready for {a.owner}.")
    else:
        action = "verify" if t["status"] == "review" and t["verify"] == a.owner else "work on"
        print(f"{a.owner} should {action} {t['id']} ({t['status']}, {t['priority']}): {t['title']}")
        print(t.path.relative_to(root).as_posix())
    for line in stalled(root, a.owner):
        print(f"warning: {line}")
    return 0


def cmd_set(root: Path, a: argparse.Namespace) -> int:
    t = find(root, a.id)
    old_status, old_verify = t["status"], t["verify"]
    from_review = old_status == "review" or t["escalated"] == "review"  # in review, or escalated out of it
    if a.verify is not None:
        if old_verify and a.verify != old_verify and not a.force:  # no quiet swap to an easier verifier
            raise SystemExit(f"error: {a.id} is verified by {old_verify}; changing the verifier needs --force")
        if old_verify and a.verify != old_verify and from_review and a.who != "human":
            raise SystemExit(f"error: {a.id} is waiting for {old_verify}'s review: only a human can change its "
                             "verifier (--as human --force)")
        t.meta["verify"] = a.verify
    if a.owner:
        t.meta["owner"] = a.owner
    if t["verify"] == t["owner"] and t["owner"] != "human":
        raise SystemExit(f"error: {t['owner']} can't verify its own task")
    new_status = a.status or old_status
    checker = old_verify or t["verify"]  # the verifier before this call: swapping it in the same call doesn't help
    if new_status == "done" and old_status != "done":
        if a.who not in (checker, "human"):
            raise SystemExit(f"error: only the verifier ({checker}) or a human can close {a.id}: "
                             f"pass --as {checker} (owners set status review instead)")
        if old_status != "review" and not (a.who == "human" and a.force):
            raise SystemExit(f"error: {a.id} must be in review before done "
                             "(a human can skip that with --as human --force)")
    # Sending work back from review is the verifier's call; anyone may escalate it (blocked, needs-human).
    # A task escalated out of review (blocked / needs-human) is still the verifier's: it may only go back to
    # review, unless the verifier or a human decides otherwise. Without this, review -> blocked -> open would
    # send work back in two calls without the verifier.
    sends_back = (from_review and new_status in ("open", "in-progress", "cancelled")
                  or t["escalated"] == "review" and new_status == "done" and old_status != "review")
    if sends_back and a.who not in (checker, "human"):
        where = "in review" if old_status == "review" else f"{old_status}, escalated from review"
        raise SystemExit(f"error: {a.id} is {where}: only its verifier ({checker}) or a human can send it "
                         f"back (pass --as {checker}); others can escalate it or return it to review")
    if old_status == "review" and new_status in ("blocked", "needs-human"):
        t.meta["escalated"] = "review"
    elif new_status not in ("blocked", "needs-human"):
        t.meta.pop("escalated", None)  # back in review, or the verifier / a human decided
    leaving_review = sends_back or (old_status == "review" and new_status == "done")
    human_verifier_change = a.who == "human" and a.verify is not None and a.verify != old_verify and from_review
    if a.who and not leaving_review and not human_verifier_change and (new_status != "done" or old_status == "done"):
        print("warning: --as only matters when closing a task, sending it back from review, or changing the "
              "verifier of a task in review", file=sys.stderr)
    if a.force and a.verify is None and new_status != "done":
        print("warning: --force only applies to done or to changing the verifier", file=sys.stderr)
    t.meta["status"] = new_status
    if a.priority:
        t.meta["priority"] = a.priority
    for name in ("milestone", "requirements", "brief"):
        value = getattr(a, name)
        if value is not None:
            t.meta[name] = clean(value, f"--{name}")
    if a.depends is not None:
        deps = [d.strip() for d in clean(a.depends, "--depends").split(",") if d.strip()]
        by_id = {x["id"]: x for x in load_all(root)}
        bad = [d for d in deps if d not in by_id or d == t["id"]]
        if bad:
            raise SystemExit(f"error: invalid dependencies: {', '.join(bad)}")
        if reaches(by_id, t["id"], t["id"], override={t["id"]: deps}):
            raise SystemExit(f"error: --depends {', '.join(deps)} would create a dependency cycle")
        t.meta["depends"] = ", ".join(deps)
    dump(t)
    print(row(t))
    return 0


def review_outcome(root: Path, task_id: str, ok: bool, note: str) -> str | None:
    """Used by .githooks/review.py: close or send back a task that code-reviewer verifies."""
    t = find(root, task_id)
    if t["verify"] != "code-reviewer" or t["status"] != "review":
        return None
    t.meta["status"] = "done" if ok else "open"
    when = time.strftime("%Y-%m-%d")
    outcome = "closed" if ok else "sent back"
    note = " ".join("".join(c if c.isprintable() else " " for c in note).split())[:400]  # model text: one line
    t.body = t.body.rstrip("\n") + f"\n\n- {when}: {outcome} by {note}\n"
    dump(t)
    return f"{task_id} -> {t['status']}"


def validate(root: Path) -> list[str]:
    errors, tasks = [], load_all(root)
    ids = [t["id"] for t in tasks]
    for t in tasks:
        name = t.path.name
        if t.bad_encoding:
            errors.append(f"{name}: not valid UTF-8; re-save it as UTF-8")
        if not t.meta:
            errors.append(f"{name}: no front matter")
            continue
        m = TASK_FILE.match(name)
        if t["id"] != f"T-{m.group(1)}":
            errors.append(f"{name}: id {t['id']!r} doesn't match the file name")
        if not t["title"]:
            errors.append(f"{name}: empty title")
        for key, allowed in (("owner", OWNERS), ("from", OWNERS), ("status", STATUSES),
                             ("priority", PRIORITIES)):
            if t[key] not in allowed:
                errors.append(f"{name}: {key} {t[key]!r} not in {', '.join(allowed)}")
        if t["verify"] not in VERIFIERS:
            errors.append(f"{name}: verify {t['verify']!r} not in {', '.join(VERIFIERS)}")
        elif t["verify"] == t["owner"] and t["owner"] != "human":
            errors.append(f"{name}: {t['owner']} can't verify its own task")
        if "escalated" in t.meta:
            if t["escalated"] != "review":
                errors.append(f"{name}: escalated {t['escalated']!r} must be 'review'")
            elif t["status"] not in ("blocked", "needs-human"):
                errors.append(f"{name}: escalated from review but status is {t['status']!r}; "
                              "remove the escalated line or set blocked / needs-human")
        for d in t.deps:
            if d not in ids:
                errors.append(f"{name}: unknown dependency {d}")
            elif d == t["id"]:
                errors.append(f"{name}: depends on itself")
    by_id = {t["id"]: t for t in tasks if t["id"]}
    errors += [f"{t.path.name}: part of a dependency cycle" for t in tasks
               if t["id"] and t["id"] not in t.deps and reaches(by_id, t["id"], t["id"])]
    errors += [f"duplicate id {i}" for i in sorted({i for i in ids if i and ids.count(i) > 1})]
    return errors


def cmd_note(root: Path, a: argparse.Namespace) -> int:
    t = find(root, a.id)
    text = body_text(a.text, "--text")
    if a.section == "criteria":
        text = criteria_lines(text)
    t.body = add_to_section(t.body, a.section, text)
    dump(t)
    print(f"{a.id}: {SECTIONS[a.section]} updated")
    return 0


def cmd_check(root: Path, a: argparse.Namespace) -> int:
    errors, warnings = validate(root), stalled(root)
    print("\n".join([*errors, *(f"warning: {w}" for w in warnings)]) or f"OK: {len(load_all(root))} tasks")
    return 1 if errors else 0


# ------------------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    # allow_abbrev=False: `--a human` must not slip past the `--as*human` deny rule in .claude/settings.json
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
    ap.add_argument("--root", type=Path, default=ROOT)
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new", help="create a task", allow_abbrev=False)
    n.add_argument("--title", required=True)
    n.add_argument("--owner", required=True, help=", ".join(OWNERS))
    n.add_argument("--from", dest="source", required=True, help="who creates it")
    n.add_argument("--priority", default="P2", help="P1 | P2 | P3")
    n.add_argument("--verify", choices=VERIFIERS, help="who closes it (default: by owner, never the owner)")
    n.add_argument("--milestone")
    n.add_argument("--requirements", help="comma-separated IDs, e.g. TWN-RT-01,UPD-03")
    n.add_argument("--brief", help="path of the design brief or ADR")
    n.add_argument("--depends", help="comma-separated task IDs that must be done first")
    n.add_argument("--context", help="why the task exists; links to the brief, ADR or failing test")
    n.add_argument("--criteria", action="append", help="one acceptance criterion (repeat the option)")
    n.add_argument("--notes", help="constraints and hints")
    ls = sub.add_parser("list", help="list tasks (open ones by default)", allow_abbrev=False)
    ls.add_argument("--owner", choices=OWNERS)
    ls.add_argument("--status", choices=STATUSES)
    ls.add_argument("--all", action="store_true", help="include done and cancelled")
    nx = sub.add_parser("next", help="the task an agent should work on now", allow_abbrev=False)
    nx.add_argument("owner", choices=OWNERS)
    st = sub.add_parser("set", help="change status, owner, verifier, priority, links or dependencies", allow_abbrev=False)
    st.add_argument("id")
    st.add_argument("--status", choices=STATUSES)
    st.add_argument("--owner", choices=OWNERS)
    st.add_argument("--verify", choices=VERIFIERS, help="change the verifier (needs --force once set)")
    st.add_argument("--as", dest="who", choices=VERIFIERS, help="who sets the status (done: the verifier or human)")
    st.add_argument("--priority", choices=PRIORITIES)
    st.add_argument("--milestone")
    st.add_argument("--requirements")
    st.add_argument("--brief")
    st.add_argument("--depends", help="replaces the dependency list (comma-separated IDs)")
    st.add_argument("--force", action="store_true", help="human: done without review; anyone: change the verifier")
    nt = sub.add_parser("note", help="add text to a section of a task's body", allow_abbrev=False)
    nt.add_argument("id")
    nt.add_argument("--section", required=True, choices=sorted(SECTIONS))
    nt.add_argument("--text", required=True)
    sub.add_parser("check", help="validate all task files", allow_abbrev=False)
    a = ap.parse_args(argv)
    root = a.root.resolve()
    commands = {"new": cmd_new, "list": cmd_list, "next": cmd_next, "set": cmd_set, "note": cmd_note,
                "check": cmd_check}
    return commands[a.cmd](root, a)


if __name__ == "__main__":
    sys.exit(main())
