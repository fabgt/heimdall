# Milestones and scale targets

The `system-architect` agent designs to the **current milestone**: enough headroom for the next one, nothing built for later milestones without a reason. Milestones follow the roadmap in [README.md §7](../../README.md#7-roadmap-suggested-order).

- Numbers marked `to confirm` are not requirements yet. The agent proposes values and a human confirms them.
- When a milestone is done, mark it `done` and move **Current** to the next one.

**Current milestone: M1 (Skeleton)**

| ID | Milestone | Status | Scale targets | Notes |
|---|---|---|---|---|
| M1 | Skeleton: repo, CI, umbrella chart, local cluster, one dummy service with rolling updates | current | 1 local cluster, 1 dummy service, ≥ 2 replicas; a rolling update under steady test traffic drops no requests (`UPD-01`, `UPD-03`) | No production scale. Validates the zero-downtime mechanics. |
| M2 | Map from floor plans: `map-service`, import, extrusion, basic viewer | planned | `to confirm`: sites, buildings per site, floor plan size, concurrent viewers | |
| M3 | Live state end to end: simulator → ingest → twin-state → gateway → viewer | planned | `to confirm`: sites, sensors per site, event rate, tracks, viewers. Latency `TWN-RT-01` (≤ 500 ms p95, ≤ 1 s p99) is measured here. | First milestone where load modelling matters. |
| M4 | Camera projection: sensor placement, calibration, 2D → 3D detections | planned | `to confirm`: cameras per site, detections/s | |
| M5 | Photo / drone reconstruction: COLMAP/OpenMVS workers, alignment UI | planned | `to confirm`: reconstruction jobs per day, images per job, GPU hours | |
| M6 | History and replay, zone rules, alarms | planned | `to confirm`: retention, events stored per day, replay queries | |
| M7 | Hardening: canaries, multi-tenancy, GDPR, load tests | planned | Full spec capacity: `TWN-RT-10` per site (≥ 500 sensors, ≥ 200 tracks, ≥ 50 viewers); number of sites and tenants `to confirm` (README §8 "Scale") | |
