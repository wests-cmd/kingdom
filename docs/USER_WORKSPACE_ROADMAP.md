# Kingdom user workspace — implementation roadmap

**Status:** Ordered proposal. No phase below is claimed complete by this document.

## Phase 0 — Source and contract inventory

Inspect the exact implementation branch. Inventory frontend routes, navigation, API request/response models, task lifecycle, device observations, event subscriptions, model metadata, result/receipt views, desktop shell and mobile companion. Mark each screen element as existing, incomplete, absent or unverified.

**Exit:** a route-to-source map and a list of confirmed backend data sources. No duplicate service or endpoint is introduced.

## Phase 1 — Product language and navigation

Add the user-facing vocabulary (Project, Task, Agent, Device, Workspace, Model, Approval, Evidence, Memory, Automation, Usage and Connections). Update navigation labels and helper copy while preserving current internal identifiers and existing route compatibility.

**Exit:** primary navigation is coherent; old route links still work; documentation and UI terms agree.

## Phase 2 — Home and task journey

Compose the home summary from actual task, device, approval and result data. Improve task creation, task detail, timeline, empty/loading/error/stale states and result inspection.

**Exit:** Journey 1, 2 and 4 pass against real API/runtime state; no mock values enter production views.

## Phase 3 — Agent and device views

Separate agent information from physical-device information. Surface current assignments, last contact and available resource observations with explicit unknown/stale handling.

**Exit:** Journey 3 and 7 pass; a device outage does not create false success or duplicate work.

## Phase 4 — Models, memory and automations

Present discovered models and available benchmark evidence, scoped memory, automation schedules and run history. Reuse the existing model, memory and scheduling implementations.

**Exit:** Journeys 5 and 8 pass; actual run/result records are linked and unknown model capability is not inferred.

## Phase 5 — Desktop and mobile continuity

Make the same task identity and result history understandable in web, desktop and companion layouts. Add task-bound live handoff only where the current desktop/runtime path supports it.

**Exit:** Journey 6 passes on a supported platform; responsive/mobile states are tested; unsupported platform claims remain explicit.

## Phase 6 — Product quality and performance

Measure first-load performance, task list rendering, reconnect behavior, memory use and resource-meter refresh overhead on supported devices. Remove redundant frontend requests and heavy UI dependencies only where a measured improvement is shown.

**Exit:** before/after measurements on the same environment; keyboard and screen-reader acceptance; narrow viewport and degraded-network checks.

## Delivery rules

- Work in one reviewable vertical slice per branch/PR.
- Reuse current service boundaries and data models.
- No broad rename, database rewrite or parallel controller for presentation-only improvements.
- Keep the published stable release unchanged until separately authorized release gates pass.
- Do not claim app functionality from docs, screenshots, mocked state or a successful frontend build alone.
- Keep product design, source-tested implementation, integration-tested behavior and installed-platform evidence distinct.
