# heimdall

Heimdall is a distributed building surveillance platform. It brings together sensor data and object detections, places them on a 3D model of the building (the **Digital Twin**), and shows the live state to operators in a web portal.

This document is the **system specification**. Requirements use the words *shall* (mandatory), *should* (recommended), and *may* (optional). Each requirement has an ID (e.g. `PLT-03`) so issues, PRs and tests can refer to it.

---

## 1. Scope

### 1.1 Goals

- A **distributed, containerized** system made of independent services, running on **Kubernetes**.
- **Zero-downtime updates**: a new version can be rolled out while customers keep using the service.
- A **Digital Twin surveillance module** that provides:
  - a 3D model of the building, **reconstructed from pictures** (floor plans/maps, drone imagery, camera images, …);
  - a **soft real-time** view of sensors and detected objects inside that model;
  - a **web portal** with a small 3D viewer that renders the building and its live state.

### 1.2 Non-goals (for now)

- Running the object detection models themselves (Heimdall consumes detections; a detector service may be added later).
- Video recording and storage (VMS functionality). The portal may show live camera streams by linking to an existing source.
- Hard real-time guarantees or safety-critical actuation (door locks, alarms that must fire within a fixed bound).

### 1.3 Glossary

| Term | Meaning |
|---|---|
| **Site** | A customer location, containing one or more buildings. |
| **Building model** | A versioned 3D representation of a building (geometry + floors + rooms + metadata). |
| **Sensor** | Any input device: camera, PIR/motion, door contact, temperature, access-control reader, etc. |
| **Detection** | One observation of an object (person, vehicle, …) by a sensor at a point in time. |
| **Track** | An object followed over time, built by fusing detections. Has a stable ID. |
| **World state** | The current state of all sensors and tracks of a site, in building coordinates. |
| **Soft real-time** | Updates have target deadlines. A late update loses value and is replaced by a newer one rather than queued. Missing a deadline lowers quality but is not a system failure. |

---

## 2. Platform requirements

### 2.1 Architecture

| ID | Requirement |
|---|---|
| PLT-01 | The system **shall** be built from independent services, each with its own repository folder, container image, and deployment lifecycle. No monolith. |
| PLT-02 | Services **shall** communicate only through versioned APIs (HTTP/gRPC) or a message bus. They **shall not** share database schemas. Each service owns its data. |
| PLT-03 | Every service **shall** be packaged as an OCI container image and deployed on Kubernetes. |
| PLT-04 | Deployment **shall** be described declaratively (Helm charts or Kustomize) and kept in this repository. |
| PLT-05 | Stateless services **shall** scale horizontally (HPA on CPU or custom metrics). |
| PLT-06 | The system **shall** run on any conformant Kubernetes cluster (cloud or on-premises). Cloud-specific services **should** be avoided or abstracted (e.g. S3-compatible object storage). |
| PLT-07 | A local development environment (kind/k3d or docker compose) **should** start the full system with one command. |

### 2.2 Zero-downtime updates

| ID | Requirement |
|---|---|
| UPD-01 | Any service **shall** be updatable without customer-visible downtime: the portal stays reachable and live updates continue (a short reconnect of under 5 s is acceptable). |
| UPD-02 | Every customer-facing service **shall** run with **at least 2 replicas** and a `PodDisruptionBudget`. |
| UPD-03 | Deployments **shall** use the `RollingUpdate` strategy with `maxUnavailable: 0`, plus readiness and liveness probes. A pod receives traffic only once it is ready. |
| UPD-04 | Services **shall** shut down gracefully on `SIGTERM`: stop accepting new work, finish or hand over in-flight work, close long-lived connections with a "reconnect" signal, then exit within `terminationGracePeriodSeconds`. |
| UPD-05 | APIs and event schemas **shall** stay backward compatible for at least one release (N and N-1 run side by side during a rollout). Breaking changes go through a new API version. |
| UPD-06 | Database migrations **shall** follow the *expand → migrate → contract* pattern, so the old and new code can both run against the schema during the rollout. |
| UPD-07 | The web client **shall** reconnect automatically after a dropped connection and resume from its last received sequence number, or reload a full snapshot when resuming is not possible. |
| UPD-08 | Canary or blue/green releases **should** be possible for critical services (e.g. with Argo Rollouts), with automatic rollback when error rate or latency SLOs are breached. |
| UPD-09 | The web portal **shall** keep working when a new frontend version is deployed: static assets are content-hashed, and older asset versions stay available for a grace period. |

### 2.3 Cross-cutting

| ID | Requirement |
|---|---|
| SEC-01 | All external traffic **shall** use TLS. Service-to-service traffic **should** use mTLS (service mesh or equivalent). |
| SEC-02 | Users **shall** authenticate through OIDC. Access **shall** be controlled per site and per role (e.g. `viewer`, `operator`, `admin`). |
| SEC-03 | Sensors and edge gateways **shall** authenticate with per-device credentials (client certificates or tokens) that can be revoked. |
| SEC-04 | Personal data (images, tracks of people) **shall** be handled according to GDPR: configurable retention, access logging, and the ability to blur or disable identifying data per site. |
| SEC-05 | Data **shall** be isolated per tenant (customer). One tenant can never read another tenant's data. |
| OBS-01 | Every service **shall** expose Prometheus metrics, structured JSON logs, and OpenTelemetry traces. |
| OBS-02 | End-to-end latency from sensor to browser (see `TWN-RT-01`) **shall** be measured and shown on a dashboard. |

---

## 3. System architecture

```mermaid
flowchart LR
    subgraph Edge["Edge / customer site"]
        S[Sensors] --> GW[Edge gateway]
        CAM[Cameras + detectors] --> GW
    end

    subgraph K8s["Kubernetes cluster"]
        ING[Ingress / API gateway]
        SI[sensor-ingest]
        BUS[(Message bus)]
        REG[sensor-registry]
        FUS[twin-state<br/>fusion + world state]
        RT[realtime-gateway<br/>WebSocket]
        MAP[map-service<br/>building models]
        REC[reconstruction-workers<br/>GPU jobs]
        HIST[history-service]
        PORT[portal-web<br/>static SPA]
        AUTH[auth / OIDC]

        OBJ[(Object storage)]
        DB[(PostgreSQL + PostGIS)]
        TS[(Time-series DB)]
    end

    GW -->|MQTT / gRPC| ING --> SI --> BUS
    BUS --> FUS --> BUS
    BUS --> RT
    BUS --> HIST --> TS
    FUS --- REG
    REG --- DB
    MAP --- DB
    MAP --- OBJ
    MAP -->|jobs| REC --> OBJ
    Browser((Browser)) --> ING
    ING --> PORT
    ING --> RT
    ING --> MAP
    ING --> REG
    ING --> HIST
    ING --- AUTH
```

### 3.1 Services

| Service | Responsibility | State |
|---|---|---|
| `sensor-ingest` | Receives sensor events and detections from edge gateways, validates them, normalizes them to the common schema, publishes them on the bus. | Stateless |
| `sensor-registry` | CRUD for sensors: type, pose in the building, calibration, status. | PostgreSQL |
| `map-service` | CRUD and versioning for sites, buildings, floors and rooms. Accepts uploads of source imagery and starts reconstruction jobs. Serves 3D assets. | PostgreSQL + object storage |
| `reconstruction-workers` | Batch pipeline that turns pictures into a 3D building model (§4.1). Runs as Kubernetes Jobs, on GPU nodes where available. | Object storage |
| `twin-state` | Fuses detections into tracks, projects them into building coordinates, keeps the live world state per site, publishes deltas. | In-memory, sharded by site; snapshots to Redis/bus |
| `realtime-gateway` | Pushes world-state snapshots and deltas to browsers over WebSocket, filtered by user permissions. | Stateless (resume via bus offsets) |
| `history-service` | Stores events and tracks for replay and search. | Time-series DB |
| `portal-web` | Single-page web application (portal and 3D viewer). | Static assets |
| `auth` | OIDC provider integration (e.g. Keycloak). | External / own DB |

### 3.2 Proposed technology choices

These are starting choices, not fixed requirements. Changing them requires an ADR (architecture decision record) in `docs/adr/`.

| Concern | Proposal |
|---|---|
| Backend services | Python (FastAPI) for API services; Go or Rust for `twin-state` / `realtime-gateway` if Python cannot meet latency targets |
| Message bus | NATS JetStream (low latency, replay, simple to run). Kafka is an alternative at large scale. |
| Edge protocol | MQTT over TLS (sensors), gRPC (detection streams) |
| Databases | PostgreSQL + PostGIS; TimescaleDB for history |
| Object storage | S3-compatible (MinIO on-premises) |
| 3D reconstruction | COLMAP (Structure-from-Motion) + OpenMVS (dense mesh); Gaussian splatting as an optional visual layer |
| 3D formats | glTF 2.0 / GLB for building models; 3D Tiles for large sites |
| Web viewer | TypeScript + Three.js (or Babylon.js) |
| Deployment | Helm, Argo CD (GitOps), Argo Rollouts for canaries |

---

## 4. Digital Twin module

The Digital Twin has three parts:

1. **Mapping**: building the 3D model from pictures and plans (batch, takes minutes to hours).
2. **Live state**: updating the model with sensor input (soft real-time, under one second).
3. **Viewer**: showing both in the web portal.

### 4.1 3D mapping of the building

#### Inputs

| ID | Requirement |
|---|---|
| TWN-MAP-01 | The system **shall** accept **2D floor plans / maps** (PDF, PNG, JPG, SVG, DXF) and turn them into floors with walls, doors and rooms, extruded to 3D using a floor height set by the user. |
| TWN-MAP-02 | The system **shall** accept **drone imagery** (photo sets or video, with EXIF/GPS when available) and reconstruct the exterior and roof as a textured mesh. |
| TWN-MAP-03 | The system **shall** accept **interior photos and camera frames** (handheld photos, video walkthroughs, frames from fixed surveillance cameras) and reconstruct interior spaces. |
| TWN-MAP-04 | The system **should** accept point clouds (LAS/LAZ, E57, PLY), e.g. from LiDAR scans or phones with depth sensors. |
| TWN-MAP-05 | The system **may** import existing BIM/CAD models (IFC, glTF, OBJ). |

#### Pipeline

```mermaid
flowchart LR
    U[Upload] --> V[Validate + extract metadata]
    V --> P{Input type}
    P -->|Floor plan| FP[Vectorize plan<br/>walls, doors, rooms]
    P -->|Photos / video / drone| SFM[Structure-from-Motion<br/>camera poses + sparse cloud]
    SFM --> MVS[Dense reconstruction<br/>mesh + texture]
    P -->|Point cloud| PC[Clean + mesh]
    FP --> ALN[Align to building frame<br/>scale, floors, georeference]
    MVS --> ALN
    PC --> ALN
    ALN --> SEG[Semantic layer<br/>floors, rooms, zones]
    SEG --> OPT[Optimize for web<br/>LOD, Draco/meshopt, tiles]
    OPT --> PUB[Publish new model version]
```

| ID | Requirement |
|---|---|
| TWN-MAP-10 | Reconstruction **shall** run as asynchronous jobs. The portal shows job progress, logs and failures. |
| TWN-MAP-11 | Every building **shall** have one **building coordinate frame** (metres, Z up, origin set per building). It **should** be georeferenced (WGS84 anchor + heading) when GPS data is available. |
| TWN-MAP-12 | Models from different sources (plan, drone, interior) **shall** be aligned in this frame. Automatic alignment **should** be attempted; manual alignment (move, rotate, scale, point pairs) **shall** be possible in the portal. |
| TWN-MAP-13 | The model **shall** be split into **floors**, and floors into **rooms/zones** with names and IDs, so events can be linked to "Floor 2 / Server room". |
| TWN-MAP-14 | Building models **shall** be versioned. Publishing a new version **shall not** interrupt live viewing. Viewers switch to the new version on reload or when prompted. |
| TWN-MAP-15 | Published models **shall** be optimized for the browser: levels of detail, compressed geometry, and a target of **≤ 50 MB initial download** for a typical building. Larger sites are streamed as tiles. |
| TWN-MAP-16 | When fixed surveillance cameras are part of the reconstruction, their **pose and intrinsics** (from SfM) **should** be written to `sensor-registry`. This gives the calibration needed to project detections into 3D. |
| TWN-MAP-17 | Users **shall** be able to correct the model in the portal: edit room outlines, rename zones, set floor heights, mark areas as restricted. |

### 4.2 Sensors in the twin

| ID | Requirement |
|---|---|
| TWN-SEN-01 | Each sensor **shall** have a pose in the building frame (position + orientation) and a link to a floor/room. |
| TWN-SEN-02 | Cameras **shall** have intrinsics and extrinsics so the system can compute their field of view and project image detections into the building. |
| TWN-SEN-03 | Sensors **shall** be placed by drag and drop in the 3D viewer, or imported in bulk (CSV/JSON). |
| TWN-SEN-04 | Each sensor **shall** report a health status (`online`, `degraded`, `offline`, `tampered`) derived from heartbeats. |

### 4.3 Live state (soft real-time)

`twin-state` turns the incoming stream of sensor events and detections into the world state of each site.

| ID | Requirement |
|---|---|
| TWN-RT-01 | End-to-end latency, from the sensor event reaching `sensor-ingest` to the update rendered in the browser, **shall** be **≤ 500 ms at p95** and **≤ 1 s at p99** under nominal load. |
| TWN-RT-02 | Tracked objects **shall** be updated at **≥ 5 Hz** in the viewer when the source supports it. The client interpolates between updates for smooth motion. |
| TWN-RT-03 | Updates that miss their deadline **shall** be dropped in favour of newer ones (latest-value semantics per object). They **shall not** pile up in queues. Every event is still stored by `history-service`. |
| TWN-RT-04 | 2D camera detections **shall** be projected into 3D using the camera calibration and the floor geometry (ground-plane intersection). The result carries a position uncertainty. |
| TWN-RT-05 | Detections from several sensors of the same object **should** be fused into one track with a stable ID (e.g. Kalman filter + association, re-identification when available). |
| TWN-RT-06 | The world state **shall** derive zone-level events: entering or leaving a zone, presence in a restricted zone, loitering, occupancy count per room. |
| TWN-RT-07 | Every update **shall** carry the event timestamp, the processing timestamp, and a monotonically increasing per-site sequence number. |
| TWN-RT-08 | The viewer **shall** visibly mark stale data (e.g. a track not updated for > 2 s, or a sensor offline). |
| TWN-RT-09 | `twin-state` **shall** be horizontally scalable by sharding sites across replicas. When a replica is replaced (update, crash), another rebuilds the site state from the latest snapshot plus bus replay within **10 s**. |
| TWN-RT-10 | Target capacity per site: **≥ 500 sensors**, **≥ 200 concurrent tracks**, **≥ 50 concurrent viewers**. Capacity per cluster scales with the number of replicas. |

#### Realtime protocol (browser ↔ `realtime-gateway`)

- Transport: WebSocket (JSON at first; a binary encoding such as MessagePack or Protobuf can be negotiated later).
- On connect, the client subscribes to a site (and optionally floors), and receives a **snapshot** with a sequence number.
- After that, the client receives **deltas** (`track.upsert`, `track.remove`, `sensor.status`, `zone.event`, `alarm.raise`, …), each with a sequence number.
- On reconnect, the client sends its last sequence number. The gateway resumes from it, or sends a new snapshot when the gap is too old (`UPD-07`).
- Before shutting down, the gateway sends a `reconnect` message so clients move to another replica without a gap (`UPD-04`).

### 4.4 Web portal and 3D viewer

| ID | Requirement |
|---|---|
| TWN-UI-01 | The portal **shall** run in current desktop browsers (Chrome, Edge, Firefox, Safari) with WebGL 2, and **should** work on tablets. No plugin or install. |
| TWN-UI-02 | The viewer **shall** render the building model with orbit, pan and zoom, plus a top-down 2D mode. |
| TWN-UI-03 | The viewer **shall** allow showing a single floor or cutting the building open, so interior floors are visible. |
| TWN-UI-04 | Sensors **shall** be shown as icons by type and status. Cameras **shall** show their field of view as a frustum or floor footprint. |
| TWN-UI-05 | Tracked objects **shall** be shown as markers by class (person, vehicle, …) with an optional short trail. Selecting one shows its details and the sensors that see it. |
| TWN-UI-06 | Alarms and zone events **shall** be listed in a side panel and highlighted in the 3D view. Clicking an event moves the camera to its location. |
| TWN-UI-07 | Selecting a camera **should** open its live stream, or the frame linked to a detection. |
| TWN-UI-08 | A **timeline** **should** allow replaying the past state of a site (data from `history-service`). |
| TWN-UI-09 | The portal **shall** include the mapping workflow: upload sources, follow reconstruction jobs, align models, edit floors/rooms, place sensors. |
| TWN-UI-10 | The viewer **shall** keep **≥ 30 FPS** on a mid-range laptop with 200 tracked objects visible. |
| TWN-UI-11 | The UI **shall** show the connection state (live / reconnecting / offline) and never show stale data as live. |

---

## 5. Core data model (draft)

```text
Tenant ─┬─ Site ─┬─ Building ─┬─ BuildingModelVersion (assets in object storage)
        │        │            └─ Floor ── Zone/Room (polygon, height, tags: restricted, …)
        │        ├─ Sensor (type, pose, calibration, floor_id, zone_id, status)
        │        └─ ReconstructionJob (inputs, status, logs, output version)
        └─ User / Role bindings

Event streams (bus):
  sensors.<site>.raw          normalized sensor events and detections
  twin.<site>.delta           world-state changes (tracks, sensor status, zone events)
  twin.<site>.snapshot        periodic full state, for fast recovery
  alarms.<site>               alarms that need operator attention
```

All event payloads are defined as versioned schemas (JSON Schema or Protobuf) in `schemas/`. Consumers **shall** ignore unknown fields (`UPD-05`).

---

## 6. Proposed repository layout

```text
heimdall/
├── services/
│   ├── sensor-ingest/
│   ├── sensor-registry/
│   ├── map-service/
│   ├── reconstruction-workers/
│   ├── twin-state/
│   ├── realtime-gateway/
│   └── history-service/
├── web/portal/                 # SPA + 3D viewer
├── schemas/                    # API and event schemas (single source of truth)
├── deploy/
│   ├── helm/                   # one chart per service + umbrella chart
│   └── local/                  # kind/k3d or compose setup
├── docs/adr/                   # architecture decision records
└── tools/                      # infra inventory, sensor simulators, load tests
```

---

## 7. Roadmap (suggested order)

1. **Skeleton**: repo layout, CI building container images, Helm umbrella chart, local cluster, one dummy service deployed with rolling updates (validates `UPD-*` early).
2. **Map from floor plans**: `map-service` + floor plan import + extrusion + basic web viewer.
3. **Live state, end to end**: sensor simulator → `sensor-ingest` → `twin-state` → `realtime-gateway` → markers in the viewer. Measure `TWN-RT-01`.
4. **Camera projection**: sensor placement and calibration, 2D → 3D projection of detections.
5. **Photo / drone reconstruction**: COLMAP/OpenMVS workers, alignment UI.
6. **History and replay**, zone rules, alarms.
7. **Hardening**: canaries, multi-tenancy, GDPR controls, load tests.

---

## 8. Open questions

- **Deployment model**: hosted SaaS (multi-tenant cluster), on-premises per customer, or both? This affects tenancy, GPU availability for reconstruction, and edge connectivity.
- **Detection source**: do cameras or edge boxes already produce detections (e.g. ONVIF analytics, an existing detector), or should Heimdall include a detection service?
- **Latency target**: is 500 ms p95 enough, or do some use cases need faster updates?
- **Scale**: expected number of sites, sensors per site, and concurrent viewers?
- **Offline edge**: should a site keep working (local twin and viewer) when its link to the cluster is down?
- **Video**: integrate with an existing VMS for live streams and recordings, or build that later?

## License

See [LICENSE](LICENSE).
