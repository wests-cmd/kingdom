# Whole-project coherence programme (v1.3 development)

Baseline: `49ccc59b6782711da626bf861d9fa1e11e0c89fa`. Stable v1.2.11 remains untouched. This plan is not completion evidence. Extend the existing [completion ledger](completion-evidence.json) and [continuous completion directive](KINGDOM_CONTINUOUS_COMPLETION.md), not a parallel tracking or authorization system.

## Invariants

One product boundary and authority; one durable objective lineage; existing task repository and scheduler; no model self-grant; no replay of uncertain effects; independent acceptance and provenance; authorized clients use versioned contracts; installed evidence is distinct from CI; no mandatory LifeOS/Herdr dependencies. Multiple planners, adapters and observation runners may exist but cannot become independent execution authorities.

## Execution sequence and acceptance

| Slice | Existing ownership / interfaces to review | Ledger gate |
|---|---|---|
| Inventory | README, architecture, AGENTS, all routes, imports, dependency manifests, migrations, installer and release workflows; trace actual callers and flag unused code before removal | COHERENCE-01 through 09 |
| Runtime | request_service, tasks, repository, missions, agent_sessions, harnesses, work_programmes, scheduled_runner, API | COHERENCE-01 |
| Authority | security, approvals, runtime policy, cluster identity, leasing, tool executor, external integrations | COHERENCE-02 |
| Intelligence | commander, missions, mission_acceptance, work_programmes, independent contract catalog; LifeOS-inspired desired-state criteria and anti-criteria | COHERENCE-03 |
| Adapters | models/service, profiles, capacity, integrations, MCP, harnesses, skill grants; verified capability and fallback | COHERENCE-04 |
| Fleet | scheduler, node registry, topology, task leasing, supervisor, persistent harness identity; Herdr-inspired observed activity and resync | COHERENCE-05 |
| Knowledge | memory, vault sync, ingestion, portable skills, trust and quarantine | COHERENCE-06 |
| Improvement | self_build_guard, work programmes, remote build, patch acceptance, existing workshop; independent promotion | COHERENCE-07 |
| Clients | authenticated API, desktop, frontend, mobile, Centipede protocol; connection lifecycle and stale status | COHERENCE-08 |
| Delivery | desktop launcher/updates, Docker, scripts, native/mobile builds, release assets and installed security | COHERENCE-09 |
| Observability | existing health readiness, system metrics, node state and heartbeat projections | OBS-01 |

For each slice trace front door -> owner authorization -> durable operation -> placement -> effect -> receipt -> projection -> recovery. Record missing links and test the full journey. Reuse existing code first; consolidate or retire a duplicate only after caller and data migration analysis. Run regression, adversarial, restart and contract tests before advancing. A ledger row may be VERIFIED only when its dependencies are verified and immutable evidence exists. Source tests alone cannot certify physical tests. Q-Man challenges proof; D-Man challenges failure boundaries. The same ledger and CI validator apply across workstreams. Prioritize regressions, P0 then dependency-unblocking P1; if external evidence is blocked, record it and proceed with independent source work.

## Initial audit (not exhaustive)

The baseline has 1,113 tracked blobs, 315 backend files, 154 frontend files, 230 test files, 198 docs, 86 app files, 51 scripts and 21 desktop files. Startup has a central application supervisor and multiple specialized review runners. Keep that supervision boundary; inspect runners for overlapping execution and resource admission, do not infer duplicates from file names. Unified work projection observes four repositories, not the full programme/automation/fleet lifecycle. Mission acceptance progress is retained state, not independent outcome proof. At the baseline commit, direct admission and native harness reconnect were incomplete; the direct retry sub-slice has since advanced as recorded below, while native harness reconnect remains open. Eight installed-security gates remain untested. The baseline ledger validator allowed a security-ready classification without other P0/P1 requirements and allowed verified claims with unresolved dependencies; the current validator rejects both conditions without changing existing evidence statuses.

### Source progress since baseline (2026-11-30)

- **Direct admission / COHERENCE-01:** The existing `DirectAdmission` binds a deterministic task ID to authenticated owner, route (`task` or `harness`) and caller idempotency key, then binds a canonical intent fingerprint. Reusing a key for changed intent conflicts rather than creating a second operation. The existing task row remains the durable binding; harness retries return the retained child and preserve the original approval/receipt state across controller restart.
- **Browser and SDK retry identity:** PR #217 adds per-tab `sessionStorage` retry identity for direct task, desktop action and harness forms. It stores only the opaque intent hash, idempotency key and timestamp—not prompts or attachments; it snapshots/canonicalizes the submitted JSON before hashing, retains the key on ambiguous transport or malformed responses, and clears it only after a durable task ID. The Python SDK exposes caller-retained keys for task and harness submissions. Exact source tests and hosted native artifacts are recorded in the `COHERENCE-01` ledger evidence.
- **Limits:** Browser retry protection is same-tab only; it is not cross-tab coordination, and clearing browser session storage loses the local retry key. Non-browser clients must retain and supply their own key; `submit_task` without a key remains backward-compatible but is not retry-safe. This does not prove every conversation, agent, mission, schedule, MCP, CLI and mobile front door has identical lineage, nor does it prove an installed physical tool effect and receipt survive reboot. Keep `COHERENCE-01` `IN_PROGRESS`.
- **Network responsiveness / MESH-01:** PR #216 moved blocking synchronous SQLite/registry/receipt work off the asynchronous mesh refresh, reconnect and peer-analysis paths, including first-use worker initialization and signed RPC acceptance. `tests/test_mesh_async_storage.py` exercises event-loop responsiveness while storage calls block. Exact backend and native workflows passed on `8c1f1f63a8ccde26891ee31af0f87cde80c531f8`; partial artifact digests are recorded in the `MESH-01` ledger evidence.
- **Limits:** These hosted tests address the observed pre-request event-loop stall; they do not certify a physical three-node LAN, installed revocation/re-enrollment, offline recovery, or the bounded synchronous RPC application handler after network receipt. Keep `MESH-01` `IN_PROGRESS`.
- **Evidence classification:** The ledger records exact source commits, CI runs and package digests as partial source/build evidence. No row is promoted to `VERIFIED`; CI packages are not physical installation, model qualification or multi-computer acceptance.
- **Diagnostic truth / OBS-01:** The previous `/system/check` hardcoded runtime readiness, `/diagnostics/full-scan` substituted 2 GiB when memory telemetry was unavailable, and node discovery treated presentation labels such as `idle` as connected. The candidate now reuses `/health/ready`, preserves unavailable measurements as `null`, and counts only `CONNECTED` nodes with a heartbeat in the preceding 60 seconds. A registry read failure is `FAIL`, not an empty successful inventory.
- **Limits:** These are point-in-time diagnostics, not a resource reservation, signed remote attestation, model-fit measurement or physical fleet-security proof. The 60-second heartbeat window must remain aligned with the existing stale-heartbeat policy.
## Acceptance campaign

One supported clean machine installs from published artifact; owner authenticates, configures a real model and submits a measurable objective. Prove task/approval/lease lineage, tool effect, independent receipt and UI refresh across all supported front doors. Connect a second approved Knight; test overload, connection loss, reconnect, controller/worker reboot, duplicate requests, stale leases, revocation, emergency stop, corrupted receipt and failed update/rollback. Test knowledge upload/retrieval and scoped skills across clients. Run a bounded self-improvement task against an isolated candidate and prove independent rejection of weakened tests and protected-policy edits. Record exact immutable revisions, artifact hashes, commands, actual outcomes, environments and remaining limitations. No signed package or real physical/model acceptance is inferred from CI.

### Client coherence slice

The existing desktop realtime client now owns at most one socket and retry timer, disposes both on authentication lifecycle cleanup, ignores obsolete callbacks and isolates event subscribers. On successful attachment the UI triggers the existing shared data refresh to reconcile durable snapshots. This is reconnect reconciliation, not guaranteed event delivery or persistent external agent-session support. Existing HTTP authorization and event bus remain authoritative; tests cover reconnect, stale callbacks, duplicate connections, cleanup and observer errors.
