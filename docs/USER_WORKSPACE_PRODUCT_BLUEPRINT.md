# Kingdom user workspace — product blueprint

**Status:** Product design proposal. This document does not claim the listed screens or workflows are already implemented.
**Product identity:** Keep the existing Kingdom name and repository identity. The uploaded app is a source of interaction ideas, not a separate product identity or mandatory dependency.

## Product promise

Give a person or team one understandable place to describe work, see which agent and device are doing it, make decisions that require them, and inspect the result. The default experience should feel like a practical workspace. Infrastructure detail remains available without being required for ordinary use.

## Product vocabulary

| User-facing term | Meaning | Existing Kingdom concept |
|---|---|---|
| Project | A bounded area of work and its context | Existing project/workspace context |
| Task | A request with a goal and expected result | Mission / task |
| Agent | A software worker assigned to work | Apprentice / agent |
| Device | A physical computer that provides resources | Knight / node |
| Workspace | Task-scoped working context and files | Mission workspace / workstation |
| Model | A local or configured remote inference option | Model registry / provider |
| Approval | A decision presented to the user | Existing approval flow |
| Evidence | Result, receipt, artifact and execution history | Existing task evidence |
| Memory | Reusable context with a visible scope | Existing knowledge and memory |
| Automation | A recurring or event-triggered task | Routine |
| Agent preset | A reusable role or setup | Template |
| Usage | Resource use and any actual provider spend | Ledger / resource accounting |
| Connections | User-configured external integrations | Existing integrations and connection settings |

This is a presentation vocabulary, not a schema migration. Preserve existing identifiers, API contracts, database records and compatibility until a separately tested migration is approved. Do not expose legacy terminology in primary navigation where a clear user term is available.

## Main navigation

1. **Home** — what is running, what needs attention, device availability and recent results.
2. **Projects** — project files, context, model preferences and scoped memory.
3. **Tasks** — create, queue, pause, resume, cancel and review work.
4. **Agents** — roles, assignments, capabilities, model and current activity.
5. **Devices** — connected computers, health, available resources and active assignments.
6. **Models** — discovered models, capability evidence, benchmarks and routing preferences.
7. **Memory** — searchable context with clear project/task scope and provenance.
8. **Automations** — schedules, triggers, run history and pause/resume controls.
9. **Usage** — CPU, memory, storage, local inference and actual external-provider cost.
10. **Activity** — task transitions, approvals, handoffs and results.
11. **Settings** — account, connection preferences, devices and advanced options.

## Home screen

Answer five questions immediately: What is running? Which devices are available? What needs my attention? What finished recently? Am I near a resource or spending limit?

Use a compact summary, current-task timeline, device availability panel, approvals panel and recent-results list. Every number needs a source and a last-updated time. Unknown or stale values must be labeled as such. Hide money when no paid provider cost exists; never imply that local compute is a monetary charge.

## Task lifecycle

Present one consistent lifecycle: `Draft → Ready → Waiting for approval → Running → Needs input / Review → Completed`. Alternative terminal states are `Cancelled` and `Failed`. `Paused` is available only where the runtime has a valid pause/checkpoint behavior.

Task creation should collect the goal, expected deliverable, project/context, optional priority/deadline, resource profile, model preference and recurrence request. Show a plain-language execution summary before the task begins. Do not display a task as complete merely because an agent stopped, a process exited or a progress animation finished.

## Separate agents from devices

A device is hardware. An agent is software work. Several agents may use one device only as admitted capacity permits; an agent assignment is not a device identity. Device views show user-defined display name, online/offline/stale state, CPU/memory/storage availability, installed model inventory, active assignments and last contact. Agent views show role, project, task, selected model, granted capabilities, current state and next expected action.

The interface must use generic device names and roles so a new user can register their own computer(s). Do not bake any owner's hostnames, IP addresses, usernames or home paths into product examples.

## Live handoff

Keep interactive desktop handoff as an optional task surface. Most tasks should not open a desktop. When a person takes control, show which task the session belongs to, what is waiting for them, and an explicit way to hand control back. The task activity history should record the handoff and return. Never present a static preview or mocked desktop as a live session.

## Results and evidence

A result page should include a readable summary, output files, execution timeline, actual model/device used, tools used, available receipts and clear warnings. Distinguish `Completed`, `Completed with warnings` and `Not verified`. Missing evidence stays visible; the UI must not manufacture a successful result.

## Experience modes

- **Standard:** plain-language task creation, recommended routing, understandable approvals and clear results.
- **Power:** model choice, resource profile, device preference, scoped memory and automation controls.
- **Admin:** detailed fleet status, diagnostics, deployment state and evidence.

Modes change information density, not the source of truth or who is allowed to make a decision.

## Interaction and accessibility expectations

- Responsive from narrow phone layouts to desktop; no critical action should require horizontal scrolling.
- Keyboard navigation, visible focus, semantic labels, screen-reader names and clear error announcements.
- Empty, loading, offline, stale, retrying, failed and permission-needed states are designed—not left as blank panels.
- Destructive or externally consequential actions have clear consequences and a way to cancel before submission.
- Prefer plain-language descriptions; expose technical detail progressively.
- Keep the interface calm: one primary action per view, meaningful status hierarchy and no decorative metrics without provenance.

## Scope boundary

The product surface consumes existing Kingdom APIs and runtime state. It must not create a second task engine, controller, scheduler, model registry, persistence authority or usage ledger. All claims in this document are proposals until their exact user journeys are implemented and tested.
