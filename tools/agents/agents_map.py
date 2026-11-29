#!/usr/bin/env python3
"""Map of Heimdall's agents: who they are, what they take on, and who they interact with.

Source:   agentic-factory/agents-map.json   (maintained by the team-leader agent)
Output:   agentic-factory/agents-map.svg    (generated; never edit by hand)
Agents:   .claude/agents/*.md                (name and model are read from the frontmatter)

Usage:
  python tools/agents/agents_map.py           # validate the JSON and write the SVG
  python tools/agents/agents_map.py --init    # create the JSON skeleton from the agent files, if missing
  python tools/agents/agents_map.py --check   # exit 1 if the JSON is invalid or the SVG is out of date

JSON shape:
  {"nodes": {"<agent name or 'human'>": {"group": "<one of GROUPS>", "role": "<one sentence>",
                                         "takes": ["<kind of task>", ...]}},
   "edges": [{"from": "<node>", "to": "<node>", "label": "<what flows>",
              "kind": "task | verdict | flow | coordination"}]}     (kind defaults to task)

Every agent file needs a node, and every node except "human" needs an agent file. Layout is
automatic: one row per group, in GROUPS order. Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[2]
MAP_JSON = Path("agentic-factory/agents-map.json")
MAP_SVG = Path("agentic-factory/agents-map.svg")
AGENTS_DIR = Path(".claude/agents")
GROUPS = ("people", "coordination", "design", "build", "review")
GROUP_LABELS = {"people": "People", "coordination": "Coordination", "design": "Design and planning",
                "build": "Build and test", "review": "Automatic review (git hooks)"}
GROUP_COLORS = {"people": "#fff4d6", "coordination": "#e8f0ff", "design": "#eaf7ee", "build": "#fdecef",
                "review": "#f1ecfb"}
MODEL_COLORS = {"opus": "#7a4fd1", "sonnet": "#2f6fdb", "haiku": "#2e8b57", "fable": "#c2410c", "": "#6b7280"}
# Edge kinds: (colour, dash pattern, width, legend text). Coordination is drawn light so the work flow stands out.
EDGE_KINDS = {
    "task": ("#374151", "", 1.7, "task / brief hand-off"),
    "verdict": ("#7a4fd1", "", 1.7, "review verdict (closes or sends back)"),
    "flow": ("#0f766e", "", 1.7, "git-hook flow"),
    "coordination": ("#94a3b8", "6 4", 1.2, "coordination (goals, priorities, status)"),
}

BOX_W, BOX_H, GAP_X, ROW_GAP, MARGIN, HEADER = 300, 168, 110, 170, 40, 70
WRAP = 44           # characters per text line inside a box
MAX_TAKES = 4


# ----------------------------------------------------------------------------- inputs

def agents(root: Path) -> dict[str, dict]:
    """name -> {"model": ..., "description": ...} from .claude/agents/*.md frontmatter."""
    found = {}
    for p in sorted((root / AGENTS_DIR).glob("*.md")):
        text = p.read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---", text, re.S)
        if not m:
            continue
        head = m.group(1)
        name = re.search(r"^name:\s*(\S+)", head, re.M)
        model = re.search(r"^model:\s*(\S+)", head, re.M)
        desc = re.search(r"^description:\s*>-?\s*\n((?:[ \t]+.*\n?)+)", head + "\n", re.M)
        found[name.group(1) if name else p.stem] = {
            "model": model.group(1) if model else "",
            "description": " ".join(desc.group(1).split()) if desc else "",
        }
    return found


def first_sentence(text: str) -> str:
    m = re.match(r"(.+?\.)(\s|$)", text)
    return (m.group(1) if m else text)[:200]


def skeleton(root: Path) -> dict:
    nodes = {"human": {"group": "people", "role": "Decides scope, accepts ADRs, answers escalations.",
                       "takes": ["needs-human decisions"]}}
    for name, info in agents(root).items():
        nodes[name] = {"group": "design", "role": first_sentence(info["description"]), "takes": []}
    return {"nodes": nodes, "edges": []}


def validate(root: Path, data: dict) -> list[str]:
    errors = []
    known = agents(root)
    nodes = data.get("nodes") if isinstance(data, dict) else None
    if not isinstance(nodes, dict) or not nodes:
        return ["'nodes' must be a non-empty object"]
    for name in known:
        if name not in nodes:
            errors.append(f"agent {name} has no node in {MAP_JSON.as_posix()}")
    for name, n in nodes.items():
        if name != "human" and name not in known:
            errors.append(f"node {name} has no agent file in {AGENTS_DIR.as_posix()}/")
        if not isinstance(n, dict):
            errors.append(f"node {name} must be an object")
            continue
        if n.get("group") not in GROUPS:
            errors.append(f"node {name}: group {n.get('group')!r} not in {', '.join(GROUPS)}")
        if not isinstance(n.get("role"), str) or not n["role"].strip():
            errors.append(f"node {name}: role is empty")
        if not isinstance(n.get("takes", []), list) or not all(isinstance(x, str) for x in n.get("takes", [])):
            errors.append(f"node {name}: takes must be a list of strings")
    seen = set()
    for i, e in enumerate(data.get("edges", [])):
        if not isinstance(e, dict):
            errors.append(f"edge {i} must be an object")
            continue
        for end in ("from", "to"):
            if e.get(end) not in nodes:
                errors.append(f"edge {i}: {end} {e.get(end)!r} is not a node")
        if e.get("from") == e.get("to"):
            errors.append(f"edge {i}: from and to are the same node")
        if not isinstance(e.get("label"), str) or not e["label"].strip():
            errors.append(f"edge {i}: label is empty")
        if e.get("kind", "task") not in EDGE_KINDS:
            errors.append(f"edge {i}: kind {e.get('kind')!r} not in {', '.join(EDGE_KINDS)}")
        key = (e.get("from"), e.get("to"))
        if key in seen:
            errors.append(f"edge {i}: duplicate edge {key[0]} -> {key[1]} (merge the labels)")
        seen.add(key)
    return errors


# ----------------------------------------------------------------------------- layout

def wrap(text: str, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return lines + ([line] if line else [])


def layout(data: dict) -> tuple[dict[str, tuple[float, float]], int, int, dict[str, float]]:
    rows = [[n for n in data["nodes"] if data["nodes"][n]["group"] == g] for g in GROUPS]
    rows = [(g, r) for g, r in zip(GROUPS, rows) if r]
    widest = max(len(r) for _, r in rows)
    width = MARGIN * 2 + 160 + widest * BOX_W + (widest - 1) * GAP_X
    pos, row_y = {}, {}
    for i, (group, names) in enumerate(rows):
        y = HEADER + MARGIN + i * (BOX_H + ROW_GAP)
        row_y[group] = y
        row_w = len(names) * BOX_W + (len(names) - 1) * GAP_X
        x0 = 160 + MARGIN + (width - 160 - 2 * MARGIN - row_w) / 2
        for j, name in enumerate(names):
            pos[name] = (x0 + j * (BOX_W + GAP_X), y)
    height = HEADER + MARGIN * 2 + len(rows) * BOX_H + (len(rows) - 1) * ROW_GAP + 90
    return pos, int(width), int(height), row_y


def border_point(cx: float, cy: float, tx: float, ty: float) -> tuple[float, float]:
    """Where the line from a box centre toward (tx, ty) leaves the box."""
    dx, dy = tx - cx, ty - cy
    if dx == 0 and dy == 0:
        return cx, cy
    sx = (BOX_W / 2 + 6) / abs(dx) if dx else math.inf
    sy = (BOX_H / 2 + 6) / abs(dy) if dy else math.inf
    s = min(sx, sy)
    return cx + dx * s, cy + dy * s


def label_rect(x: float, y: float, label: str) -> tuple[float, float, float, float]:
    w = 7 * len(label) + 12
    return x - w / 2, y - 11, w, 18


def overlaps(a: tuple, b: tuple, pad: float = 4) -> bool:
    return a[0] < b[0] + b[2] + pad and b[0] < a[0] + a[2] + pad and a[1] < b[1] + b[3] + pad and b[1] < a[1] + a[3] + pad


def place_label(s: tuple, m: tuple, t: tuple, label: str, pos: dict, placed: list) -> tuple[float, float, str]:
    """Put the label on the curve where it covers no box and no other label (fewest overlaps otherwise)."""
    boxes = [(x, y, BOX_W, BOX_H) for x, y in pos.values()]
    others = [label_rect(lx, ly, text) for lx, ly, text in placed]
    best = None
    for k in sorted((i / 100 for i in range(4, 97, 2)), key=lambda v: abs(v - 0.5)):  # middle first
        x = (1 - k) ** 2 * s[0] + 2 * (1 - k) * k * m[0] + k ** 2 * t[0]
        y = (1 - k) ** 2 * s[1] + 2 * (1 - k) * k * m[1] + k ** 2 * t[1]
        r = label_rect(x, y, label)
        cost = 3 * sum(overlaps(r, b) for b in boxes) + sum(overlaps(r, o) for o in others)
        if best is None or cost < best[0]:
            best = (cost, x, y)
        if cost == 0:
            break
    return best[1], best[2], label


# ----------------------------------------------------------------------------- render

def render(root: Path, data: dict) -> str:
    known = agents(root)
    pos, width, height, row_y = layout(data)
    centre = {n: (x + BOX_W / 2, y + BOX_H / 2) for n, (x, y) in pos.items()}
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Segoe UI, Helvetica, Arial, sans-serif">',
        "<title>Heimdall agents map</title>",
        "<defs>" + "".join(
            f'<marker id="arrow-{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" '
            f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>'
            for k, (c, _, _, _) in EDGE_KINDS.items()) + "</defs>",
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{MARGIN}" y="{MARGIN + 6}" font-size="24" font-weight="700" fill="#111827">'
        "Heimdall agents: roles, tasks and interactions</text>",
        f'<text x="{MARGIN}" y="{MARGIN + 30}" font-size="13" fill="#4b5563">Arrows show what one agent hands '
        "to another (tasks, briefs, verdicts). Generated by tools/agents/agents_map.py from "
        "agentic-factory/agents-map.json.</text>",
    ]
    # group bands
    for group, y in row_y.items():
        out.append(f'<rect x="{MARGIN / 2}" y="{y - 24}" width="{width - MARGIN}" height="{BOX_H + 48}" rx="14" '
                   f'fill="{GROUP_COLORS[group]}" opacity="0.55"/>')
        out.append(f'<text x="{MARGIN}" y="{y + BOX_H / 2}" font-size="14" font-weight="600" fill="#374151">'
                   f"{escape(GROUP_LABELS[group])}</text>")
    # edges (under the boxes)
    pairs = {(e["from"], e["to"]) for e in data.get("edges", [])}
    labels, label_kinds = [], []
    for e in data.get("edges", []):
        (ax, ay), (bx, by) = centre[e["from"]], centre[e["to"]]
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy) or 1
        nx, ny = -dy / length, dx / length          # left normal
        if ay == by:  # same row: arc into the space above or below the row (opposite sides per direction)
            bend = BOX_H + 90
            if (e["to"], e["from"]) not in pairs and ny > 0:
                bend = -bend  # a one-way edge arcs upward, toward the rows it relates to
        elif (e["to"], e["from"]) in pairs:
            bend = 40
        else:
            bend = 18 + min(60, length / 12)
        mx, my = (ax + bx) / 2 + nx * bend, (ay + by) / 2 + ny * bend
        sx, sy = border_point(ax, ay, mx, my)
        tx, ty = border_point(bx, by, mx, my)
        kind = e.get("kind", "task")
        color, dash, stroke, _ = EDGE_KINDS[kind]
        out.append(f'<path d="M{sx:.1f},{sy:.1f} Q{mx:.1f},{my:.1f} {tx:.1f},{ty:.1f}" fill="none" '
                   f'stroke="{color}" stroke-width="{stroke}"' + (f' stroke-dasharray="{dash}"' if dash else "")
                   + f' marker-end="url(#arrow-{kind})"/>')
        lx, ly, text = place_label((sx, sy), (mx, my), (tx, ty), e["label"], pos, labels)
        labels.append((lx, ly, text))
        label_kinds.append(kind)
    # boxes
    for name, (x, y) in pos.items():
        n = data["nodes"][name]
        model = known.get(name, {}).get("model", "")
        out.append(f'<rect x="{x}" y="{y}" width="{BOX_W}" height="{BOX_H}" rx="10" fill="#ffffff" '
                   'stroke="#1f2937" stroke-width="1.4"/>')
        out.append(f'<text x="{x + 12}" y="{y + 24}" font-size="16" font-weight="700" fill="#111827">'
                   f"{escape(name)}</text>")
        if model:
            bw = 14 + 7 * len(model)
            out.append(f'<rect x="{x + BOX_W - bw - 10}" y="{y + 9}" width="{bw}" height="20" rx="10" '
                       f'fill="{MODEL_COLORS.get(model, MODEL_COLORS[""])}"/>')
            out.append(f'<text x="{x + BOX_W - bw / 2 - 10}" y="{y + 23}" font-size="12" fill="#ffffff" '
                       f'text-anchor="middle">{escape(model)}</text>')
        ty = y + 46
        for line in wrap(n["role"], WRAP)[:3]:
            out.append(f'<text x="{x + 12}" y="{ty}" font-size="12" fill="#374151">{escape(line)}</text>')
            ty += 15
        takes = n.get("takes", [])
        if takes:
            ty += 4
            out.append(f'<text x="{x + 12}" y="{ty}" font-size="12" font-weight="600" fill="#111827">Takes:</text>')
            ty += 15
            for item in takes[:MAX_TAKES]:
                text = wrap(item, WRAP - 3)[0] + ("…" if len(item) > WRAP - 3 else "")
                out.append(f'<text x="{x + 14}" y="{ty}" font-size="12" fill="#374151">• {escape(text)}</text>')
                ty += 15
            if len(takes) > MAX_TAKES:
                out.append(f'<text x="{x + 14}" y="{ty}" font-size="11" fill="#6b7280">+{len(takes) - MAX_TAKES} '
                           "more</text>")
    # edge labels on top, with a white background for legibility
    for (lx, ly, label), kind in zip(labels, label_kinds):
        w = 7 * len(label) + 12
        color = EDGE_KINDS[kind][0]
        out.append(f'<rect x="{lx - w / 2:.1f}" y="{ly - 11:.1f}" width="{w}" height="18" rx="4" fill="#ffffff" '
                   f'stroke="{color}" stroke-width="0.9" opacity="0.95"/>')
        out.append(f'<text x="{lx:.1f}" y="{ly + 2:.1f}" font-size="11.5" fill="{color}" text-anchor="middle">'
                   f"{escape(label)}</text>")
    # legend: edge kinds, then models
    lx, ly = MARGIN, height - 52
    for kind, (color, dash, stroke, text) in EDGE_KINDS.items():
        out.append(f'<line x1="{lx}" y1="{ly - 4}" x2="{lx + 34}" y2="{ly - 4}" stroke="{color}" '
                   f'stroke-width="{stroke + 0.4}"' + (f' stroke-dasharray="{dash}"' if dash else "")
                   + f' marker-end="url(#arrow-{kind})"/>')
        out.append(f'<text x="{lx + 42}" y="{ly}" font-size="12" fill="#374151">{escape(text)}</text>')
        lx += 70 + 6.5 * len(text)
    lx = MARGIN
    ly = height - 24
    out.append(f'<text x="{lx}" y="{ly}" font-size="12" fill="#4b5563">Model:</text>')
    lx += 50
    for model in ("opus", "sonnet", "haiku"):
        out.append(f'<rect x="{lx}" y="{ly - 13}" width="{14 + 7 * len(model)}" height="18" rx="9" '
                   f'fill="{MODEL_COLORS[model]}"/>')
        out.append(f'<text x="{lx + (14 + 7 * len(model)) / 2}" y="{ly}" font-size="11" fill="#ffffff" '
                   f'text-anchor="middle">{model}</text>')
        lx += 30 + 7 * len(model)
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--init", action="store_true", help="create the JSON skeleton if it doesn't exist")
    ap.add_argument("--check", action="store_true", help="exit 1 if the JSON is invalid or the SVG is stale")
    a = ap.parse_args(argv)
    root = a.root.resolve()
    src, dst = root / MAP_JSON, root / MAP_SVG
    if a.init:
        if src.exists():
            print(f"{MAP_JSON.as_posix()} already exists; edit it instead")
            return 1
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes((json.dumps(skeleton(root), indent=2) + "\n").encode("utf-8"))
        print(f"{MAP_JSON.as_posix()} created: set each node's group, role and takes, and add the edges")
        return 0
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"error: can't read {MAP_JSON.as_posix()}: {exc} (run with --init to create it)")
        return 1
    errors = validate(root, data)
    if errors:
        print("\n".join(f"error: {e}" for e in errors))
        return 1
    svg = render(root, data)
    if a.check:
        current = dst.read_text(encoding="utf-8") if dst.exists() else ""
        if current != svg:
            print(f"{MAP_SVG.as_posix()} is out of date: run python tools/agents/agents_map.py")
            return 1
        print(f"{MAP_SVG.as_posix()} is up to date")
        return 0
    dst.write_bytes(svg.encode("utf-8"))
    print(f"{MAP_SVG.as_posix()}: {len(data['nodes'])} nodes, {len(data.get('edges', []))} edges")
    return 0


if __name__ == "__main__":
    sys.exit(main())
