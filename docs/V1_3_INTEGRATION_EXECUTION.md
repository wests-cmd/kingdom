# v1.3.0 integration execution plan

Status: implementation plan for the current v1.3.0 development line. This document does not certify a release and does not replace the project completion ledger.

## Purpose

Move Kingdom forward by reconnecting and completing existing components. Prefer integration and acceptance evidence over parallel replacement systems. Keep published v1.2.11 stable and unchanged. Keep v1.3.0 as an opt-in development line until its end-to-end gates pass.

## Current verified baseline

- The existing v1.3.0 pull request is #200, from `feat/v1.3.0-unified-runtime-model-matrix` to `main`.
- PR #200 is a draft. Its description explicitly says the work is a first implementation slice, not a complete redesign or release-ready candidate.
- The uploaded `kingdom-source.zip` contains 1,298 entries. It shares many files with PR #200 but also contains local-only changes. It is a source snapshot, not a Git history bundle.
- On the uploaded snapshot, the focused local test command below passed: 65 tests.
- A neighboring local test batch passed 86 tests and had one environment failure in the PDF attachment test because the installed `pypdf` package did not expose `apply_configuration`. Re-run after the development environment is aligned; do not count this as a product pass or silently change an unrelated dependency.
- No live three-tier model matrix, physical Laptop 2 ↔ DT1 mission, or full end-to-end release acceptance has been performed in this review.

Focused local test command:
```bash
python -m pytest -q tests/test_direct_admission.py tests/test_durable_task_admission.py tests/test_fleet_heavy_admission.py tests/test_model_matrix.py
```

## Integration ownership

These are functional ownership areas, not new standalone teams or duplicate services.

| Area | Accountable responsibility | Deliverable |
|---|---|---|
| Runtime integration | Runtime integrator | One request-to-result flow through the existing API, planner, admission, worker and result repositories |
| Model execution | Model-lab owner | Controller-issued reservation path, followed by three real local model-tier reports against the exact candidate |
| Distributed work | Cluster integrator | Dependency-aware multi-machine execution with explicit assignment, progress, result return and interruption handling |
| Persistence and recovery | Runtime persistence owner | Durable job identity, restart reconciliation, idempotent resumption and explicit handling of ambiguous results |
| Resource placement | Scheduler owner | Capacity-aware placement, queue reasons, bounded concurrency and measurements on actual machines |
| Product experience | Desktop/mobile owner | One understandable view of goal, assignment, progress, result, evidence and recovery action |
| Release coordination | Release owner | Exact-head CI, installed upgrade/rollback evidence, preview artifacts and reconciled release documentation |

## Dependency-ordered work

### P0 — reconnect the runtime

1. Map the live API request, planner, admission decision, task repository, worker dispatch, result storage and UI projection. Identify the existing authoritative owner for each transition.
2. Use one durable task/admission identity across those components. Preserve existing request, mission, agent-session and task identifiers as lineage; do not create a second scheduler or another competing job database.
3. Ensure every transition is observable: queued, assigned, running, waiting, interrupted, recovery-required, completed, failed or cancelled. A successful API response is not a completed task.
4. Make the existing worker result path return an output reference and an independently checkable acceptance result to the original requester.
5. Exercise retries, repeated submissions, worker loss and controller restart. Ambiguous work must remain visibly unresolved rather than being silently counted as complete.

Acceptance: one real user request is planned, assigned to a real worker, executed, returned to the initiating workspace, and checked against explicit task acceptance conditions. Repeating or interrupting the request does not create untracked duplicate work.

### P0 — complete model qualification prerequisite

1. Keep live matrix execution on HOLD until the runner uses a reservation issued by the authenticated Laptop 2 controller for the exact job and model host.
2. Do not treat a caller-selected database path, offline grading, a simulated adapter or manually fabricated reports as live evidence.
3. Once the controller path is complete, run the six-case suite on three distinct preinstalled local models, one tier at a time.
4. Bind reports to the exact source revision, model identity, host, timing and original run records. Re-run when the source or model changes.

Acceptance: three independently reviewable, passing real-inference reports exist for the exact candidate. Until then the release is not model-certified.

### P1 — prove multi-machine operation

1. Run a dependent multi-step job with Laptop 2 as controller and DT1 as worker.
2. Verify assignment, capacity, progress, output transfer and owner-visible result.
3. Interrupt the worker and controller independently. Verify that the system restores known work and visibly holds uncertain work for review.
4. Repeat with competing jobs and resource pressure. Record actual CPU, memory, available model capacity, duration and completion results.

Acceptance: at least 20 recorded cross-machine scenarios, including interruption and restart cases, with no unexplained lost or duplicated job.

### P1 — reconnect product and release surfaces

1. Run the 15 documented end-user journeys against a built application, not only isolated component tests.
2. Verify that dashboard projections agree with authoritative task detail and persisted state after refresh and restart.
3. Build and exercise the supported desktop packages. Test clean install, upgrade, data preservation and rollback on clean environments.
4. Keep Android/iOS packaging status explicit; do not advertise a platform artifact that has not been built and exercised.
5. Reconcile README, project status, preview notes and release checklist to the same candidate/version facts.

Acceptance: exact-head test evidence, usable installation artifacts for claimed platforms, repeatable upgrade/rollback evidence and no contradictory release status.

## Test and evidence policy

- Separate unit, integration, physical-machine and release evidence.
- Record the exact commit, command, environment, duration, result and artifact for each run.
- A skipped, offline-only, simulated or environment-blocked test is not a pass.
- A test passing on the uploaded local snapshot does not prove the remote PR head passes the same test.
- Do not change unrelated dependencies to conceal an environment failure.
- Run tests against the exact proposed branch head before marking any gate complete.

## Uploaded local snapshot reconciliation

The uploaded source snapshot has local changes not present in the remote PR #200 tree, including changes around:

- `backend/storage/db.py`
- `backend/storage/repository.py`
- `backend/runtime/tasks.py`
- `backend/cluster/task_leasing.py`
- `backend/runtime/engine.py`
- `scripts/model_matrix.py`
- `tests/test_model_matrix.py`
- `backend/storage/resource_admission.py` (local-only file)
- `scripts/reconcile_resource_admission.py` (local-only file)
- `tests/test_fleet_heavy_admission.py` (local-only file)
- `docs/MODEL_MATRIX.md`

These differences must be reviewed as a coherent change set against the current remote branch before importing. Do not cherry-pick isolated files without their schema, repository, runtime and regression-test dependencies. The local focused tests are evidence about the uploaded snapshot only; they are not CI evidence for this branch.

## Merge and promotion

- Work on feature branches and use pull requests.
- Keep PR #200 draft until the runtime integration and required acceptance evidence are complete.
- This follow-on branch is intended to feed the existing v1.3.0 development branch; it is not a direct stable-release change.
- Do not merge to `main`, tag v1.3.0, or publish preview installers while required gates are missing or failed.
- Keep v1.2.11 stable artifacts and update behavior unchanged.
- Before promotion, compare the exact PR head with its base, run all required CI and end-to-end acceptance, review the changed files, and retain the resulting evidence.

## First execution milestone

The first implementation milestone is not another dashboard or agent. It is one observable, recoverable, real multi-machine task end to end, plus a controller-issued model reservation that safely enables the live model matrix. All later polish depends on these two flows being real and repeatable.
