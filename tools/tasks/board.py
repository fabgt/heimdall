#!/usr/bin/env python3
"""Kanban view of the task board, generated from docs/tasks/T-*.md. No model tokens for layout.

Writes:
  docs/tasks/BOARD.md     committed; GitHub renders it. Never edit it by hand.
  .kanban/board.html      local only (gitignored); open it in a browser.

The status summary at the top of BOARD.md comes from docs/tasks/status.md, which the team-leader
agent writes. Everything else is derived from the task files and git history.

Usage:
  python tools/tasks/board.py            # regenerate both views
  python tools/tasks/board.py --check    # exit 1 if a task changed since BOARD.md was generated
                                         # (the date and stale ages alone don't count)
  python tools/tasks/board.py --no-html  # Markdown only

Columns: Planned (open, waiting on dependencies), Ready (open, dependencies done), In progress,
Review, Blocked (blocked or needs-human), Done (most recent first). Cancelled tasks are left out.
A task in progress or review that hasn't changed for STALE_DAYS is flagged. Stdlib only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tasks  # noqa: E402

COLUMNS = ("Planned", "Ready", "In progress", "Review", "Blocked", "Done")
STALE_DAYS = 3
DONE_SHOWN = 10


def column(t: tasks.Task, by_id: dict) -> str | None:
    s = t["status"]
    if s == "open":
        return "Ready" if tasks.ready(t, by_id) else "Planned"
    return {"in-progress": "In progress", "review": "Review", "blocked": "Blocked",
            "needs-human": "Blocked", "done": "Done"}.get(s)


def git_dates(root: Path, today: dt.date) -> dict[str, dt.date]:
    """Last change date of every task file, from two git calls for the whole folder (not two per task).

    Files with uncommitted changes count as changed today. Missing from the result (no git, never
    committed): the caller treats them as changed today.
    """
    rel_dir = tasks.tasks_dir(root).relative_to(root).as_posix()
    run = lambda *args: subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,  # noqa: E731
                                       timeout=30).stdout
    dates: dict[str, dt.date] = {}
    try:
        current = None
        for line in run("log", "--format=@%cs", "--name-only", "--", rel_dir).splitlines():
            if line.startswith("@"):
                current = dt.date.fromisoformat(line[1:])
            elif line.strip() and current and line not in dates:
                dates[line.strip()] = current  # log is newest first: keep the first date seen
        for line in run("status", "--porcelain", "--", rel_dir).splitlines():
            path = line[3:].strip().strip('"')
            if path:
                dates[path.split(" -> ")[-1]] = today
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    return dates


def collect(root: Path, today: dt.date) -> dict:
    all_tasks = tasks.load_all(root)
    by_id = {t["id"]: t for t in all_tasks}
    dates = git_dates(root, today)
    cols: dict[str, list] = {c: [] for c in COLUMNS}
    attention = []
    for t in all_tasks:
        c = column(t, by_id)
        if c is None:
            continue
        changed = dates.get(t.path.relative_to(root).as_posix(), today)
        age = (today - changed).days
        stale = c in ("In progress", "Review") and age >= STALE_DAYS
        cols[c].append({"task": t, "changed": changed, "age": age, "stale": stale})
        if stale:
            attention.append(f"{t['id']} has been {t['status']} for {age} days without a change ({t['owner']}).")
        if t["status"] == "needs-human":
            attention.append(f"{t['id']} needs a human decision: {t['title']}.")
        if t["status"] == "blocked":
            attention.append(f"{t['id']} is blocked: {t['title']}.")
    order = {p: i for i, p in enumerate(tasks.PRIORITIES)}
    for c in COLUMNS:
        if c == "Done":
            cols[c].sort(key=lambda x: (x["changed"], x["task"]["id"]), reverse=True)
        else:
            cols[c].sort(key=lambda x: (order.get(x["task"]["priority"], 9), x["task"]["id"]))
    attention += [f"warning: {w}" for w in tasks.stalled(root)]
    attention += [f"error: {e}" for e in tasks.validate(root)]
    return {"columns": cols, "attention": attention, "total": len(all_tasks)}


def status_text(root: Path) -> str:
    p = tasks.tasks_dir(root) / "status.md"
    return p.read_text(encoding="utf-8").strip() if p.is_file() else "_No status summary yet (team-leader writes docs/tasks/status.md)._"


# --------------------------------------------------------------------------- Markdown

def md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def md_card(x: dict) -> str:
    t = x["task"]
    bits = [f"[**{t['id']}**]({t.path.name}) {md_escape(t['priority'])}", md_escape(t["title"]),
            f"_{md_escape(t['owner'])}_ → {md_escape(t['verify'])}"]
    if t["milestone"]:
        bits.append(md_escape(t["milestone"]))
    if t["depends"]:
        bits.append(f"after {md_escape(t['depends'])}")
    if t["status"] == "needs-human":
        bits.append("**needs human**")
    if x["stale"]:
        bits.append(f"**stale {x['age']} d**")
    return "<br>".join(bits)


def render_md(root: Path, data: dict, today: dt.date) -> str:
    cols = data["columns"]
    shown = {c: cols[c][:DONE_SHOWN] if c == "Done" else cols[c] for c in COLUMNS}
    lines = [
        "# Task board",
        "",
        f"> Generated by `python tools/tasks/board.py` on {today.isoformat()} from the task files. Don't edit it: "
        "change tasks with `tools/tasks/tasks.py`, and the summary in [status.md](status.md).",
        "",
        "## Status",
        "",
        status_text(root),
        "",
        "## Overview",
        "",
        "| " + " | ".join(COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
        "| " + " | ".join(str(len(cols[c])) for c in COLUMNS) + " |",
        "",
        "## Board",
        "",
        "| " + " | ".join(COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
        "| " + " | ".join("<br><br>".join(md_card(x) for x in shown[c]) or "–" for c in COLUMNS) + " |",
        "",
    ]
    if len(cols["Done"]) > DONE_SHOWN:
        lines += [f"_Done shows the {DONE_SHOWN} most recent of {len(cols['Done'])}._", ""]
    lines += ["## Needs attention", "", *([f"- {md_escape(a)}" for a in data["attention"]] or ["Nothing."]), ""]
    return "\n".join(lines)


# ------------------------------------------------------------------------------- HTML

CSS = """
:root{--bg:#f6f7f9;--col:#eceef2;--card:#fff;--ink:#1d2433;--muted:#5b6476;--p1:#c62828;--p2:#ef8f00;--p3:#2e7d32;--warn:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#14171c;--col:#1d2128;--card:#262b33;--ink:#e6e9ef;--muted:#9aa3b2}}
body{margin:0;padding:16px;background:var(--bg);color:var(--ink);font:14px/1.4 system-ui,sans-serif}
h1{font-size:20px;margin:0 0 4px}.meta{color:var(--muted);margin-bottom:16px}
.status{background:var(--card);border-radius:8px;padding:12px 16px;margin-bottom:16px;white-space:pre-wrap}
.board{display:grid;grid-template-columns:repeat(6,minmax(180px,1fr));gap:12px;overflow-x:auto}
.col{background:var(--col);border-radius:8px;padding:8px;min-height:120px}
.col h2{font-size:13px;text-transform:uppercase;letter-spacing:.04em;margin:4px 4px 8px;color:var(--muted)}
.card{background:var(--card);border-radius:6px;padding:8px;margin-bottom:8px;border-left:4px solid var(--p2)}
.card.P1{border-color:var(--p1)}.card.P3{border-color:var(--p3)}.card.stale{outline:2px solid var(--warn)}
.id{font-weight:600}.who{color:var(--muted);font-size:12px;margin-top:4px}.flag{color:var(--warn);font-weight:600;font-size:12px}
.attention{margin-top:16px}.attention li{margin:2px 0}
"""


def html_card(x: dict) -> str:
    t = x["task"]
    e = html.escape
    flags = []
    if t["status"] == "needs-human":
        flags.append("needs human")
    if x["stale"]:
        flags.append(f"stale {x['age']} d")
    extra = " · ".join(filter(None, [t["milestone"], f"after {t['depends']}" if t["depends"] else ""]))
    return (f"<div class=\"card {e(t['priority'])}{' stale' if x['stale'] else ''}\">"
            f"<div><span class=\"id\">{e(t['id'])}</span> {e(t['priority'])} {e(t['title'])}</div>"
            f"<div class=\"who\">{e(t['owner'])} → {e(t['verify'])}{' · ' + e(extra) if extra else ''}</div>"
            + (f"<div class=\"flag\">{e(', '.join(flags))}</div>" if flags else "") + "</div>")


def render_html(root: Path, data: dict, today: dt.date) -> str:
    cols = data["columns"]
    e = html.escape
    board = "".join(
        f"<section class=\"col\"><h2>{e(c)} ({len(cols[c])})</h2>"
        + "".join(html_card(x) for x in (cols[c][:DONE_SHOWN] if c == "Done" else cols[c])) + "</section>"
        for c in COLUMNS)
    attention = "".join(f"<li>{e(a)}</li>" for a in data["attention"]) or "<li>Nothing.</li>"
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>Heimdall task board</title>"
            f"<style>{CSS}</style></head><body><h1>Heimdall task board</h1>"
            f"<div class=\"meta\">Generated {e(today.isoformat())} from docs/tasks · {data['total']} tasks</div>"
            f"<div class=\"status\">{e(status_text(root))}</div><div class=\"board\">{board}</div>"
            f"<div class=\"attention\"><h2>Needs attention</h2><ul>{attention}</ul></div></body></html>")


# ------------------------------------------------------------------------------- main

def calendar_free(md: str) -> str:
    """BOARD.md without what changes only because days pass: the date stamp and stale ages."""
    md = re.sub(r"(Generated by `python tools/tasks/board.py` on )\d{4}-\d{2}-\d{2}", r"\1DATE", md)
    md = re.sub(r"<br>\*\*stale \d+ d\*\*", "", md)
    # Stale lines and the "Nothing." that stands in for an empty attention list both depend on the date.
    return "\n".join(line for line in md.splitlines()
                     if not re.match(r"- T-\d{4} has been \S+ for \d+ days without a change", line)
                     and line != "Nothing.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
    ap.add_argument("--root", type=Path, default=tasks.ROOT)
    ap.add_argument("--check", action="store_true", help="exit 1 if docs/tasks/BOARD.md is out of date")
    ap.add_argument("--no-html", action="store_true", help="don't write .kanban/board.html")
    ap.add_argument("--today", type=dt.date.fromisoformat, default=None, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    root = a.root.resolve()
    today = a.today or dt.date.today()
    data = collect(root, today)
    md = render_md(root, data, today)
    target = tasks.tasks_dir(root) / "BOARD.md"
    if a.check:
        current = target.read_text(encoding="utf-8") if target.is_file() else ""
        if calendar_free(current) != calendar_free(md):
            print("BOARD.md is out of date: run python tools/tasks/board.py")
            return 1
        print("BOARD.md is up to date")
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(md.encode("utf-8"))
    print(target.relative_to(root).as_posix())
    if not a.no_html:
        out = root / ".kanban" / "board.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(render_html(root, data, today).encode("utf-8"))
        print(out.relative_to(root).as_posix())
    counts = ", ".join(f"{c} {len(data['columns'][c])}" for c in COLUMNS)
    print(f"{counts}; {len(data['attention'])} need attention")
    return 0


if __name__ == "__main__":
    sys.exit(main())
