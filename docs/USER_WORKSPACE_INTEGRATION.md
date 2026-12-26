# Kingdom user workspace — integration map

**Status:** Architecture mapping and proposed UI composition. This is not proof that every listed contract is currently implemented.

## Integration rule

The user workspace is the product surface over Kingdom. Existing backend/runtime components remain the source of truth. Reuse the current API, events, task records, storage and native lifecycle; do not create a competing controller, scheduler, authorization authority, model registry or evidence store.

## Existing repository surfaces

| Existing area | Current source locations | Product responsibility |
|---|---|---|
| Web UI | `frontend/src` | Navigation, responsive screens, view models and user interactions |
| API and startup | `backend/main.py`, `backend/api.py` | Existing HTTP routes and app lifecycle |
| Runtime tasks | `backend/runtime` | Task lifecycle and existing execution flow |
| Persistence | `backend/storage` | Durable task state and retained records |
| Cluster/device layer | `backend/cluster` | Device identity, connectivity, leases and worker observations |
| Models/integrations | `backend/models`, `backend/integrations` | Configured model providers and tool integrations |
| Events | `backend/events/event_bus.py` | Existing state-change notifications |
| Desktop | `desktop` | Electron shell and packaged local runtime |
| Mobile | `apps/mobile` | Companion client, reachable-server connection and pairing UX |

Treat these paths as discovery starting points. Before implementation, inspect the actual route, service and caller in the target commit; do not infer a usable API from a folder name.

## Supplied app ideas mapped into Kingdom

| Idea from the supplied app | Product surface | Existing connection |
|---|---|---|
| Resource dashboard | Home / Devices | Current device observations and scheduler/resource state |
| Device cards | Devices | Existing node registry and heartbeat/availability observations |
| Agent roster | Agents | Existing agent registry and task assignments |
| Task queue | Tasks | Existing task lifecycle and runtime entry points |
| Workstation profile | Workspace settings | Existing task/model/resource configuration where supported |
| Model selector | Models / task creation | Existing model configuration, model registry and router |
| Capability summary | Agent details / approval context | Existing capability descriptions surfaced in plain language |
| Desktop takeover | Task live handoff | Existing desktop/workspace interaction boundary, where implemented |
| Receipts and results | Task result | Existing task result/evidence records |
| Memory scopes | Memory / Projects | Existing memory and knowledge mechanisms |
| Usage ledger | Usage | Existing local resource accounting and actual provider-cost records |
| Routines | Automations | Existing automation/task scheduling capabilities |
| Templates | Agent presets | Existing templates or agent definitions |

## Ownership of state

The browser may keep transient presentation state such as filters, selected tabs and expanded cards. It should not become authoritative for task status, device health, model qualification, assignment, resource reservation, approvals or receipts. Display the backend's last-update timestamp and preserve explicit `unknown` and `stale` states.

## Suggested product composition

- Build a small frontend view-model layer over existing API responses where normalization is needed.
- Reuse existing event/polling mechanisms for live updates; do not add a new event bus only for the dashboard.
- Keep UI labels decoupled from existing API/database identifiers so terminology can improve without a risky data migration.
- Display actual installed/discovered models only. A configured name is not proof of installation or benchmark qualification.
- Distinguish a physical device from the agent processes assigned to it.
- Use the same task identity and result history across web, desktop and mobile.
- Provide graceful reconnect behavior and make stale state visible rather than showing optimistic live counters.

## Model and device presentation

Present lightweight, standard and interactive resource profiles as user-friendly choices only where the runtime supports them. Show why a model was selected using available evidence such as capabilities, benchmark results, latency and resource use. If data is unavailable, say so. Keep local inference separate from paid external-provider use.

The first deployment may have one controller and one or more worker devices, but the product vocabulary and UI must support arbitrary user device names and additional computers. Do not hard-code a particular machine topology into UI logic.

## Integration sequence

1. Inventory existing frontend routes and backend endpoints at the implementation commit.
2. Map each target screen to a confirmed endpoint/event and identify missing data.
3. Add typed view models and loading/empty/offline/stale states.
4. Connect one end-to-end task journey without changing runtime ownership.
5. Expand to devices, agents, results, models, memory, automations and usage.
6. Validate responsive web, desktop shell and mobile companion against the same task records.

No runtime endpoint, event name or database migration is asserted here unless confirmed in source during the implementation step.
