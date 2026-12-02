"""Durable task lifecycle management backed by persistent storage."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5
from threading import RLock
from functools import wraps
from copy import deepcopy

from backend.storage.repository import task_repo
from backend.runtime.direct_admission import AdmissionConflict, DirectAdmission

def synchronized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return call

TERMINAL_STATUSES = ("completed", "failed", "cancelled", "succeeded", "SUCCEEDED", "COMPLETED", "FAILED", "CANCELLED")

VALID_TASK_TRANSITIONS = {
    "CREATED": ["VALIDATING", "WAITING_AUTHORIZATION", "WAITING_APPROVAL", "QUEUED", "BLOCKED", "CANCELLED"],
    "VALIDATING": ["WAITING_AUTHORIZATION", "WAITING_APPROVAL", "QUEUED", "BLOCKED", "CANCELLED"],
    "WAITING_AUTHORIZATION": ["AUTHORIZED", "BLOCKED", "CANCELLED"],
    "WAITING_APPROVAL": ["APPROVED", "DENIED", "QUEUED", "BLOCKED", "CANCELLED"],
    "AUTHORIZED": ["QUEUED", "LEASED", "RUNNING", "CANCELLED"],
    "QUEUED": ["WAITING_APPROVAL", "LEASED", "RUNNING", "CANCELLED", "EXPIRED"],
    "LEASED": ["RUNNING", "CANCELLED", "EXPIRED", "RECOVERY_REQUIRED"],
    "RUNNING": ["WAITING_APPROVAL", "VERIFYING", "SUCCEEDED", "COMPLETED", "FAILED", "QUEUED", "RECOVERY_REQUIRED", "CANCELLED"],
    "VERIFYING": ["SUCCEEDED", "COMPLETED", "FAILED", "RECOVERY_REQUIRED"],
    "SUCCEEDED": [],
    "COMPLETED": [],
    "FAILED": ["QUEUED", "RECOVERY_REQUIRED"],
    "CANCEL_REQUESTED": ["CANCELLED"],
    "CANCELLED": [],
    "EXPIRED": ["QUEUED", "RECOVERY_REQUIRED"],
    "BLOCKED": ["QUEUED", "CANCELLED"],
    "RECOVERY_REQUIRED": ["QUEUED", "FAILED", "CANCELLED", "UNKNOWN"],
    "UNKNOWN": ["QUEUED", "FAILED", "CANCELLED"]
}


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskManager:
    def __init__(self, repository=None) -> None:
        self.repo = repository or task_repo
        self._lock = RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._queue: deque[str] = deque()
        self.load_persisted_tasks()

    @synchronized
    def clear(self) -> None:
        self._tasks.clear()
        self._queue.clear()

    @synchronized
    def load_persisted_tasks(self) -> None:
        try:
            db_tasks = self.repo.list_all(limit=None)
            self._tasks = {task["id"]: task for task in db_tasks}
            self._queue = deque(
                task["id"] for task in db_tasks
                if str(task.get("status", "")).lower() == "queued"
            )
        except Exception as exc:
            raise RuntimeError("Cannot load durable task state safely") from exc

    def _refresh_task(self, task_id: str) -> dict[str, Any] | None:
        current = self.repo.get(task_id)
        if current is None:
            self._tasks.pop(task_id, None)
        else:
            self._tasks[task_id] = current
        try:
            self._queue.remove(task_id)
        except ValueError:
            pass
        if current and str(current.get("status", "")).lower() == "queued":
            self._queue.append(task_id)
        return current

    def _refresh_queued(self) -> None:
        queued = self.repo.list_all(status="queued", limit=None)
        self._queue = deque(task["id"] for task in queued)
        for task in queued:
            self._tasks[task["id"]] = task

    def _save_versioned(self, task: dict[str, Any], expected_version: int, **resource_options) -> None:
        try:
            self.repo.save(task, expected_version=expected_version, **resource_options)
        except ValueError:
            # A concurrent lease, revocation, recovery or retry owns the newer
            # durable version. Refresh the projection before propagating conflict.
            self._refresh_task(task["id"])
            raise

    @synchronized
    def create(self, prompt: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._create(prompt, metadata)[0]

    @synchronized
    def admit_direct(self, prompt: str, metadata: dict[str, Any],
                     admission: DirectAdmission) -> tuple[dict[str, Any], bool]:
        if metadata.get("_mission_step_key"):
            raise ValueError("Direct admission cannot bind a mission step")
        return self._create(prompt, metadata, admission)

    @synchronized
    def retained_admission(self, admission: DirectAdmission) -> dict[str, Any] | None:
        task = self.repo.get(admission.task_id)
        if task is None:
            return None
        if task.get("idempotency_key") != admission.fingerprint:
            raise AdmissionConflict("Idempotency key already belongs to another submission")
        return self._remember_admission(task)

    def _remember_admission(self, task: dict[str, Any]) -> dict[str, Any]:
        task_id = task["id"]
        self._tasks[task_id] = task
        if task["status"].lower() == "queued" and task_id not in self._queue:
            self._queue.append(task_id)
        return deepcopy(task)

    def _create(self, prompt: str, metadata: dict[str, Any] | None,
                admission: DirectAdmission | None = None) -> tuple[dict[str, Any], bool]:
        metadata = deepcopy(metadata or {})
        max_attempts = metadata.get("max_attempts", 1)
        if not isinstance(max_attempts, int) or max_attempts < 1 or max_attempts > 5:
            raise ValueError("max_attempts must be an integer from 1 through 5")

        if admission is not None:
            task_id = admission.task_id
        elif metadata.get('_mission_step_key'):
            task_id = str(uuid5(NAMESPACE_URL, 'kingdom-mission:' + metadata['_mission_step_key']))
        else:
            task_id = str(uuid4())
        task = {
            "id": task_id,
            "execution_id": None,
            "prompt": prompt,
            "input": {"prompt": prompt},
            "metadata": metadata,
            "type": metadata.get("type", "generic"),
            "status": "queued",
            "assigned_knight": metadata.get("assigned_knight"),
            "cancellation_requested": False,
            "created_at": _timestamp(),
            "started_at": None,
            "completed_at": None,
            "result": None,
            "error": None,
            "attempt": 0,
            "max_attempts": max_attempts,
            "version": 1,
            "fencing_token": 0
        }
        if admission is not None:
            task["idempotency_key"] = admission.fingerprint
        created = self.repo.save(task, create_only=True)
        if admission is not None:
            # The database owns the operation binding and the current receipt.
            retained = self.retained_admission(admission)
            if retained is None:
                raise RuntimeError("Durable task admission could not be read")
            return retained, created
        if not created:
            # Another dispatcher may have created, leased, completed or
            # cancelled the deterministic task since this cache was loaded.
            # Never overwrite or re-admit it, even if the local cache is stale.
            retained = self.repo.get(task_id)
            if not metadata.get('_mission_step_key') or not retained:
                raise ValueError("Task admission identity collision")
            original = retained["metadata"]
            # Routing and approval state may legitimately change after admission.
            # The operation and reviewed parent identity must not.
            bindings = ("_mission_step_key", "mission_id", "mission_version",
                        "step_id", "agent_session_id", "actor", "actor_id",
                        "tool", "tool_parameters", "model_profile",
                        "project_scope", "group_id", "attachment_ids",
                        "project_test", "max_attempts")
            if (retained["prompt"] != prompt or
                    any(original.get(key) != metadata.get(key) for key in bindings)):
                raise ValueError("Retained task admission conflicts with requested operation")
            task = retained
        else:
            # Return the same canonical snapshot that every later reader sees.
            # The INSERT supplies database defaults (lease_id, idempotency_key,
            # updated_at, etc.); returning the pre-insert object made create/get
            # disagree and hid durable fields from the first caller.
            persisted = self.repo.get(task_id)
            if persisted is None:
                raise RuntimeError("Durable task creation could not be read")
            task = persisted
        return self._remember_admission(task), created

    @synchronized
    def get(self, task_id: str) -> dict[str, Any] | None:
        task = self._refresh_task(task_id)
        return deepcopy(task) if task else None

    @synchronized
    def list(self, status: str | None = None) -> list[dict[str, Any]]:
        self.load_persisted_tasks()
        if status is None:
            return [deepcopy(task) for task in self._tasks.values()]
        wanted = status.lower()
        return [deepcopy(task) for task in self._tasks.values()
                if str(task.get("status", "")).lower() == wanted]

    @synchronized
    def transition_task(self, task_id: str, new_status: str, updates: dict[str, Any] | None = None) -> dict[str, Any]:
        task = self.repo.get(task_id)
        if not task:
            self._tasks.pop(task_id, None)
            raise KeyError(f"Task '{task_id}' not found.")
        self._tasks[task_id] = task

        cur_status_upper = task["status"].upper()
        new_status_upper = new_status.upper()

        if cur_status_upper != new_status_upper:
            allowed = VALID_TASK_TRANSITIONS.get(cur_status_upper, [])
            if new_status_upper not in allowed:
                raise ValueError(f"Invalid task state transition from '{cur_status_upper}' to '{new_status_upper}'.")

        changed = deepcopy(task)
        changed["status"] = new_status.lower() if new_status.lower() in ["queued", "leased", "running", "completed", "failed", "cancelled"] else new_status
        changed["version"] = task.get("version", 1) + 1
        if updates:
            changed.update(updates)
            # An explicit release/reassignment must update both routing fields.
            # Never retain a previous worker in metadata after clearing the task.
            if "assigned_knight" in updates:
                changed["metadata"] = {**changed.get("metadata", {}),
                                       "assigned_knight": updates["assigned_knight"]}
        if new_status_upper in {"QUEUED", "WAITING_APPROVAL"} and not (updates and "execution_id" in updates):
            changed["execution_id"] = None

        resource_options = {}
        from backend.storage.resource_admission import task_requires_heavy
        if (task_requires_heavy(task.get("metadata", {}))
                and new_status_upper in {"COMPLETED", "SUCCEEDED"}
                and cur_status_upper in {"RUNNING", "LEASED", "VERIFYING"}):
            raise ValueError(
                "Heavy tasks must complete through TaskManager.complete with verified process-stop evidence"
            )
        if task_requires_heavy(task.get("metadata", {})):
            slot = self.repo.resource_slot_status()
            slot_matches = bool(
                slot and slot.get("task_id") == task_id
                and slot.get("holder_token") == task.get("execution_id")
                and slot.get("state") in {"HELD", "WAITING_APPROVAL", "RECOVERY_REQUIRED"}
            )
            if new_status_upper == "WAITING_APPROVAL":
                if cur_status_upper in {"RUNNING", "LEASED"}:
                    if slot_matches:
                        resource_options = {
                            "resource_slot_state": "WAITING_APPROVAL",
                            "resource_slot_reason": "exact_owner_approval_required_before_execution",
                            "resource_holder_token": task.get("execution_id"),
                        }
                    else:
                        self.repo.ensure_resource_recovery(
                            task_id, task.get("assigned_knight") or "controller-local",
                            task.get("execution_id") or ("legacy:" + task_id),
                            "heavy_task_missing_slot_before_approval",
                        )
                        changed["status"] = "RECOVERY_REQUIRED"
                        changed["execution_id"] = task.get("execution_id")
                        new_status_upper = "RECOVERY_REQUIRED"
                # A queued task can wait for approval before any slot is acquired.
            elif new_status_upper in {"RECOVERY_REQUIRED", "FAILED"} and cur_status_upper in {"RUNNING", "LEASED", "VERIFYING"}:
                self.repo.ensure_resource_recovery(
                    task_id, task.get("assigned_knight") or "controller-local",
                    task.get("execution_id") or ("legacy:" + task_id),
                    "heavy_task_transition_without_verified_process_stop",
                )
                slot = self.repo.resource_slot_status()
                if slot and slot.get("task_id") == task_id:
                    resource_options = {
                        "resource_slot_state": "RECOVERY_REQUIRED",
                        "resource_slot_reason": "task_transition_requires_independent_recovery",
                        "resource_holder_token": slot.get("holder_token"),
                    }
                changed["status"] = "RECOVERY_REQUIRED"
                changed["completed_at"] = None
                changed["execution_id"] = task.get("execution_id")
                new_status_upper = "RECOVERY_REQUIRED"
            elif new_status_upper == "CANCELLED":
                slot = self.repo.resource_slot_status()
                if slot and slot.get("task_id") == task_id and slot.get("state") == "WAITING_APPROVAL":
                    resource_options = {
                        "resource_release_evidence": {
                            "kind": "owner_cancelled_before_execution",
                            "task_id": task_id,
                            "actor": "owner",
                            "approval_id": task.get("metadata", {}).get("approval_id"),
                        },
                        "resource_release_reason": "owner_cancelled_before_execution",
                        "resource_holder_token": slot.get("holder_token"),
                    }
                elif slot and slot.get("state") in {"HELD", "RECOVERY_REQUIRED"}:
                    self.repo.ensure_resource_recovery(
                        task_id, task.get("assigned_knight") or "controller-local",
                        task.get("execution_id") or ("legacy:" + task_id),
                        "cancelled_heavy_task_has_unresolved_process_state",
                    )
                    changed["status"] = "RECOVERY_REQUIRED"
                    changed["completed_at"] = None
                    changed["execution_id"] = task.get("execution_id")
                    new_status_upper = "RECOVERY_REQUIRED"
                    slot = self.repo.resource_slot_status()
                    if slot and slot.get("task_id") == task_id:
                        resource_options = {
                            "resource_slot_state": "RECOVERY_REQUIRED",
                            "resource_slot_reason": "cancelled_task_has_unresolved_process_state",
                            "resource_holder_token": slot.get("holder_token"),
                        }
            elif new_status_upper == "QUEUED" and cur_status_upper in {"FAILED", "RECOVERY_REQUIRED", "EXPIRED"}:
                if slot and slot.get("state") != "FREE":
                    raise ValueError("Heavy task cannot be retried until its controller resource hold is reconciled")
        self._save_versioned(changed, task["version"], **resource_options)
        self._tasks[task_id] = changed
        try:
            self._queue.remove(task_id)
        except ValueError:
            pass
        if changed["status"].lower() == "queued":
            self._queue.append(task_id)
        return deepcopy(changed)

    @synchronized
    def assign_queued_group_task(self, task_id, expected_version, group_id, target):
        """CAS a durable queued task, never rewind a claimed or cancelled task."""
        task = self.repo.get(task_id)
        if (not task or task["status"].lower() != "queued" or task["version"] != expected_version
                or task.get("cancellation_requested") or not group_id
                or task.get("metadata", {}).get("group_id") != group_id
                or task.get("metadata", {}).get("tool") not in {"text.analyze@1.0.0", "code.python.analyze@1.0.0"}):
            raise ValueError("Queued group task changed; refresh before assignment")
        changed = deepcopy(task)
        changed["assigned_knight"] = target
        changed["metadata"] = {**task["metadata"], "assigned_knight": target, "execution_target": "remote"}
        changed["version"] = task["version"] + 1
        self.repo.save(changed, expected_version=expected_version)
        saved = self.repo.get(task_id)
        self._tasks[task_id] = saved
        if task_id not in self._queue:
            self._queue.append(task_id)
        return deepcopy(saved)

    @synchronized
    def claim_next(self) -> dict[str, Any] | None:
        # Another controller process may have durably admitted or requeued work.
        self._refresh_queued()
        for _ in range(len(self._queue)):
            task_id = self._queue.popleft()
            task = self._tasks.get(task_id)
            if task and task["status"] in ["queued", "QUEUED"]:
                assigned = task.get("assigned_knight") or task.get("metadata", {}).get("assigned_knight")
                if task.get("metadata", {}).get("execution_target") == "remote" or (assigned and assigned not in {"planner", "coder", "researcher", "memory", "security"}):
                    self._queue.append(task_id)
                    continue
                claimed = self.repo.claim(task_id, task["version"], assigned_knight=assigned)
                if claimed:
                    self._tasks[task_id] = claimed
                    return deepcopy(claimed)
                current = self.repo.get(task_id)
                if current:
                    self._tasks[task_id] = current
        return None

    @synchronized
    def claim_remote(self, task_id, node_id, lease):
        task = self.get(task_id)
        if not task or task["status"].lower() != "queued":
            return None
        from backend.storage.resource_admission import task_requires_heavy
        if task_requires_heavy(task.get("metadata", {})):
            raise ValueError("Heavy remote tasks require atomic claim through claim_remote_atomically")
        claimed = self.repo.claim(task_id, task["version"], status="leased", assigned_knight=node_id,
                                  lease_id=lease.lease_id, fencing_token=lease.fencing_token)
        if claimed:
            self._tasks[task_id] = claimed
        return deepcopy(claimed)

    @synchronized
    def claim_remote_atomically(self, task_id, node_id, capability, leases, expected_version=None):
        task = self.repo.get(task_id)
        if not task:
            return None
        if expected_version is not None and task['version'] != expected_version:
            return None
        assigned=task.get('assigned_knight') or task.get('metadata',{}).get('assigned_knight')
        if assigned and assigned != node_id:
            return None
        lease = leases.issue_and_claim(task_id, node_id, capability, task["version"])
        if not lease:
            return None
        claimed = self.repo.get(task_id)
        self._tasks[task_id] = claimed
        return deepcopy(claimed)

    @synchronized
    def complete(self, task_id: str, result: dict[str, Any], *, execution_id: str | None = None) -> dict[str, Any]:
        task = deepcopy(self._require_running(task_id, execution_id))
        expected_version = task.get("version", 1)
        task.update(status="completed", result=result, completed_at=_timestamp())
        task["version"] = expected_version + 1
        from backend.storage.resource_admission import task_requires_heavy, verified_process_stop_evidence
        if task_requires_heavy(task.get("metadata", {})):
            evidence = verified_process_stop_evidence(result)
            if evidence is None:
                raise ValueError("Heavy task completion requires independently verified process-exit evidence")
            self._save_versioned(
                task, expected_version,
                resource_release_evidence={"task_id": task_id, **evidence},
                resource_release_reason="verified_local_process_exit",
                resource_holder_token=task.get("execution_id"),
            )
        else:
            self._save_versioned(task, expected_version)
        self._tasks[task_id] = task
        try:
            self._queue.remove(task_id)
        except ValueError:
            pass
        return deepcopy(task)

    @synchronized
    def accept_leased_result(self, lease_manager, task_id: str, node_id: str, lease_id: str,
                             fencing_token: int, expected_version: int, *, result=None, error=None) -> dict[str, Any]:
        """Commit a signed worker outcome through the existing durable lease authority."""
        try:
            accepted = lease_manager.accept_result(
                task_id, node_id, lease_id, fencing_token, expected_version,
                result=result, error=error,
            )
        except (PermissionError, ValueError):
            self._refresh_task(task_id)
            raise
        self._tasks[task_id] = accepted
        try:
            self._queue.remove(task_id)
        except ValueError:
            pass
        return deepcopy(accepted)

    @synchronized
    def fail(self, task_id: str, error: str, *, execution_id: str | None = None) -> dict[str, Any]:
        task = deepcopy(self._require_running(task_id, execution_id))
        expected_version = task.get("version", 1)
        from backend.storage.resource_admission import task_requires_heavy
        if task_requires_heavy(task.get("metadata", {})):
            self.repo.ensure_resource_recovery(
                task_id, task.get("assigned_knight") or "controller-local",
                task.get("execution_id") or ("legacy:" + task_id),
                "heavy_task_failed_without_process_stop_evidence",
            )
            slot = self.repo.resource_slot_status()
            task.update(status="RECOVERY_REQUIRED", error=error, completed_at=None)
            task["version"] = expected_version + 1
            options = {}
            if slot and slot.get("task_id") == task_id:
                options = {
                    "resource_slot_state": "RECOVERY_REQUIRED",
                    "resource_slot_reason": "heavy_task_failed_without_process_stop_evidence",
                    "resource_holder_token": slot.get("holder_token"),
                }
            self._save_versioned(task, expected_version, **options)
        else:
            task.update(status="failed", error=error, completed_at=_timestamp())
            task["version"] = expected_version + 1
            self._save_versioned(task, expected_version)
        self._tasks[task_id] = task
        try:
            self._queue.remove(task_id)
        except ValueError:
            pass
        return deepcopy(task)

    @synchronized
    def retry_or_fail(self, task_id: str, error: str, *, execution_id: str | None = None) -> dict[str, Any]:
        task = deepcopy(self._require_running(task_id, execution_id))
        expected_version = task.get("version", 1)
        from backend.storage.resource_admission import task_requires_heavy
        if task_requires_heavy(task.get("metadata", {})):
            self.repo.ensure_resource_recovery(
                task_id, task.get("assigned_knight") or "controller-local",
                task.get("execution_id") or ("legacy:" + task_id),
                "heavy_execution_outcome_ambiguous_no_automatic_retry",
            )
            slot = self.repo.resource_slot_status()
            task.update(status="RECOVERY_REQUIRED", error=error, completed_at=None)
            task["version"] = expected_version + 1
            options = {}
            if slot and slot.get("task_id") == task_id:
                options = {
                    "resource_slot_state": "RECOVERY_REQUIRED",
                    "resource_slot_reason": "heavy_execution_outcome_ambiguous_no_automatic_retry",
                    "resource_holder_token": slot.get("holder_token"),
                }
            self._save_versioned(task, expected_version, **options)
        elif task["attempt"] < task["max_attempts"]:
            task.update(status="queued", error=error, started_at=None,
                        completed_at=None, result=None, execution_id=None)
            task["version"] = expected_version + 1
            self._save_versioned(task, expected_version)
        else:
            task.update(status="failed", error=error, completed_at=_timestamp())
            task["version"] = expected_version + 1
            self._save_versioned(task, expected_version)
        self._tasks[task_id] = task
        try:
            self._queue.remove(task_id)
        except ValueError:
            pass
        if task["status"] == "queued":
            self._queue.append(task_id)
        return deepcopy(task)

    @synchronized
    def cancel(self, task_id: str) -> dict[str, Any]:
        task = self.repo.get(task_id)
        if task is None:
            self._tasks.pop(task_id, None)
            raise KeyError(task_id)
        if str(task["status"]).lower() not in ["queued", "waiting_approval"]:
            raise ValueError("Only queued tasks or tasks waiting for approval can be cancelled")
        expected_version = task.get("version", 1)
        task = deepcopy(task)
        task.update(status="cancelled", cancellation_requested=True, completed_at=_timestamp(),
                    execution_id=None)
        task["version"] = expected_version + 1
        resource_options = {}
        from backend.storage.resource_admission import task_requires_heavy
        if task_requires_heavy(task.get("metadata", {})):
            slot = self.repo.resource_slot_for_task(task_id)
            if slot and slot.get("state") == "WAITING_APPROVAL":
                resource_options = {
                    "resource_release_evidence": {
                        "kind": "owner_cancelled_before_execution",
                        "task_id": task_id,
                        "actor": "owner",
                        "approval_id": task.get("metadata", {}).get("approval_id"),
                    },
                    "resource_release_reason": "owner_cancelled_before_execution",
                    "resource_holder_token": slot.get("holder_token"),
                }
            elif slot:
                raise ValueError("Heavy task has unresolved process state; owner recovery is required before cancellation")
        self._save_versioned(task, expected_version, **resource_options)
        self._tasks[task_id] = task
        try:
            self._queue.remove(task_id)
        except ValueError:
            pass
        return deepcopy(task)

    @synchronized
    def counts(self) -> dict[str, int]:
        self.load_persisted_tasks()
        return {status: sum(str(task.get("status", "")).lower() == status
                            for task in self._tasks.values())
                for status in ("queued", "running", "completed", "failed", "cancelled", "recovery_required")}

    def _require_running(self, task_id: str, execution_id: str | None = None) -> dict[str, Any]:
        task = self.repo.get(task_id)
        if task is None:
            self._tasks.pop(task_id, None)
            raise KeyError(task_id)
        self._tasks[task_id] = task
        if str(task.get("status", "")).lower() not in ["running", "leased"]:
            raise ValueError("Only running or leased tasks can change to a terminal state")
        current_execution = task.get("execution_id")
        if current_execution is not None and (
            not isinstance(execution_id, str) or execution_id != current_execution
        ):
            raise ValueError("Task execution identity changed or is missing; stale result rejected")
        if current_execution is None and execution_id is not None:
            raise ValueError("Task has no active execution identity")
        return task
