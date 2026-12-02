# Fleet-wide heavy-job admission

## Purpose and authority

Kingdom has one control-plane database on Laptop 2 and authenticated workers, including DT1. The controller database is the single authority for the **one heavy job fleet-wide** rule. Workers do not open or write the controller database; they receive the existing bounded, signed task lease.

The additive `resource_admissions` table contains one `heavy` row. Local task claims, remote task claims, and the direct Model Matrix CLI all reserve that same row. `resource_admission_events` is an append-only operational record of acquisition, approval wait, recovery, conflict, release, and owner reconciliation.

No time-to-live or lease expiry releases the heavy slot. A lost response, worker disconnect, controller restart, timeout, or emergency stop cannot prove that a process stopped.

## Heavy classification

Classification is derived from server-side task metadata, not a caller-provided `resource_class` label:

- `process.run@1.0.0`
- `harness.run@1.0.0`
- `build.run@1.0.0`
- Any task whose required capability is `process.execute`
- Model Lab jobs identified by `model_lab_job_id`

Read-only probes, status reads, queue inspection, and ordinary control-plane work remain non-heavy.

Model Lab already submits `harness.run` through the normal task engine; it therefore shares the same claim gate. Model Matrix is different: `scripts/model_matrix.py` calls local Ollama directly and does not create a Kingdom task. Its live `run` command now requires `--admission-db` pointing to the existing local Laptop 2 controller SQLite database. It fails closed if the file or admission schema is absent, if the emergency stop is latched, or if another heavy job holds the slot.

The Model Matrix command must run on the controller host with that local database file. Do not use a shared-network SQLite file, mount the database from another computer, or send owner credentials over plaintext HTTP. If the model lab runs on another computer, it must wait for a future authenticated local-IPC/controller reservation path; it must not bypass this gate.

## Atomic claim and release rules

- `TaskRepository.claim` reserves the slot in the same `BEGIN IMMEDIATE` transaction as the local task claim.
- `TaskLeaseManager.issue_and_claim` reserves it in the same transaction as remote lease creation and task claim.
- The legacy non-atomic remote lease path refuses heavy tasks.
- Each reservation has a monotonically increasing fencing generation and a unique execution/lease holder token. A stale execution cannot release a newer holder.
- The same task may reacquire only from `WAITING_APPROVAL`, after the exact approval flow returns it to the queue. A new execution identity and fencing generation are issued.
- A verified native process receipt can release the slot only when it contains `verification.state=VERIFIED`, an allowlisted heavy tool, an integer process exit code, and no timeout or truncated output.
- If execution fails, times out, returns an unverified result, loses its worker, or becomes ambiguous, the task and slot move to recovery. Automatic retry is disabled for that heavy attempt.
- Emergency stop, lease expiry, startup recovery, and `RECOVERY_REQUIRED` preserve the hold.
- A task waiting for approval before any execution does not reserve the slot. If a local task was already claimed before the approval check, its reservation remains in `WAITING_APPROVAL`; owner cancellation releases that pre-execution hold.
- Startup migration backfills legacy active heavy tasks into a recovery hold. If more than one legacy heavy task was active, the slot is quarantined as a conflict until the owner accounts for every task.

## Owner reconciliation

A recovery hold is never cleared by elapsed time. The owner must independently verify that all relevant processes are stopped and provide a local evidence file. The file must be UTF-8 JSON with a `stopped_task_ids` array listing **exactly every active heavy task** in the controller database, for example:

```json
{
  "stopped_task_ids": ["<exact-task-id>"],
  "checked_at": "<UTC timestamp>",
  "process_check": "Describe the independent process-stop check and evidence"
}
```

Inspect the hold and event history locally:

```bash
python scripts/reconcile_resource_admission.py status --database /absolute/path/to/kingdom.db
```

After independently checking all processes, release only the exact holder:

```bash
python scripts/reconcile_resource_admission.py release \
  --database /absolute/path/to/kingdom.db \
  --task-id "<exact-slot-task-id>" \
  --holder-token "<exact-slot-holder-token>" \
  --evidence-file /absolute/path/to/process-stop-evidence.json \
  --reason "Owner verified all listed processes stopped" \
  --confirm-owner-reconciliation
```

The command updates every listed active heavy task to `failed`, records the evidence-file digest, and releases the exact holder in one transaction. A retry must be a new explicit task admission. The script does not inspect or terminate processes; the owner supplies the evidence.

## Operational limits

This is a controller-side source change, not a DT1 installation. The DT1 probe-only relay policy is unchanged. No host command, container restart, service restart, data cleanup, policy expansion, or training job is performed by this admission layer.

DT1's reported 3.7 GiB RAM, approximately 1.44 GiB available RAM, no usable VRAM, and Core 2 Duo without AVX remain incompatible with heavy model training under the existing gate. This admission rule serializes heavy jobs; it does not override hardware admission or authorization.

## Acceptance tests

The associated test suite covers local-vs-remote claim races on one database, restart persistence, exact holder/fencing checks, approval reacquisition, verified local and remote process-stop release, ambiguous result recovery, lease/emergency-stop retention, external Model Matrix reservation, and explicit owner reconciliation. CI results are recorded on the associated pull request; this document alone is not deployment evidence.


## Completion and failure semantics

A heavy task may reach `completed` only through `TaskManager.complete` or the signed remote-result acceptance path. Direct status transitions to `completed` are rejected for heavy work so they cannot bypass the resource ledger. Automatic release requires an independently verified native-tool result, an integer process exit code, and no timeout; if an output-truncation field is present it must be explicitly false. The task terminal update, release evidence digest and slot release are committed together.

A timeout, missing receipt, lease expiry, worker loss, or ambiguous result keeps the slot in `RECOVERY_REQUIRED`. It is not released by TTL. The owner reconciliation utility requires exact active-task identity plus a local evidence file; it marks affected tasks for recovery review, revokes their stale leases and records the evidence digest before releasing the slot.
