---
name: agents-map
description: >-
  Create or update the map of Heimdall's agents (agentic-factory/agents-map.svg):
  every agent's role, the tasks it takes, and who hands what to whom. Scripted:
  the model only decides content (roles, takes, hand-offs); syncing with
  .claude/agents/, editing the JSON, readability checks, node order, rendering
  and a PNG preview are Python commands. Used by the team-leader. Use when an
  agent is added, removed or renamed, when its role or hand-offs change, when
  asked to "update / redraw / check the agents map", or when
  `agents_map.py status` reports a problem. Not for the task board
  (tools/tasks/board.py) or for architecture diagrams of the product.
---

# Agents map

## Purpose

Keep one up-to-date, readable picture of the agent team: who each agent is, what it takes on, and who it hands work to. New team members (human or agent) read it first; the team-leader uses it to spot gaps in the hand-offs.

## Model and token use

- **Recommended model: Sonnet** (the team-leader's own), low or medium effort. The judgement is small: one sentence of role, up to four "takes" and the hand-offs per agent.
- **Scripts do everything else.** Never edit `agentic-factory/agents-map.json` or the SVG by hand: use the commands below, which validate every change. Don't read the SVG (it's generated); read `status` output and, if you need to see the picture, the PNG from `preview`.
- Read only the agent files that changed (`.claude/agents/<name>.md`, frontmatter and role sections) and the hand-off rules in `docs/tasks/README.md`.

All commands: `python .claude/skills/agents-map/scripts/agents_map.py <command>` (below: `S <command>`).

| Command | Does |
|---|---|
| `S status` | Everything that needs attention: agents without a node, nodes without an agent, missing content, readability hints, stale SVG, overlap counts. Exit 1 if anything must be fixed. |
| `S sync` | Adds a node for each new agent (role from its description, group guessed from its name) and removes nodes and edges of deleted agents. |
| `S node NAME [--group G] [--role TEXT] [--takes A B ...]` | Sets a node's fields. Refuses changes that make the map invalid. |
| `S edge FROM TO --label TEXT [--kind K]` / `S edge FROM TO --remove` | Adds, updates or removes an arrow. `TO` may be `group:<band>` (every agent in that band). |
| `S lint [--fix]` | Readability hints (long roles and labels, too many takes, agents without arrows, fan-outs). `--fix` merges fan-outs into one group arrow. |
| `S order [--apply]` | Tries every left-to-right order in each band and keeps the one with the fewest overlaps and crossings. |
| `S render [--check]` | Writes the SVG and prints the overlap report; `--check` exits 1 if it's stale. |
| `S preview` | Renders `.kanban/agents-map.png` with headless Edge or Chrome (local, not committed), to look at the result. |

## When to use

- A file was added to, removed from or renamed in `.claude/agents/`.
- An agent's role, model or hand-offs changed (its instructions, `docs/tasks/README.md`).
- The team-leader's run finds `S status` failing, or the user asks to update or check the map.

## Inputs

- Agents: `.claude/agents/*.md` (name and model are read automatically).
- Hand-off rules: `docs/tasks/README.md` ("Who gives tasks to whom", "Who closes a task") and each agent's "Tasks for other agents" section.

## Assumptions to confirm

- A new agent's group is guessed from its name (`architect` → design, `developer`/`tester` → build, `review`/`triage` → review, `lead` → coordination). Correct it with `S node NAME --group ...` if wrong.
- If an agent's hand-offs aren't written down anywhere, don't invent them: report the gap to the user.

## Steps

1. **Status.** `S status`. If it says `ok` and nothing changed in `.claude/agents/`, stop.
2. **Sync.** `S sync` when agents were added or removed. Note what it added.
3. **Content (the only judgement).** For each new or changed agent:
   - `S node NAME --role "<one sentence, under ~130 characters>" --takes "<item>" "<item>" ...` (at most 4 items, under 40 characters each);
   - one `S edge FROM TO --label "<what flows, under 28 characters>" --kind task|verdict|flow|coordination` per hand-off. Kinds: `task` for tasks and briefs, `verdict` for review outcomes that close or send back work, `flow` for the git-hook chain, `coordination` for goals, priorities and status. One arrow per direction; when a node does the same with every member of a band, use `group:<band>`.
4. **Readability.** `S lint --fix`, then fix the remaining hints with `node` / `edge`. Then `S order --apply`.
5. **Render and look.** `S render`, then `S preview` and open `.kanban/agents-map.png` to check the picture reads well.
6. **Done when** `S status` prints `ok`.

## Validation

- [ ] `S status` exits 0 (`ok`): valid JSON, every agent on the map, SVG current, no label on a box, no labels overlapping, no arrow through a box.
- [ ] `python -m unittest discover -s .claude/skills/agents-map/tests` passes (it also checks the repository's map).
- [ ] The preview reads well: each label clearly belongs to one arrow.

## On failure

- `node` / `edge` refuse a change: read the printed error (unknown node, empty role, invalid band); nothing was written.
- Overlaps you can't remove with `lint --fix` and `order --apply`: shorten labels, merge fan-outs into group arrows, or drop a redundant arrow. If it still overlaps, report the counts and the preview instead of tweaking the script.
- `preview` finds no browser: skip it and rely on the overlap report.

## Stop and ask a human when

- An agent's hand-offs are unclear or contradict `docs/tasks/README.md` or the agent's own file.
- The change would add or remove an agent (that is a team decision, not a map edit).

## Output

The commands you ran, what changed on the map (nodes, edges), the final `status` output, and the preview path.

## Resources

- `scripts/agents_map.py`: all commands (stdlib only).
- `tests/test_agents_map.py`: unit tests, including the repository map's completeness and overlap checks.

## Changelog

- 2026-11-29: created from the team-leader's map workflow; editing, sync, lint, ordering and preview scripted.
