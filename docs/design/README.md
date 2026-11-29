# System design

Where the application design is sized to each milestone and agreed with the platform side.

- [milestones.md](milestones.md): the current milestone and the scale targets of each one.
- [briefs/](briefs/): one design brief per milestone or significant design change. Start from [briefs/0000-template.md](briefs/0000-template.md).

## How a brief moves

```mermaid
flowchart LR
    D[draft<br/>system-architect] --> A[awaiting-infra]
    A -->|infra-architect writes §10| R{system-architect<br/>resolves}
    R -->|accepts| G[agreed]
    R -->|changes design<br/>max 2 rounds| A
    R -->|still disagree| H[needs-human]
    H --> G
```

1. `system-architect` writes the design sections (1–9) and sets status `awaiting-infra`.
2. Run `infra-architect` on the brief. It writes only section 10 (Infra response).
3. `system-architect` accepts or changes the design and records the outcome in section 11 (Resolution). After two rounds without agreement, the brief goes to a human (`needs-human`).
4. When `agreed`, significant decisions become ADRs in [../adr/](../adr/) (status `proposed`).

Agents can't call each other. Run them in turn, for example: "use the system-architect agent to write the M3 brief", then "use the infra-architect agent to respond to `docs/design/briefs/0001-m3-live-state.md`".

Changes under `docs/design/` always get a model check at commit time, like ADRs, because they record design decisions.
