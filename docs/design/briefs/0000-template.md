# NNNN. <Milestone>: <topic>

- **Status:** draft | awaiting-infra | needs-human | agreed | superseded by [NNNN](NNNN-title.md)
- **Milestone:** <M1 … M7 from [milestones.md](../milestones.md)>
- **Round:** <1 or 2: design ↔ infra round-trips so far>
- **Requirements:** <IDs from README.md, e.g. TWN-RT-01, TWN-RT-10, UPD-07>
- **Related:** <ADRs, earlier briefs, infra backlog items (D-*, W-*)>

<!-- Sections 1–9 and 11 are written by system-architect. Section 10 is written by infra-architect only. -->

## 1. Goal and scope

<What this milestone must demonstrate, in two or three sentences. What is in scope, what is out.>

## 2. Load model

| Quantity | Formula | Value at target | With headroom (×2) |
|---|---|---|---|
| Sensor events/s per site | sensors × rate | <…> | <…> |
| Track updates/s per site | tracks × rate | <…> | <…> |
| Messages/s to browsers | updates × viewers (after filtering) | <…> | <…> |
| Bus throughput (MB/s) | msgs/s × size | <…> | <…> |
| Storage growth per day | <…> | <…> | <…> |

Assumptions: <rates, message sizes, burst factor, each with its source or marked `assumed`>.

## 3. Scale targets for this milestone

| Target | Value | Source | How it is measured |
|---|---|---|---|
| <e.g. sites> | <…> | milestones.md / spec ID | <load test, dashboard> |

## 4. Topology

<Mermaid diagram of the services involved in this milestone and the flows between them. Only what this milestone needs.>

## 5. Scaling per service

| Service | Scaling unit | Bottleneck | Breaks first at | Path to next milestone |
|---|---|---|---|---|
| <name> | <replicas / shard by site / partitions> | <CPU, memory, connections, I/O> | <load> | <…> |

## 6. Data and state

<Owners of each data set, stores, retention, sharding, what is rebuilt after a restart (TWN-RT-09).>

## 7. Latency budget and SLOs

`TWN-RT-01` starts when the event reaches `sensor-ingest`. The edge → sensor-ingest hop is listed separately, outside the budget.

| Hop | Budget p95 | Budget p99 |
|---|---|---|
| sensor-ingest → bus | <…> | <…> |
| bus → twin-state → bus | <…> | <…> |
| bus → realtime-gateway → browser (rendered) | <…> | <…> |
| **Total (TWN-RT-01)** | **≤ 500 ms** | **≤ 1 s** |
| *Outside the budget:* edge → sensor-ingest | <…> | <…> |

## 8. Not now

<What this milestone deliberately does not build (e.g. multi-region, per-tenant clusters), and the trigger that would make it necessary.>

## 9. Questions for infra-architect

1. <Specific question, e.g. "Can the bus sustain X msg/s with N partitions on the M3 cluster size?">

## 10. Infra response (infra-architect only)

- **Verdict:** feasible | feasible with changes | not feasible
- **Per target:**

  | Target | Feasible? | Platform need | Cost / effort | Risk |
  |---|---|---|---|---|
  | <…> | <…> | <…> | <…> | <…> |

- **Answers to section 9:** <…>
- **Changes requested to the design:** <…, or "none">
- **Infra follow-ups:** <plan items, ADRs, backlog IDs>

## 11. Resolution (system-architect)

<Accepted / changed (what), final status, ADRs proposed, follow-ups with owners.>
