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
   "edges": [{"from": "<node>", "to": "<node> or group:<group>", "label": "<what flows>",
              "kind": "task | verdict | flow | coordination"}]}     (kind defaults to task)

Every agent file needs a node, and every node except "human" needs an agent file.

Layout (automatic, so a new agent lands somewhere sensible):
  * one horizontal band per group, top to bottom: people, design, build, review;
  * the coordination group is a column on the left, beside the bands it coordinates;
  * within a band, nodes appear left to right in the order of the JSON: reorder them to shorten arrows;
  * an edge to `group:<name>` points at the whole band: use it instead of one arrow per member when a
    node talks to every member alike (e.g. the team-leader to the whole design row).

Routing: every arrow tries a curve, two L-shapes and a route around the left or right side, and keeps
the one that crosses no box and the fewest other arrows. Labels sit on their arrow, clear of boxes and
other labels. Stdlib only.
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
BAND_ORDER = ("people", "design", "build", "review")  # coordination is the side column
GROUP_LABELS = {"people": "People", "coordination": "Coordination", "design": "Design and planning",
                "build": "Build and test", "review": "Automatic review (git hooks)"}
GROUP_COLORS = {"people": ("#fff7e0", "#e8c66a"), "coordination": ("#eaf1ff", "#93b4ef"),
                "design": ("#ebf7ef", "#8fcca3"), "build": ("#fdeef1", "#eea3b2"),
                "review": ("#f2edfb", "#b9a3e6")}
MODEL_COLORS = {"opus": "#7a4fd1", "sonnet": "#2f6fdb", "haiku": "#2e8b57", "fable": "#c2410c", "": "#6b7280"}
# Edge kinds: (colour, dash pattern, width, legend text). Coordination is drawn light so the work flow stands out.
EDGE_KINDS = {
    "task": ("#374151", "", 1.8, "task / brief hand-off"),
    "verdict": ("#7a4fd1", "", 1.8, "review verdict (closes or sends back)"),
    "flow": ("#0f766e", "", 1.8, "git-hook flow"),
    "coordination": ("#94a3b8", "6 4", 1.4, "coordination (goals, priorities, status)"),
}

BOX_W, BOX_H = 300, 168
GAP_X, ROW_GAP = 120, 150          # between boxes in a band / between bands
PAD_X, PAD_TOP, PAD_BOTTOM = 30, 40, 24   # band padding around its boxes (top holds the band caption)
SIDE_GAP, GUTTER = 200, 130        # between side column and bands (room for a label) / right of the bands
MARGIN, HEADER, LEGEND_H = 32, 78, 70
ANCHOR_GAP = 7                     # arrows stop this far from a box or band
WRAP = 44                          # characters per text line inside a box
MAX_TAKES = 4

Point = tuple[float, float]
Rect = tuple[float, float, float, float]  # x, y, w, h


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


def is_group(ref: object) -> bool:
    return isinstance(ref, str) and ref.startswith("group:")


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
    used_groups = {n.get("group") for n in nodes.values() if isinstance(n, dict)}
    seen = set()
    for i, e in enumerate(data.get("edges", [])):
        if not isinstance(e, dict):
            errors.append(f"edge {i} must be an object")
            continue
        if e.get("from") not in nodes:
            errors.append(f"edge {i}: from {e.get('from')!r} is not a node")
        target = e.get("to")
        if is_group(target):
            group = target.split(":", 1)[1]
            if group not in used_groups or group == "coordination":
                errors.append(f"edge {i}: to {target!r}: no band {group!r} (use people, design, build or review)")
            elif isinstance(nodes.get(e.get("from")), dict) and nodes[e["from"]].get("group") == group:
                errors.append(f"edge {i}: {e.get('from')} points at its own band")
        elif target not in nodes:
            errors.append(f"edge {i}: to {target!r} is not a node")
        if e.get("from") == target:
            errors.append(f"edge {i}: from and to are the same node")
        if not isinstance(e.get("label"), str) or not e["label"].strip():
            errors.append(f"edge {i}: label is empty")
        if e.get("kind", "task") not in EDGE_KINDS:
            errors.append(f"edge {i}: kind {e.get('kind')!r} not in {', '.join(EDGE_KINDS)}")
        key = (e.get("from"), target)
        if key in seen:
            errors.append(f"edge {i}: duplicate edge {key[0]} -> {key[1]} (merge the labels)")
        seen.add(key)
    return errors


# ----------------------------------------------------------------------------- geometry

def wrap(text: str, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return lines + ([line] if line else [])


def inflate(r: Rect, d: float) -> Rect:
    return r[0] - d, r[1] - d, r[2] + 2 * d, r[3] + 2 * d


def contains(r: Rect, p: Point) -> bool:
    return r[0] < p[0] < r[0] + r[2] and r[1] < p[1] < r[1] + r[3]


def overlaps(a: Rect, b: Rect, pad: float = 4) -> bool:
    return a[0] < b[0] + b[2] + pad and b[0] < a[0] + a[2] + pad and a[1] < b[1] + b[3] + pad and b[1] < a[1] + a[3] + pad


def centre(r: Rect) -> Point:
    return r[0] + r[2] / 2, r[1] + r[3] / 2


def border_point(r: Rect, toward: Point, gap: float = ANCHOR_GAP) -> Point:
    """Where the line from the rectangle's centre toward a point leaves the (slightly inflated) rectangle."""
    cx, cy = centre(r)
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return cx, cy
    sx = (r[2] / 2 + gap) / abs(dx) if dx else math.inf
    sy = (r[3] / 2 + gap) / abs(dy) if dy else math.inf
    s = min(sx, sy)
    return cx + dx * s, cy + dy * s


def sample(points: list[Point], step: float = 6) -> list[Point]:
    out = [points[0]]
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        n = max(1, int(math.hypot(x2 - x1, y2 - y1) / step))
        out += [(x1 + (x2 - x1) * k / n, y1 + (y2 - y1) * k / n) for k in range(1, n + 1)]
    return out


def quad(s: Point, m: Point, t: Point, n: int = 32) -> list[Point]:
    return [((1 - k / n) ** 2 * s[0] + 2 * (1 - k / n) * (k / n) * m[0] + (k / n) ** 2 * t[0],
             (1 - k / n) ** 2 * s[1] + 2 * (1 - k / n) * (k / n) * m[1] + (k / n) ** 2 * t[1]) for k in range(n + 1)]


def segments_cross(p1: Point, p2: Point, p3: Point, p4: Point) -> bool:
    def orient(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2 = orient(p3, p4, p1), orient(p3, p4, p2)
    d3, d4 = orient(p1, p2, p3), orient(p1, p2, p4)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


def crossings(path: list[Point], others: list[list[Point]]) -> int:
    count = 0
    for other in others:
        for a, b in zip(path, path[1:]):
            if any(segments_cross(a, b, c, d) for c, d in zip(other, other[1:])):
                count += 1
                break
    return count


# ----------------------------------------------------------------------------- layout

class Layout:
    def __init__(self, data: dict):
        nodes = data["nodes"]
        self.bands: dict[str, Rect] = {}
        self.boxes: dict[str, Rect] = {}
        rows = [(g, [n for n in nodes if nodes[n]["group"] == g]) for g in BAND_ORDER]
        rows = [(g, r) for g, r in rows if r]
        side = [n for n in nodes if nodes[n]["group"] == "coordination"]
        widest = max((len(r) for _, r in rows), default=1)
        main_w = widest * BOX_W + (widest - 1) * GAP_X + 2 * PAD_X
        side_w = BOX_W + 2 * PAD_X if side else 0
        self.main_x = MARGIN + (side_w + SIDE_GAP if side else 0)
        self.main_right = self.main_x + main_w
        y = HEADER + MARGIN
        for group, names in rows:
            h = PAD_TOP + BOX_H + PAD_BOTTOM
            self.bands[group] = (self.main_x, y, main_w, h)
            row_w = len(names) * BOX_W + (len(names) - 1) * GAP_X
            x0 = self.main_x + (main_w - row_w) / 2
            for j, name in enumerate(names):
                self.boxes[name] = (x0 + j * (BOX_W + GAP_X), y + PAD_TOP, BOX_W, BOX_H)
            y += h + ROW_GAP
        self.bottom = y - ROW_GAP
        if side:  # beside the first band below "people" (the team it coordinates)
            anchor = next((self.bands[g] for g in ("design", "build", "review") if g in self.bands),
                          next(iter(self.bands.values())))
            sy = anchor[1]
            h = PAD_TOP + len(side) * BOX_H + (len(side) - 1) * 30 + PAD_BOTTOM
            self.bands["coordination"] = (MARGIN, sy, side_w, h)
            for k, name in enumerate(side):
                self.boxes[name] = (MARGIN + PAD_X, sy + PAD_TOP + k * (BOX_H + 30), BOX_W, BOX_H)
            self.bottom = max(self.bottom, sy + h)
        self.width = int(self.main_right + GUTTER + MARGIN)
        self.height = int(self.bottom + MARGIN + LEGEND_H)
        self.lanes = {"right": 0, "left": 0}

    def gutter(self, side: str) -> float:
        """A free vertical lane right of the bands, or between the side column and the bands."""
        k = self.lanes[side]
        self.lanes[side] += 1
        if side == "right":
            return self.main_right + 26 + 14 * k
        return self.main_x - 26 - 14 * k


# ----------------------------------------------------------------------------- routing

def anchor(r: Rect, side: str, offset: float = 0) -> Point:
    x, y, w, h = r
    return {"top": (x + w / 2 + offset, y - ANCHOR_GAP), "bottom": (x + w / 2 + offset, y + h + ANCHOR_GAP),
            "left": (x - ANCHOR_GAP, y + h / 2 + offset), "right": (x + w + ANCHOR_GAP, y + h / 2 + offset)}[side]


def candidates(lay: Layout, a: Rect, b: Rect, shift: float, same_row: bool, paired: bool,
               to_band: bool) -> list[tuple[str, list[Point], Point | None]]:
    """Possible routes from box a to rectangle b: (shape, polyline, quadratic control point or None)."""
    (acx, acy), (bcx, bcy) = centre(a), centre(b)
    out = []
    # 1. a gentle curve (or an arc above / below the row for neighbours in the same band).
    #    A band is entered on the edge that faces the source, so aim the curve there, not at its centre.
    if to_band:
        bcx, bcy = band_entry(b, (acx, acy))
    dx, dy = bcx - acx, bcy - acy
    length = math.hypot(dx, dy) or 1
    nx, ny = -dy / length, dx / length
    if same_row:
        bend = BOX_H + 80
        if not paired and ny > 0:
            bend = -bend
    else:
        bend = 40 if paired else 16 + min(50, length / 14)
    m = ((acx + bcx) / 2 + nx * bend, (acy + bcy) / 2 + ny * bend)
    s = border_point(a, m)
    t = border_point(b, m) if not to_band else (bcx, bcy)
    out.append(("curve", quad(s, m, t), m))
    (bcx, bcy) = centre(b)  # the L-shapes and side routes below work from the real centre
    # 2./3. L-shapes: horizontal then vertical, vertical then horizontal (offset when a reverse edge exists)
    if not (b[0] <= acx + shift <= b[0] + b[2]):  # horizontal first: leave a sideways, come into b from above/below
        start = anchor(a, "right" if bcx > acx else "left", shift)
        corner = (bcx + shift, start[1])
        end = anchor(b, "top" if bcy > acy else "bottom", shift)
        if (end[1] - corner[1]) * (1 if bcy > acy else -1) > 0:
            out.append(("L-h", [start, corner, end], None))
    if not (b[1] <= acy + shift <= b[1] + b[3]) or to_band:  # vertical first: leave a up/down, come into b sideways
        start = anchor(a, "bottom" if bcy > acy else "top", shift)
        target_y = (acy + shift) if to_band and b[1] <= acy <= b[1] + b[3] else bcy + shift
        corner = (start[0], target_y)
        end = anchor(b, "left" if bcx > acx else "right", target_y - bcy)
        if (end[0] - corner[0]) * (1 if bcx > acx else -1) > 0:
            out.append(("L-v", [start, corner, end], None))
    # 4./5. around the right of the bands, or through the lane left of them
    for side in ("right", "left"):
        g = lay.main_right + 40 if side == "right" else lay.main_x - 40
        start = anchor(a, side, shift)
        end = anchor(b, side, shift) if not to_band else anchor(b, side, 0)
        if (side == "right" and start[0] > g) or (side == "left" and start[0] < g):
            continue
        out.append((side, [start, (g, start[1]), (g, end[1]), end], None))
    return out


def band_entry(band: Rect, toward: Point) -> Point:
    """Point on a band's edge facing `toward`, kept away from the corners."""
    x, y, w, h = band
    px = min(max(toward[0], x + 40), x + w - 40)
    py = min(max(toward[1], y + 30), y + h - 30)
    if toward[1] < y:
        return px, y - ANCHOR_GAP
    if toward[1] > y + h:
        return px, y + h + ANCHOR_GAP
    return (x - ANCHOR_GAP if toward[0] < x else x + w + ANCHOR_GAP), py


def score(path: list[Point], obstacles: list[Rect], bands: list[Rect], drawn: list[list[Point]],
          shape: str, own: list[Rect]) -> float:
    pts = sample(path)[1:-1]
    box_hits = sum(1 for r in obstacles if any(contains(r, p) for p in pts))
    box_hits += sum(1 for r in own if any(contains(r, p) for p in pts))  # never run back through its own boxes
    band_hits = sum(1 for r in bands if any(contains(r, p) for p in pts))
    length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(path, path[1:]))
    preference = {"curve": 0.0, "L-h": 0.4, "L-v": 0.4, "right": 1.2, "left": 1.2}[shape]
    return 100 * box_hits + 2 * band_hits + 3 * crossings(path, drawn) + preference + length / 2000


def route(lay: Layout, data: dict, e: dict, pairs: set, drawn: list[list[Point]]) -> tuple[list[Point], Point | None]:
    src = e["from"]
    a = lay.boxes[src]
    to_band = is_group(e["to"])
    b = lay.bands[e["to"].split(":", 1)[1]] if to_band else lay.boxes[e["to"]]
    paired = (e["to"], src) in pairs
    shift = (10 if src < e["to"] else -10) if paired else 0
    same_row = not to_band and data["nodes"][src]["group"] == data["nodes"][e["to"]]["group"]
    obstacles = [inflate(r, 4) for n, r in lay.boxes.items() if n not in (src, e["to"])]
    own = data["nodes"][src]["group"]
    bands = [inflate(r, -2) for g, r in lay.bands.items()
             if g not in (own, e["to"].split(":", 1)[1] if to_band else data["nodes"][e["to"]]["group"])]
    own_boxes = [a] + ([] if to_band else [b])
    best = None
    for shape, path, control in candidates(lay, a, b, shift, same_row, paired, to_band):
        s = score(path, obstacles, bands, drawn, shape, own_boxes)
        if best is None or s < best[0]:
            best = (s, path, control)
    return best[1], best[2]


def route_all(lay: Layout, data: dict) -> list[tuple[dict, list[Point], Point | None, list[Point]]]:
    """Route every edge, shortest first, so long ones bend around what is already there."""
    edges = data.get("edges", [])
    pairs = {(e["from"], e["to"]) for e in edges}

    def span(e: dict) -> float:
        a = centre(lay.boxes[e["from"]])
        b = centre(lay.bands[e["to"][6:]] if is_group(e["to"]) else lay.boxes[e["to"]])
        return math.hypot(b[0] - a[0], b[1] - a[1])
    routed, drawn = [], []
    for e in sorted(edges, key=lambda x: (span(x), x["from"], x["to"])):
        path, control = route(lay, data, e, pairs, drawn)
        polyline = quad(path[0], control, path[-1]) if control is not None else path
        drawn.append(polyline)
        routed.append((e, path, control, polyline))
    return routed


# ----------------------------------------------------------------------------- labels

def label_rect(x: float, y: float, label: str) -> Rect:
    w = 7 * len(label) + 12
    return x - w / 2, y - 11, w, 18


def place_label(path: list[Point], label: str, boxes: list[Rect], placed: list[Rect],
                drawn: list[list[Point]]) -> Point:
    """On the arrow, clear of boxes and other labels; prefer the middle and spots no other arrow crosses."""
    pts = sample(path, 4)
    n = len(pts)
    best = None
    for i in sorted(range(int(n * 0.12), int(n * 0.88) + 1), key=lambda k: abs(k - n / 2)):
        x, y = pts[min(i, n - 1)]
        r = label_rect(x, y, label)
        cost = (10 * sum(overlaps(r, b) for b in boxes) + 5 * sum(overlaps(r, o) for o in placed)
                + sum(1 for other in drawn if any(contains(r, p) for p in sample(other, 8)))
                + abs(i - n / 2) / n)
        if best is None or cost < best[0]:
            best = (cost, x, y)
        if cost < 0.5:
            break
    return best[1], best[2]


# ----------------------------------------------------------------------------- render

def svg_path(path: list[Point], control: Point | None) -> str:
    if control is not None:
        s, t = path[0], path[-1]
        return f"M{s[0]:.1f},{s[1]:.1f} Q{control[0]:.1f},{control[1]:.1f} {t[0]:.1f},{t[1]:.1f}"
    return "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in path)


def render(root: Path, data: dict) -> str:
    known = agents(root)
    lay = Layout(data)
    w, h = lay.width, lay.height
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        'font-family="Segoe UI, Helvetica, Arial, sans-serif">',
        "<title>Heimdall agents map</title>",
        "<defs>" + "".join(
            f'<marker id="arrow-{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" '
            f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>'
            for k, (c, _, _, _) in EDGE_KINDS.items()) + "</defs>",
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
        f'<text x="{MARGIN}" y="{MARGIN + 8}" font-size="24" font-weight="700" fill="#111827">'
        "Heimdall agents: roles, tasks and interactions</text>",
        f'<text x="{MARGIN}" y="{MARGIN + 32}" font-size="13" fill="#4b5563">Arrows show what one agent hands to '
        "another. An arrow to a band means every agent in it. Generated by tools/agents/agents_map.py from "
        "agentic-factory/agents-map.json.</text>",
    ]
    for group, (x, y, bw, bh) in lay.bands.items():
        fill, stroke = GROUP_COLORS[group]
        out.append(f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" rx="14" fill="{fill}" stroke="{stroke}" '
                   'stroke-width="1.2"/>')
        out.append(f'<text x="{x + 14}" y="{y + 24}" font-size="13" font-weight="700" fill="#374151" '
                   f'letter-spacing="0.4">{escape(GROUP_LABELS[group].upper())}</text>')

    routed = route_all(lay, data)
    drawn = [polyline for *_, polyline in routed]
    for e, path, control, _ in routed:
        kind = e.get("kind", "task")
        color, dash, stroke, _ = EDGE_KINDS[kind]
        out.append(f'<path d="{svg_path(path, control)}" fill="none" stroke="{color}" stroke-width="{stroke}"'
                   + (f' stroke-dasharray="{dash}"' if dash else "") + ' stroke-linejoin="round"'
                   + f' marker-end="url(#arrow-{kind})"/>')

    # boxes on top of the arrows
    for name, (x, y, bw, bh) in lay.boxes.items():
        n = data["nodes"][name]
        model = known.get(name, {}).get("model", "")
        out.append(f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" rx="10" fill="#ffffff" stroke="#1f2937" '
                   'stroke-width="1.4"/>')
        out.append(f'<text x="{x + 12}" y="{y + 24}" font-size="16" font-weight="700" fill="#111827">'
                   f"{escape(name)}</text>")
        if model:
            mw = 14 + 7 * len(model)
            out.append(f'<rect x="{x + bw - mw - 10}" y="{y + 9}" width="{mw}" height="20" rx="10" '
                       f'fill="{MODEL_COLORS.get(model, MODEL_COLORS[""])}"/>')
            out.append(f'<text x="{x + bw - mw / 2 - 10}" y="{y + 23}" font-size="12" fill="#ffffff" '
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

    # labels last, on top, each placed clear of boxes and earlier labels
    boxes = [inflate(r, 2) for r in lay.boxes.values()]
    placed: list[Rect] = []
    for e, _, _, polyline in routed:
        others = [p for p in drawn if p is not polyline]
        x, y = place_label(polyline, e["label"], boxes, placed, others)
        r = label_rect(x, y, e["label"])
        placed.append(r)
        color = EDGE_KINDS[e.get("kind", "task")][0]
        out.append(f'<rect x="{r[0]:.1f}" y="{r[1]:.1f}" width="{r[2]}" height="{r[3]}" rx="4" fill="#ffffff" '
                   f'stroke="{color}" stroke-width="0.9"/>')
        out.append(f'<text x="{x:.1f}" y="{y + 2:.1f}" font-size="11.5" fill="{color}" text-anchor="middle">'
                   f"{escape(e['label'])}</text>")

    # legend: edge kinds, then models
    lx, ly = MARGIN, h - LEGEND_H + 30
    for kind, (color, dash, stroke, text) in EDGE_KINDS.items():
        out.append(f'<line x1="{lx}" y1="{ly - 4}" x2="{lx + 34}" y2="{ly - 4}" stroke="{color}" '
                   f'stroke-width="{stroke + 0.4}"' + (f' stroke-dasharray="{dash}"' if dash else "")
                   + f' marker-end="url(#arrow-{kind})"/>')
        out.append(f'<text x="{lx + 42}" y="{ly}" font-size="12" fill="#374151">{escape(text)}</text>')
        lx += 70 + 6.5 * len(text)
    lx, ly = MARGIN, h - LEGEND_H + 56
    out.append(f'<text x="{lx}" y="{ly}" font-size="12" fill="#4b5563">Model:</text>')
    lx += 50
    for model in ("opus", "sonnet", "haiku"):
        mw = 14 + 7 * len(model)
        out.append(f'<rect x="{lx}" y="{ly - 13}" width="{mw}" height="18" rx="9" fill="{MODEL_COLORS[model]}"/>')
        out.append(f'<text x="{lx + mw / 2}" y="{ly}" font-size="11" fill="#ffffff" text-anchor="middle">'
                   f"{model}</text>")
        lx += mw + 16
    out.append("</svg>")
    return "\n".join(out) + "\n"


def layout_report(root: Path, data: dict) -> dict:
    """Overlap counts of the rendered map, for tests and for the team-leader's check."""
    svg = render(root, data)
    boxes = [tuple(map(float, m)) + (BOX_W, BOX_H) for m in
             re.findall(rf'<rect x="([\d.]+)" y="([\d.]+)" width="{BOX_W}" height="{BOX_H}"', svg)]
    labels = [(float(x), float(y), float(w), 18.0) for x, y, w in
              re.findall(r'<rect x="([-\d.]+)" y="([-\d.]+)" width="([\d.]+)" height="18" rx="4"', svg)]
    lay = Layout(data)
    routed = route_all(lay, data)
    through_boxes = 0
    for e, _, _, poly in routed:
        # any box, its own included: an arrow may touch its ends' borders, never run through a box
        through_boxes += any(contains(inflate(r, -2), p) for r in lay.boxes.values() for p in sample(poly)[1:-1])
    polys = [poly for *_, poly in routed]
    arrow_crossings = sum(crossings(p, polys[i + 1:]) for i, p in enumerate(polys))
    return {
        "label_on_box": sum(overlaps(a, b, 0) for a in labels for b in boxes),
        "label_on_label": sum(overlaps(a, b, 0) for i, a in enumerate(labels) for b in labels[i + 1:]),
        "arrow_through_box": through_boxes,
        "arrow_crossings": arrow_crossings,
    }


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
    report = layout_report(root, data)
    summary = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in report.items())
    if a.check:
        current = dst.read_text(encoding="utf-8") if dst.exists() else ""
        if current != svg:
            print(f"{MAP_SVG.as_posix()} is out of date: run python tools/agents/agents_map.py")
            return 1
        print(f"{MAP_SVG.as_posix()} is up to date ({summary})")
        return 0
    dst.write_bytes(svg.encode("utf-8"))
    print(f"{MAP_SVG.as_posix()}: {len(data['nodes'])} nodes, {len(data.get('edges', []))} edges; overlaps: {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
