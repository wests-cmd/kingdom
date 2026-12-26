# Kingdom user workspace — acceptance journeys

**Status:** Proposed acceptance journeys. Each must be connected to real Kingdom behavior before being reported as implemented.

## Journey 1 — First launch and orientation

A new user opens Kingdom and sees a concise home screen explaining Projects, Tasks, Agents and Devices. Empty states explain how to get started. The user can inspect the current device status without knowing internal infrastructure terminology.

**Accept when:** navigation is understandable at a narrow and desktop viewport; no fabricated device, model or task appears; missing configuration is explained with a useful next step.

## Journey 2 — Create and follow a task

The user creates a task with a goal, expected deliverable and project. Kingdom presents a readable summary of the planned work and any decisions that need the user. The task appears in the queue and progresses using actual runtime state.

**Accept when:** the same durable task can be found after refresh/reconnect; statuses reflect real backend transitions; failure and cancellation remain visible; no UI-only success can be mistaken for execution.

## Journey 3 — Inspect an agent and its device

The user opens an agent to see its current task, role and available capabilities, then opens the physical device to see resource availability and current assignments.

**Accept when:** agents and devices are separate entities; multiple agents can be shown on one device without confusing their identities; stale/offline state is explicit; displayed capacity is sourced from current observations.

## Journey 4 — Review a completed result

The user opens a completed task and sees its summary, output files, timeline, model/device information and available evidence. Warnings and missing evidence are not hidden.

**Accept when:** result details match the stored task record; incomplete evidence is labeled; a stopped process or preview state cannot be presented as completed.

## Journey 5 — Choose or understand a model

The user selects automatic routing or a discovered model. The interface explains the reason for the selection and shows which capability/benchmark data is known.

**Accept when:** unknown metadata remains unknown; unavailable models are not shown as installed; local inference and external-provider cost are distinct; model selection does not imply that a task has run.

## Journey 6 — Take over an interactive session

A task that requires visual interaction can request a handoff. The user sees the task context, opens the associated session, performs the needed interaction and explicitly hands control back.

**Accept when:** the session is visibly bound to the task; the user can cancel or hand back; the activity timeline records the handoff; no live session is implied by a static preview.

## Journey 7 — Recover from an unavailable device

A device loses contact while work is active. Kingdom shows the last update, marks the device stale/offline and explains whether the task is waiting, recoverable or failed according to actual runtime state.

**Accept when:** the UI does not treat an old heartbeat as current; task state is consistent after reconnect; repeated retries do not create duplicate tasks.

## Journey 8 — Manage an automation

The user creates or pauses a recurring workflow, inspects its run history and opens the result of a particular run.

**Accept when:** schedule details are legible; paused and failed runs are distinct; run history links to the actual task/result; a scheduled definition is not described as a successful execution.

## Cross-journey quality gates

- Test all user journeys on the exact candidate commit, not a different local build.
- Verify loading, empty, stale, offline, failed and reconnect states.
- Verify keyboard-only use and semantic screen-reader labels.
- Verify mobile-width and desktop-width layouts.
- Check that all displayed counters and status labels have a traceable source and update time.
- Capture real test evidence and record environment, command, expected result and actual result.
- Mark unsupported or unimplemented flows as `PLANNED` or `BLOCKED`, never as complete.
