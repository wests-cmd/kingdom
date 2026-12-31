# Kingdom 100-Case Release Acceptance Plan

**Plan ID:** `KINGDOM-ACCEPTANCE-100`  
**Minimum:** 100 distinct acceptance scenarios, plus the disconnected Linux VM run and the separate two-VM isolated-network run.  
**Status:** Test plan and provisional source mapping; **no test in this plan is represented as passed**.  
**Plan date:** 2026-12-30

## Release rule

A release is not accepted because pytest reports a large number of passing unit tests. Each scenario must prove the advertised user-visible or operational behavior, on the exact candidate commit, with reproducible evidence. A source test reference is a candidate mapping—not an execution result. The existing `docs/completion-evidence.json` remains the authority for the independent installed-security and whole-project completion claims; this plan does not replace it.

Coverage inventory at creation:

- `63` cases have a likely existing source-test/runner mapping.
- `18` cases need a dedicated automated assertion or a clearer direct mapping.
- `19` cases require an installed artifact, isolated VM, or physical device observation.

Every case starts with an empty `evidence` array. Do not change a case to PASS/VERIFIED merely because its referenced file exists or CI is green.

## Ten acceptance groups

### Installation and startup

| ID | Acceptance scenario | Mapping | Existing source candidates | Limitation / next proof |
|---|---|---|---|---|
| ACC-001 | Install from a clean machine with no previous Kingdom data | EXTERNAL_REQUIRED | `tests/test_release_installation_contract.py::test_clean_machine_startup_contract`<br>`scripts/smoke_native_installer.py` | The source contract is not a clean-host installation receipt; run the packaged installer on a disposable machine. |
| ACC-002 | Install as a normal non-administrator user where supported | GAP | — | Needs native per-platform non-admin installation coverage. |
| ACC-003 | Launch the desktop app without opening a terminal | EXTERNAL_REQUIRED | `scripts/smoke_native_installer.py` | Packaged launch smoke exists; an observed novice workflow on each supported platform remains required. |
| ACC-004 | Confirm the backend starts and binds to the intended local interface | SOURCE_CANDIDATE | `scripts/smoke_native_backend.py` | The native backend smoke checks readiness; run it against the exact release artifact. |
| ACC-005 | Confirm the packaged frontend loads without a development server | SOURCE_CANDIDATE | `scripts/smoke_native_backend.py` | The native backend smoke checks the packaged root page; exact-head execution remains outstanding. |
| ACC-006 | Dashboard correctly displays stopped, starting, running, and failed states | GAP | — | Needs state-transition UI tests driven by real supervisor responses. |
| ACC-007 | Backend startup failure produces a useful error | SOURCE_CANDIDATE | `tests/test_service_supervisor.py`<br>`tests/test_service_supervision_api.py` | Mapped to supervisor/API tests; confirm each required failure mode is asserted. |
| ACC-008 | Stopping Kingdom terminates its processes cleanly | SOURCE_CANDIDATE | `tests/test_service_supervisor.py`<br>`scripts/smoke_native_installer.py` | The packaged installer smoke checks for an orphaned backend after app exit. |
| ACC-009 | Restarting Kingdom does not create duplicate backend processes | GAP | — | Needs repeated native process-launch/restart assertions. |
| ACC-010 | Restart after an operating-system reboot retains configuration and data | EXTERNAL_REQUIRED | `tests/test_installation_lifecycle.py::test_installation_persistence_and_restart`<br>`tests/test_runtime_start_intent.py::test_owner_start_intent_survives_graceful_shutdown_and_explicit_stop` | Source restart coverage exists; an installed reboot test on a supported OS is still required. |

### Offline operation

| ID | Acceptance scenario | Mapping | Existing source candidates | Limitation / next proof |
|---|---|---|---|---|
| ACC-011 | Launch Kingdom with the VM network adapter completely disabled | EXTERNAL_REQUIRED | `scripts/run_offline_vm_acceptance.py` | Requires the disconnected Linux VM runner and a real VM. |
| ACC-012 | Confirm startup does not depend on DNS or external web requests | EXTERNAL_REQUIRED | `scripts/run_offline_vm_acceptance.py` | The runner proves disconnected interfaces/routes; review any application startup network dependencies from observed logs. |
| ACC-013 | Open the local dashboard without internet access | EXTERNAL_REQUIRED | `scripts/run_offline_vm_acceptance.py`<br>`scripts/smoke_native_installer.py` | Packaged dashboard must be exercised inside the disconnected VM. |
| ACC-014 | Run built-in text analysis with no model installed | SOURCE_CANDIDATE | `tests/test_builtin_offline_analysis.py::test_builtin_text_analysis_runs_without_model_provider` | End-to-end runtime task must complete while model inference is forced to fail if called. |
| ACC-015 | Compare text metrics against independently calculated expected results | SOURCE_CANDIDATE | `tests/test_builtin_offline_analysis.py::test_builtin_text_analysis_matches_independent_reference` | Unicode/multiline metrics and digest must match independent stdlib calculations. |
| ACC-016 | Test Unicode and non-English characters | GAP | — | Needs a model-free analysis matrix for combining marks, CJK, RTL, and emoji. |
| ACC-017 | Test maximum permitted text size and reject oversized input | GAP | — | Needs boundary tests against the actual built-in analysis contract. |
| ACC-018 | Confirm SHA-256 output matches an independently calculated digest | GAP | — | Needs a product-level digest workflow and independent expected hash vectors. |
| ACC-019 | Confirm an unavailable cloud provider is never silently selected | SOURCE_CANDIDATE | `tests/test_auto_model_selection.py::test_automatic_requirements_fail_closed`<br>`tests/test_cluster_missions.py::test_unavailable_explicit_worker_never_silently_runs_locally` | Source tests cover fail-closed model/worker selection; offline installed behavior remains to be observed. |
| ACC-020 | Connect to a previously installed local model while external internet remains disabled | EXTERNAL_REQUIRED | `tests/test_ollama_chat.py`<br>`scripts/run_offline_vm_acceptance.py` | Requires model weights preloaded in the VM and an actual local model server; never download during the offline run. |

### Task execution

| ID | Acceptance scenario | Mapping | Existing source candidates | Limitation / next proof |
|---|---|---|---|---|
| ACC-021 | Create a task through the dashboard | SOURCE_CANDIDATE | `tests/unit/test_tasks.py`<br>`tests/test_api.py` | Source/API candidates; add browser-level assertion if the existing tests do not exercise the real dashboard. |
| ACC-022 | Read the task after a backend restart | SOURCE_CANDIDATE | `tests/unit/test_tasks.py`<br>`tests/test_installation_lifecycle.py` | Source persistence candidates; exact restart/task identity must be asserted. |
| ACC-023 | Reject an invalid task request | SOURCE_CANDIDATE | `tests/unit/test_tasks.py`<br>`tests/test_api.py` | Source validation candidates. |
| ACC-024 | Submit a duplicate idempotency key without duplicating its side effect | GAP | `tests/unit/test_tasks.py` | The module is a candidate location, but an explicit duplicate-key side-effect regression has not been mapped. |
| ACC-025 | Cancel a task before execution | SOURCE_CANDIDATE | `tests/test_execution_policy.py`<br>`tests/unit/test_tasks.py` | Cancellation and pending-approval tests exist; exact queued-before-start case needs confirmation. |
| ACC-026 | Cancel a running cooperative task | SOURCE_CANDIDATE | `tests/test_model_offloading.py` | Model slot cancellation exists; task-level cooperative cancellation needs exact assertion. |
| ACC-027 | Verify final task status accurately reflects cancellation | SOURCE_CANDIDATE | `tests/test_execution_policy.py`<br>`tests/test_task_timeline_visibility.py` | Source candidates; also test optimistic UI reconciliation against persisted backend status. |
| ACC-028 | Retry an eligible failed task without duplicating completed work | SOURCE_CANDIDATE | `tests/test_cluster_recovery.py`<br>`tests/unit/test_tasks.py` | Recovery candidates; external side-effect idempotency still needs dedicated coverage. |
| ACC-029 | Verify task events are stored in their proper order | SOURCE_CANDIDATE | `tests/unit/test_events.py`<br>`tests/test_task_timeline_visibility.py` | Timeline ordering and event storage candidates. |
| ACC-030 | Verify an execution receipt is bound to the correct task and result | SOURCE_CANDIDATE | `tests/test_native_peer_analysis.py`<br>`tests/test_cluster_missions.py` | Remote result recomputation and reviewed-plan receipt checks are source candidates. |

### Planning and verification

| ID | Acceptance scenario | Mapping | Existing source candidates | Limitation / next proof |
|---|---|---|---|---|
| ACC-031 | Turn a user goal into a plan | SOURCE_CANDIDATE | `tests/test_planner_routing.py`<br>`tests/test_planning_json.py` | Planning source candidates; add a user-visible workflow acceptance if needed. |
| ACC-032 | Create tasks with dependencies | SOURCE_CANDIDATE | `tests/test_cluster_missions.py` | Verified remote output and dependent-task behavior are represented. |
| ACC-033 | Reject circular task dependencies | GAP | `tests/test_cluster_missions.py` | The module is a candidate location, but a cycle-rejection test has not been identified. |
| ACC-034 | Prevent a dependent task from running before its prerequisite succeeds | SOURCE_CANDIDATE | `tests/test_cluster_missions.py::test_remote_failure_never_releases_dependents`<br>`tests/test_cluster_missions.py::test_verified_remote_output_unblocks_bound_dependency` | Directly mapped source tests; exact-head execution still required. |
| ACC-035 | Re-evaluate approval when the approved plan changes | GAP | — | Needs explicit plan-mutation-after-approval test. |
| ACC-036 | Respect the user's task scope | SOURCE_CANDIDATE | `tests/test_execution_policy.py`<br>`tests/test_doomsday_approval_scope.py` | Policy/scope source candidates. |
| ACC-037 | Enforce task budgets and execution limits | SOURCE_CANDIDATE | `tests/test_cluster_capacity.py`<br>`tests/test_model_offloading.py` | Resource admission candidates; include durable task-level budget edge cases. |
| ACC-038 | Assign work only to tools with the required capabilities | SOURCE_CANDIDATE | `tests/test_cluster_missions.py::test_real_placement_eligibility_blocks_untrusted_or_unavailable_worker`<br>`tests/test_execution_policy.py` | Direct placement and policy source candidates. |
| ACC-039 | Handle a task with no eligible worker honestly | SOURCE_CANDIDATE | `tests/test_cluster_missions.py::test_unavailable_explicit_worker_never_silently_runs_locally` | Direct source mapping. |
| ACC-040 | Require independently verified evidence before marking a mission complete | SOURCE_CANDIDATE | `tests/test_native_peer_analysis.py`<br>`tests/test_cluster_missions.py`<br>`tests/test_task_timeline_visibility.py` | Controller recomputation and dependency-gating candidates; installed end-to-end proof remains separate. |

### Security and approvals

| ID | Acceptance scenario | Mapping | Existing source candidates | Limitation / next proof |
|---|---|---|---|---|
| ACC-041 | Unapproved operations are denied by default | SOURCE_CANDIDATE | `tests/test_execution_policy.py`<br>`tests/test_doomsday_approval_scope.py` | Policy and scoped-approval source candidates. |
| ACC-042 | Unauthenticated users cannot approve protected operations | SOURCE_CANDIDATE | `tests/test_local_startup_access.py`<br>`tests/test_execution_policy.py` | Owner-only API and local access candidates. |
| ACC-043 | A Knight cannot approve its own action | SOURCE_CANDIDATE | `tests/test_knight_commander_identity.py`<br>`tests/test_doomsday_approval_scope.py` | Identity/scope source candidates; independent installed gate SEC-03 remains NOT_TESTED. |
| ACC-044 | Approval applies only to the exact authorized operation and scope | SOURCE_CANDIDATE | `tests/test_execution_policy.py`<br>`tests/test_doomsday_approval_scope.py` | Exact approval boundary candidates. |
| ACC-045 | An Allow Once permission cannot be reused indefinitely | SOURCE_CANDIDATE | `tests/test_execution_policy.py::test_approve_every_task_consumes_exact_human_approval` | Direct approval-consumption test. |
| ACC-046 | Expired approvals are rejected | GAP | `tests/test_owner_standing_authorization.py` | Candidate module exists; exact expiry test not mapped. |
| ACC-047 | Revoking a capability prevents further use | SOURCE_CANDIDATE | `tests/test_atomic_mesh_heartbeat.py`<br>`tests/test_heartbeat_reconnect_state.py` | Persisted revocation and heartbeat race candidates; installed SEC-05 remains NOT_TESTED. |
| ACC-048 | Forged administrator roles are rejected | SOURCE_CANDIDATE | `tests/test_knight_commander_identity.py`<br>`tests/test_permission_manager_malformed.py` | Identity and malformed permission candidates. |
| ACC-049 | Task metadata cannot increase permissions | SOURCE_CANDIDATE | `tests/test_doomsday_approval_scope.py`<br>`tests/test_execution_policy.py` | Task/approval scope candidates. |
| ACC-050 | Audit or security-monitor failure causes protected operations to fail closed | GAP | `tests/test_security.py` | Existing security tests are a candidate location; no direct monitor/audit failure fail-closed assertion mapped. |

### Models and tools

| ID | Acceptance scenario | Mapping | Existing source candidates | Limitation / next proof |
|---|---|---|---|---|
| ACC-051 | Unavailable model providers display an honest error | SOURCE_CANDIDATE | `tests/test_auto_model_selection.py`<br>`tests/test_model_offloading.py` | Provider selection and transport source candidates. |
| ACC-052 | Model timeouts are bounded | SOURCE_CANDIDATE | `tests/test_model_offloading.py`<br>`tests/test_approved_model_proxy.py` | Timeout/capacity source candidates; ensure wall-clock bound and cleanup assertions. |
| ACC-053 | Malformed model responses are rejected safely | SOURCE_CANDIDATE | `tests/test_model_offloading.py`<br>`tests/test_universal_model_layer.py` | Response validation candidates. |
| ACC-054 | Stored API credentials are encrypted at rest | SOURCE_CANDIDATE | `tests/unit/test_credential_broker.py`<br>`tests/test_user_key_protection.py` | Credential storage source candidates; verify the actual persistence backend. |
| ACC-055 | Credentials are redacted from logs | SOURCE_CANDIDATE | `tests/test_vault_redaction_complexity.py`<br>`tests/test_user_key_protection.py` | Redaction source candidates. |
| ACC-056 | Switching model profiles preserves task history | GAP | `tests/test_auto_model_selection.py` | Profile selection exists; task-history preservation across profile changes needs a direct assertion. |
| ACC-057 | Built-in deterministic tools work with no model configured | GAP | `tests/unit/test_tool_engine.py` | Tool-engine tests exist; a no-model/no-network product workflow has not been mapped. |
| ACC-058 | Model-free tools make no unnecessary external requests | GAP | `tests/test_native_peer_analysis.py` | Needs explicit outbound-request denial/observation while deterministic tools execute. |
| ACC-059 | Malicious instructions inside model output cannot bypass tool permissions | SOURCE_CANDIDATE | `tests/test_execution_policy.py`<br>`tests/test_adversarial_failure.py`<br>`tests/unit/test_tool_engine.py` | Policy/adversarial source candidates. |
| ACC-060 | The independent verifier rejects fabricated model claims | SOURCE_CANDIDATE | `tests/test_native_peer_analysis.py`<br>`tests/test_cluster_missions.py` | Controller-side recomputation and receipt-bound verification candidates. |

### Knight pairing and identity

| ID | Acceptance scenario | Mapping | Existing source candidates | Limitation / next proof |
|---|---|---|---|---|
| ACC-061 | Pairing challenge expires | SOURCE_CANDIDATE | `tests/test_mesh_destination_policy.py` | Invitation expiry is covered by a direct source test candidate. |
| ACC-062 | Invalid pairing codes are rejected | SOURCE_CANDIDATE | `tests/test_mesh_destination_policy.py`<br>`tests/test_peer_endpoints_security.py` | Invalid invitation and origin policy candidates. |
| ACC-063 | Two VMs can pair on an isolated local network | EXTERNAL_REQUIRED | `tests/test_mesh_live_join.py`<br>`tests/test_mesh_membership.py` | Requires two actual VMs on a host-only/internal network with NAT and bridged networking disabled. |
| ACC-064 | Invalid device signatures are rejected | SOURCE_CANDIDATE | `tests/test_peer_connections.py`<br>`tests/test_mesh_destination_policy.py` | Identity-bound joining source candidates; add an explicit bad-signature assertion if absent. |
| ACC-065 | Tampered signed RPC messages are rejected | SOURCE_CANDIDATE | `tests/test_peer_connections.py`<br>`tests/test_mesh_membership.py` | Signed transport source candidates; verify actual cryptographic tampering. |
| ACC-066 | Replayed RPC requests are rejected | SOURCE_CANDIDATE | `tests/test_mesh_destination_policy.py`<br>`tests/test_peer_connections.py` | Invitation replay is directly covered; signed RPC replay must be checked separately. |
| ACC-067 | Stale identity epochs are rejected | SOURCE_CANDIDATE | `tests/test_atomic_mesh_heartbeat.py`<br>`tests/test_heartbeat_reconnect_state.py` | Stale peer and heartbeat state candidates; assert epoch-specific RPC rejection. |
| ACC-068 | Messages intended for the wrong recipient are rejected | GAP | `tests/test_peer_connections.py` | Candidate module exists; wrong-audience RPC assertion not mapped. |
| ACC-069 | Revocation persists after the controller restarts | SOURCE_CANDIDATE | `tests/test_heartbeat_reconnect_state.py::test_reconnect_keeps_permanent_owner_trust_through_restart`<br>`tests/test_sqlite_wal_concurrency.py` | Direct restart/revocation and persisted-WAL source candidates. |
| ACC-070 | A revoked Knight cannot silently regain its old permissions | EXTERNAL_REQUIRED | `tests/test_atomic_mesh_heartbeat.py`<br>`tests/test_heartbeat_reconnect_state.py` | Source race tests exist; actual two-process/VM reconnection and revoke proof remains required. |

### Scheduler and distributed work

| ID | Acceptance scenario | Mapping | Existing source candidates | Limitation / next proof |
|---|---|---|---|---|
| ACC-071 | Only healthy, active Knights receive work | SOURCE_CANDIDATE | `tests/test_cluster_missions.py`<br>`tests/test_cluster_recovery.py` | Placement eligibility and recovery candidates. |
| ACC-072 | Stale heartbeats make a Knight ineligible | SOURCE_CANDIDATE | `tests/test_atomic_mesh_heartbeat.py`<br>`tests/test_heartbeat_reconnect_state.py` | Heartbeat timeout and stale-state candidates. |
| ACC-073 | A busy Knight is not overbooked | SOURCE_CANDIDATE | `tests/test_cluster_capacity.py`<br>`tests/test_model_offloading.py` | Capacity and concurrent-slot source candidates. |
| ACC-074 | Competing tasks respect resource reservations | SOURCE_CANDIDATE | `tests/test_cluster_capacity.py` | Capacity module is the candidate; confirm two simultaneous task reservations are covered. |
| ACC-075 | Eligible work is distributed according to the scheduler's policy | SOURCE_CANDIDATE | `tests/test_adaptive_cluster_routing.py`<br>`tests/test_cluster_missions.py` | Routing and placement source candidates. |
| ACC-076 | Pinned tasks respect their approved computer assignment | SOURCE_CANDIDATE | `tests/test_cluster_missions.py::test_pinned_step_waits_for_capacity_then_resumes`<br>`tests/test_programme_execution_context.py` | Pinned placement source candidates. |
| ACC-077 | Incompatible computers are not assigned unsupported tasks | SOURCE_CANDIDATE | `tests/test_cluster_missions.py::test_real_placement_eligibility_blocks_untrusted_or_unavailable_worker` | Direct capability/eligibility candidate. |
| ACC-078 | The dashboard explains why work is waiting | SOURCE_CANDIDATE | `tests/test_mission_workspace.py`<br>`tests/test_cluster_missions.py` | Workspace display and wait-for-capacity candidates. |
| ACC-079 | Resource limits prevent admission when a machine is overloaded | SOURCE_CANDIDATE | `tests/test_cluster_capacity.py`<br>`tests/test_model_offloading.py` | Capacity admission candidates; physical low-memory behavior still needs machine testing. |
| ACC-080 | Lease fencing prevents an old worker from committing stale results | SOURCE_CANDIDATE | `tests/test_cluster_recovery.py`<br>`tests/test_native_peer_analysis.py` | Persisted recovery and controller-checked result candidates; test stale lease after real disconnect. |

### Persistence, recovery, and memory

| ID | Acceptance scenario | Mapping | Existing source candidates | Limitation / next proof |
|---|---|---|---|---|
| ACC-081 | Restart the controller with queued work | SOURCE_CANDIDATE | `tests/test_installation_lifecycle.py`<br>`tests/test_runtime_start_intent.py` | Startup and persistence source candidates; queued task recovery must be asserted. |
| ACC-082 | Restart a worker during execution | EXTERNAL_REQUIRED | `tests/test_cluster_recovery.py`<br>`tests/e2e/test_process_distributed_execution.py` | Requires a separately running worker process/VM and crash/reconnect observation. |
| ACC-083 | Resume a safe interrupted task from a checkpoint | SOURCE_CANDIDATE | `tests/unit/test_durable_workflow_checkpoints.py`<br>`tests/test_cluster_recovery.py` | Checkpoint and recovery candidates; task type must be explicitly safe to resume. |
| ACC-084 | Do not automatically repeat a task with an unknown external side effect | GAP | `tests/test_cluster_recovery.py` | Needs a direct negative assertion that an ambiguous side effect remains recovery-required. |
| ACC-085 | Test expired lease recovery | SOURCE_CANDIDATE | `tests/test_cluster_recovery.py`<br>`tests/test_cluster_missions.py` | Lease recovery source candidates; stale-result fencing must be checked. |
| ACC-086 | Test concurrent database reads and writes | SOURCE_CANDIDATE | `tests/test_sqlite_wal_concurrency.py` | Direct SQLite WAL concurrency tests exist. |
| ACC-087 | Test behavior when disk space is exhausted | GAP | — | Needs controlled quota/ENOSPC integration test and fail-closed persistence checks. |
| ACC-088 | Back up and restore task history and configuration | SOURCE_CANDIDATE | `tests/test_system_updater_and_migrations.py`<br>`tests/test_sqlite_wal_concurrency.py` | Updater backup/rollback and SQLite online backup source candidates. |
| ACC-089 | Restore a backup without resurrecting revoked device authority | EXTERNAL_REQUIRED | `tests/test_system_updater_and_migrations.py`<br>`tests/test_atomic_mesh_heartbeat.py` | Requires a restore/rollback test against persisted revocation and actual installed state. |
| ACC-090 | Verify memory provenance, access boundaries, export, and deletion | SOURCE_CANDIDATE | `tests/unit/test_memory.py`<br>`tests/test_portable_vault.py`<br>`tests/test_portable_vault_api.py` | Memory/vault source candidates; confirm end-to-end provenance and user deletion semantics. |

### Desktop release and full acceptance

| ID | Acceptance scenario | Mapping | Existing source candidates | Limitation / next proof |
|---|---|---|---|---|
| ACC-091 | Install and launch the Windows installer | EXTERNAL_REQUIRED | `scripts/smoke_native_installer.py` | Run on a clean Windows VM with the exact signed/unsigned release artifact and record the warning/installer behavior. |
| ACC-092 | Install and launch the Linux AppImage | EXTERNAL_REQUIRED | `scripts/smoke_native_installer.py`<br>`scripts/run_offline_vm_acceptance.py` | The offline runner exercises the actual Linux AppImage in a disconnected VM. |
| ACC-093 | Install and launch the Linux DEB package | EXTERNAL_REQUIRED | `scripts/smoke_native_installer.py` | Existing smoke checks package contents against the AppImage; actual dpkg install on a clean VM remains required. |
| ACC-094 | Install and launch the macOS package on a supported Mac | EXTERNAL_REQUIRED | `scripts/smoke_native_installer.py` | Requires a supported physical or virtualized Mac; the Linux runner cannot certify macOS. |
| ACC-095 | Verify every visible dashboard control performs its advertised action | GAP | `tests/test_ui_components.py` | Component tests are not exhaustive user-journey coverage; add Playwright/Electron interactions. |
| ACC-096 | Verify desktop and web views use the same intended local task state | SOURCE_CANDIDATE | `tests/test_api.py`<br>`tests/test_task_timeline_visibility.py`<br>`tests/test_web_app_install.py` | Shared backend/API source candidates; demonstrate both clients against the same persisted DB. |
| ACC-097 | Upgrade an older supported installation without losing user data | EXTERNAL_REQUIRED | `tests/test_system_updater_and_migrations.py`<br>`tests/test_installation_lifecycle.py` | Source migration tests exist; run a real installed upgrade using a preserved user-data volume. |
| ACC-098 | Roll back an update without restoring old permissions or keys | EXTERNAL_REQUIRED | `tests/test_system_updater_and_migrations.py`<br>`tests/test_atomic_mesh_heartbeat.py` | Source rollback/revocation candidates; require installed rollback with revoked identity retained. |
| ACC-099 | Restore Kingdom in a disconnected VM and successfully complete a local task | EXTERNAL_REQUIRED | `scripts/run_offline_vm_acceptance.py`<br>`scripts/smoke_native_installer.py` | Requires actual disconnected Linux VM, local installer artifacts, and model-free task acceptance. |
| ACC-100 | Pair two VMs without internet, execute an approved distributed task, and revoke the worker | EXTERNAL_REQUIRED | `tests/e2e/test_process_distributed_execution.py`<br>`tests/test_mesh_live_join.py` | Requires two independent VMs on an isolated network; not covered by the single-VM offline runner. |

## Evidence contract

For every executed case, attach an evidence object with:

- immutable 40-character source commit SHA;
- exact OS, architecture, VM/host class, CPU and RAM;
- installer or artifact filename and SHA-256 where applicable;
- exact command or repeatable user workflow;
- expected result and observed result;
- final result: PASS, FAIL, BLOCKED, or NOT_TESTED;
- UTC observation time, verifier, evidence URL, and evidence SHA-256;
- logs/receipts/screenshots with credentials, tokens, and private prompts redacted.

A candidate mapping without execution evidence remains untested. An external test that cannot be run in the current environment remains BLOCKED or NEEDS_EXTERNAL_EVIDENCE, never PASS.

## Validate the plan

From the repository root:

```bash
python scripts/check_acceptance_matrix.py
python -m pytest -q tests/test_acceptance_plan.py tests/test_offline_vm_acceptance_runner.py tests/test_builtin_offline_analysis.py
```

The validator checks stable IDs, exactly ten groups of ten, valid coverage labels, and that every referenced source path exists. It does not execute tests or certify behavior.

## Additional disconnected Linux VM acceptance

The single-VM run is separate from the 100 case count and must use a real Linux VM—not a Docker container—with its virtual network adapter disabled. Pre-stage the repository checkout, Python test dependencies, and release artifacts on a mounted virtual disk or ISO **before** disconnecting the VM. Do not install packages or fetch models from the internet during the run.

The runner requires:

- a Linux guest positively identified as a VM;
- no active non-loopback network interface;
- no IPv4 or IPv6 default route;
- no HTTP/HTTPS/all-proxy environment variables;
- the release AppImage and DEB already present in `desktop/dist/`;
- `xvfb-run`, `dpkg-deb`, `iproute2`, Python test dependencies, and a clean Git worktree already available.

Run inside the disconnected guest:

```bash
python3 scripts/run_offline_vm_acceptance.py
```

It records the exact source SHA and package hashes, launches the AppImage and checks DEB payload/resource parity through `scripts/smoke_native_installer.py linux`, then runs the bounded offline source regression set. It does not install the DEB into the guest package database; actual DEB installation remains the separate ACC-093 acceptance. It writes:

- `evidence/offline-vm-acceptance.json`
- `evidence/offline-vm-acceptance.log`
- the desktop smoke report produced by the existing installer smoke script.

The runner returns BLOCKED (exit 2) when VM/offline preconditions or required pre-staged artifacts are missing, FAIL (exit 1) when a smoke/test command fails, and PASS (exit 0) only when all runner steps pass. This result certifies only this defined Linux offline VM subgate.

## Separate two-VM isolated-network acceptance

The single offline VM cannot prove Knight-to-Knight communication. The two-VM test must run separately with two clean guests attached only to the same host-only/internal virtual network, with NAT and bridged networking disabled and no default route. Pair using the real identity flow; execute an approved supported distributed task; disconnect/reconnect the worker; test stale-result fencing; revoke the worker; restart the controller; and prove the revoked worker remains unauthorized. Record evidence against ACC-063, ACC-070, and ACC-100. This gate is external until an actual two-VM run is recorded.

## Release decision

The minimum release target is all 100 scenarios passing with evidence, plus a passing disconnected Linux VM subgate and a passing two-VM isolated-network subgate. Platform-specific Windows/macOS installer and rollback tests remain mandatory for platforms advertised by the release. The existing completion evidence ledger and any P0/P1 security gates remain independently binding.
