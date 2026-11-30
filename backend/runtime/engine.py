"""The runnable Kingdom runtime core."""

from __future__ import annotations

import asyncio
from typing import Any
from threading import RLock

from backend.events.event_bus import EventBus
from backend.intelligence.ai_map import AIMap
from backend.memory.service import MemoryService
from backend.models.service import ModelService
from backend.runtime.modes import MODES
from backend.runtime.policy import ExecutionPolicy
from backend.runtime.scheduler import Scheduler
from backend.runtime.tasks import TaskManager
from backend.runtime.resilience import (
    IdempotencyManager,
    CircuitBreakerEngine,
    DeadLetterQueue,
    ReconciliationEngine,
    RateLimiterEngine,
    CircuitState,
)
from backend.security.capabilities import ALL_CAPABILITIES
from backend.security.zero_trust import ZeroTrust
from backend.state import STATE
from backend.system.compatibility import (
    CENTIPEDE_API_CONTRACT_VERSION,
    CENTIPEDE_PROTOCOL,
    KINGDOM_PRODUCT_VERSION,
)
from backend.swarm.manager import SwarmManager


class RuntimeEngine:
    def __init__(self) -> None:
        self.events = EventBus()
        self.security = ZeroTrust()
        self.tasks = TaskManager()
        self.swarm = SwarmManager(self.events.publish, security=self.security)
        self.models = ModelService()
        self.memory = MemoryService()
        self.maps = AIMap()
        self.scheduler = Scheduler(
            self._process_next_task,
            on_error=lambda error_type, failures: self.events.publish(
                "runtime.scheduler_tick_error",
                {"error_type": error_type, "consecutive_failures": failures,
                 "notice": "Task polling has paused for bounded retry; durable tasks remain authoritative."},
            ),
        )
        self.idempotency = IdempotencyManager()
        self.circuit_breaker = CircuitBreakerEngine()
        self.dlq = DeadLetterQueue()
        self.rate_limiter = RateLimiterEngine()
        self.execution_policy = ExecutionPolicy()
        # Resolve dynamically so replacement/test policy instances remain authoritative.
        self.security.owner_policy = self
        for apprentice in self.swarm.registry._knights.values():
            apprentice.zero_trust.owner_policy = self
        self.dispatch_lock = RLock()
        self.restore_computer_grants()
        from backend.runtime.missions import MissionService
        from backend.storage.db import db
        self.missions = MissionService(self, db)

    def get(self):
        """Owner policy authority used by the execution security boundary."""
        return self.execution_policy.get()

    def restore_computer_grants(self):
        import json
        from backend.storage.db import db
        with db.get_connection() as conn:
            row = conn.execute("SELECT value_json FROM runtime_state WHERE key='computer_worker_grants'").fetchone()
        if row:
            for role, capabilities in json.loads(row[0]).items():
                self.grant_computer_tools(role, capabilities, persist=False)

    def grant_computer_tools(self, role, capabilities, persist=True):
        import json, time
        from backend.storage.db import db
        from backend.runtime.computer_tools import TOOL_CAPABILITIES
        if role not in self.swarm.registry._knights or not isinstance(capabilities, list) or not set(capabilities) <= set(TOOL_CAPABILITIES.values()):
            raise ValueError('Choose an installed Apprentice and supported computer capabilities')
        for security in (self.security, self.swarm.registry.get(role).zero_trust):
            current = security.nodes.get_node_capabilities(role)
            security.nodes.update_node_capabilities(role, (current - set(TOOL_CAPABILITIES.values())) | set(capabilities))
        if persist:
            with db.get_connection() as conn:
                row = conn.execute("SELECT value_json FROM runtime_state WHERE key='computer_worker_grants'").fetchone()
                grants = json.loads(row[0]) if row else {}
                grants[role] = capabilities
                conn.execute("INSERT INTO runtime_state VALUES('computer_worker_grants',?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at", (json.dumps(grants), time.time())); conn.commit()
            self.events.publish('apprentice.tools_changed', {'role': role, 'capabilities': capabilities, 'actor': 'owner'})
        return {'role': role, 'capabilities': capabilities}

    async def initialize(self) -> dict[str, Any]:
        return await self.start()

    def reconcile_startup_tasks(self) -> list[dict[str, Any]]:
        from backend.runtime.bounded_function_tests import TOOL as FUNCTION_TOOL
        running_tasks = self.tasks.list("running")
        recovered = []
        for task in running_tasks:
            rec_task = self.tasks.transition_task(
                task["id"],
                new_status="RECOVERY_REQUIRED",
                updates={"error": "Process restarted while task was running. Reconciled to RECOVERY_REQUIRED."}
            )
            self.events.publish("task.recovery_required", rec_task)
            if task.get("metadata", {}).get("tool") in {"text.analyze@1.0.0", "code.python.analyze@1.0.0", FUNCTION_TOOL}:
                rec_task = self.tasks.transition_task(task["id"], "queued", {"error": "Restarted idempotent analysis safely requeued"})
                self.events.publish("task.requeued", rec_task)
            recovered.append(rec_task)
        return recovered

    def autostart_requested(self):
        import json
        with self.execution_policy.db.get_connection() as conn:
            row = conn.execute("SELECT value_json FROM runtime_state WHERE key='runtime_owner_start_intent'").fetchone()
        try:
            return bool(row and json.loads(row[0]).get('enabled') is True)
        except (ValueError, TypeError, AttributeError):
            return False

    def remember_start_intent(self, enabled):
        import json, time
        with self.execution_policy.db.get_connection() as conn:
            conn.execute("INSERT INTO runtime_state(key,value_json,updated_at) VALUES('runtime_owner_start_intent',?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                         (json.dumps({'enabled': enabled}), time.time()))
            conn.commit()

    async def start(self, persist=True) -> dict[str, Any]:
        if persist:
            self.remember_start_intent(True)
        if self.scheduler.running:
            return {'status': 'already_running', **self.status()}
        self.reconcile_startup_tasks()
        started = await self.scheduler.start()
        STATE["running"] = self.scheduler.running
        if started:
            self.events.publish("runtime.started", {"mode": STATE["mode"]})
        return {"status": "started" if started else "already_running", **self.status()}

    async def stop(self, persist=True) -> dict[str, Any]:
        if persist:
            self.remember_start_intent(False)
        stopped = await self.scheduler.stop()
        STATE["running"] = self.scheduler.running
        if stopped:
            self.events.publish("runtime.stopped", {"mode": STATE["mode"]})
        return {"status": "stopped" if stopped else "already_stopped", **self.status()}

    def status(self) -> dict[str, Any]:
        return {
            **STATE,
            # `version` is the stable Kingdom product identity expected by
            # Centipede. Preserve the SemVer value for update and release tooling.
            "version": KINGDOM_PRODUCT_VERSION,
            "release_version": STATE["version"],
            "contract_version": CENTIPEDE_API_CONTRACT_VERSION,
            "protocol": dict(CENTIPEDE_PROTOCOL),
            "capabilities": sorted(ALL_CAPABILITIES),
            "scheduler_running": self.scheduler.running,
            "scheduler_health": self.scheduler.health(),
            "tasks": self.tasks.counts(),
            "resource_admission": self.tasks.resource_admission.status(),
            "autonomy_level": self.execution_policy.get()["level"],
        }

    def set_autonomy(self, level: int) -> dict[str, Any]:
        previous = self.execution_policy.get()["level"]
        result = self.execution_policy.set(level)
        self.events.publish("runtime.autonomy_changed", {"previous": previous, "level": level, "actor": "owner"})
        return result

    def emergency_stop(self, operator: str, reason: str) -> dict[str, Any]:
        """Owner stop: fence durable work before returning; never replay effects."""
        if operator != 'owner':
            raise PermissionError('Authenticated owner required for emergency stop')
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise ValueError('Supply a bounded emergency stop reason')
        from backend.cluster.task_leasing import task_lease_manager
        from backend.memory.portable_vault import clean_text
        leases = getattr(self, 'lease_manager', task_lease_manager)
        if leases.db.db_path.resolve() != self.tasks.repo.db.db_path.resolve():
            raise ValueError('Emergency stop requires the authoritative task/lease database')
        with self.dispatch_lock:
            result = leases.emergency_stop(operator, clean_text(reason.strip()))
            self.tasks.load_persisted_tasks()
            self.execution_policy.set(0)
            self.events.publish('runtime.emergency_stopped', result)
            return {'status': 'emergency_stopped', 'autonomy_level': 0, **result}

    def assert_execution_allowed(self, task_id, version):
        """Last-mile admission for deferred local operations, not task metadata."""
        from backend.cluster.task_leasing import TaskLeaseManager
        with self.dispatch_lock, self.tasks.repo.db.get_connection() as conn:
            if TaskLeaseManager.stopped(conn):
                raise PermissionError('Owner emergency stop is latched')
            task = conn.execute('SELECT status,cancellation_requested,version FROM tasks WHERE id=?', (task_id,)).fetchone()
            if (not task or task['cancellation_requested'] or task['status'].lower() not in {'running', 'leased'}
                    or type(version) is not int or task['version'] != version):
                raise PermissionError('Execution task is stopped, stale, or no longer running')

    def reset_emergency_stop(self, operator: str, stop_id: str) -> dict[str, Any]:
        if operator != 'owner':
            raise PermissionError('Authenticated owner required for emergency reset')
        from backend.cluster.task_leasing import task_lease_manager
        leases = getattr(self, 'lease_manager', task_lease_manager)
        with self.dispatch_lock:
            self.execution_policy.set(0)
            leases.reset_emergency_stop(stop_id)
            result = {'status': 'emergency_reset', 'autonomy_level': 0, 'stop_id': stop_id}
            self.events.publish('runtime.emergency_reset', result)
            return result

    def get_mode(self) -> str:
        return STATE["mode"]

    def set_mode(self, mode: str) -> dict[str, Any]:
        if mode not in MODES:
            raise ValueError(f"Unsupported runtime mode: {mode}")
        previous = STATE["mode"]
        STATE["mode"] = mode
        self.events.publish("runtime.mode_changed", {"previous": previous, "mode": mode})
        return {"mode": mode}

    def create_task(self, task_type: str = "generic", payload: dict[str, Any] | None = None) -> dict[str, Any]:
        meta = {"type": task_type, "payload": payload or {}}
        prompt = payload.get("query") if isinstance(payload, dict) else str(payload)
        return self.submit_task(prompt or task_type, meta)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        return self.tasks.get(task_id)

    def submit_task(self, prompt: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        meta = metadata or {}
        from backend.runtime.computer_tools import TOOL_CAPABILITIES
        from backend.runtime.bounded_function_tests import TOOL as FUNCTION_TOOL
        if meta.get('tool') == FUNCTION_TOOL:
            if meta.get('subtasks') or meta.get('execution_target') == 'remote' or meta.get('offload'):
                raise ValueError('Bounded function checks require one local retained execution')
            meta = {**meta, 'capability':'compute', 'max_attempts':1}
        if meta.get('tool') in TOOL_CAPABILITIES:
            if meta.get('subtasks'): raise ValueError('Computer operations must be one exact reviewed task')
            meta = {**meta, 'capability': TOOL_CAPABILITIES[meta['tool']]}
        if meta.get('tool') == 'build.run@1.0.0':
            from backend.runtime.remote_build import BuildSpec
            BuildSpec.model_validate(meta.get('tool_parameters'))
            if meta.get('subtasks') or meta.get('execution_target') != 'remote' or not meta.get('assigned_knight'):
                raise ValueError('Builds require one exact reviewed remote computer task')
            meta = {**meta, 'capability': 'process.execute', 'max_attempts': 1}
        if meta.get('offload') and self.execution_policy.get()['level'] == 5 and meta.get('tool') in {'text.analyze@1.0.0', 'code.python.analyze@1.0.0'}:
            from backend.cluster.hierarchy import offload_candidate
            from backend.cluster.node_registry import node_registry
            from backend.cluster.task_leasing import task_lease_manager
            leases = getattr(self, 'lease_manager', task_lease_manager)
            decision_report = {}
            target = offload_candidate(node_registry, 'compute', outcomes=self.tasks.repo.list_all(), tool=meta['tool'], busy_nodes=leases.busy_node_ids(), decision_report=decision_report)
            meta = {**meta, 'decision_selector': decision_report}
            if target:
                meta = {**meta, 'execution_target': 'remote', 'assigned_knight': target, 'capability': 'compute', 'offload_reason': 'Approved computer selected using fresh capacity and controller-verified outcomes for this tool'}
            else:
                meta = {**meta, 'offload_reason': 'No healthy approved computer with fresh load evidence; executing locally'}
        actor = meta.get("actor", "system")
        cap = meta.get("capability", "node.execute")

        # Prompt firewall check on task creation
        try:
            self.security.firewall.inspect(prompt)
        except Exception as exc:
            self.security.audit.record(
                actor=actor,
                operation="submit_task",
                capability=cap,
                decision="DENIED",
                reason=f"Task rejected by security firewall: {exc}",
                metadata={"prompt_length": len(prompt)},
            )
            raise ValueError(f"Task rejected by security firewall: {exc}") from exc

        task = self.tasks.create(prompt, meta)
        self.events.publish("task.queued", task)
        return task

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        task = self.tasks.cancel(task_id)
        approval = task.get("metadata", {}).get("approval_id")
        if approval:
            try:
                self.security.approvals.cancel(approval)
            except (KeyError, ValueError):
                pass  # A decided request cannot execute a cancelled task.
        self.events.publish("task.cancelled", task)
        return task

    async def _process_next_task(self) -> None:
        # Modes affect polling cadence, not authority or capability grants.
        self.scheduler._interval_seconds = {"persistent": 0.1, "burst": 0.02, "adaptive": 0.1 if self.tasks.counts().get("queued", 0) else 0.5}.get(STATE["mode"], 0.1)
        if self.execution_policy.get()["level"] == 0:
            return
        self.recover_remote_tasks()
        self.missions.advance_all()
        await asyncio.to_thread(self.tasks.wake_resource_waiters)
        task = self.tasks.claim_next()
        if task is None:
            return
        try:
            # Audit/event publication belongs inside the claimed task's failure
            # envelope. If the event bus fails after the DB claim, we must
            # reconcile the task instead of leaving it forever RUNNING.
            self.events.publish("task.running", task)
            # Zero-trust policy check before executing task
            auth_res = self.authorize_task(task)
            if not auth_res["authorized"] and auth_res.get("approval_id"):
                waiting = await asyncio.to_thread(
                    self.tasks.transition_task,
                    task["id"],
                    "WAITING_APPROVAL",
                    {"metadata": {**task["metadata"], "approval_id": auth_res["approval_id"]}},
                )
                self.events.publish("task.waiting_approval", waiting)
                return
            if not auth_res["authorized"]:
                raise PermissionError(f"Security policy denied task execution: {auth_res['reason']}")

            admission = await asyncio.to_thread(
                self.tasks.resource_admission.acquire, task["id"], "local"
            )
            if not admission["acquired"]:
                if admission.get("reason") in {"slot_busy", "slot_record_invalid", "holder_mismatch"}:
                    try:
                        await asyncio.to_thread(
                            self.tasks.transition_task,
                            task["id"],
                            "WAITING_RESOURCE",
                            {"error": "Fleet heavy-job slot is occupied; no process was started."},
                        )
                    except (KeyError, ValueError):
                        pass  # A concurrent stop/recovery transition remains authoritative.
                    self.events.publish("task.waiting_resource", {
                        "task_id": task["id"],
                        "holder_task_id": admission.get("holder_task_id"),
                        "reason": admission.get("reason"),
                    })
                elif admission.get("reason") == "task_metadata_invalid":
                    try:
                        failed = await asyncio.to_thread(
                            self.tasks.transition_task,
                            task["id"],
                            "FAILED",
                            {"error": "Task metadata was invalid; execution was denied before process start."},
                        )
                        self.events.publish("task.failed", {"task_id": task["id"], "reason": "task_metadata_invalid"})
                    except (KeyError, ValueError):
                        self.events.publish("task.resource_admission_blocked", {
                            "task_id": task["id"], "reason": "task_metadata_invalid"
                        })
                else:
                    self.events.publish("task.resource_admission_blocked", {
                        "task_id": task["id"], "reason": admission.get("reason", "unknown")
                    })
                return
            if admission.get("required") and admission.get("created"):
                self.events.publish("task.resource_slot_acquired", {
                    "task_id": task["id"], "holder_id": "local"
                })

            result = await self.swarm.execute(task)
            if not result.get("results") or any(r.get("verification", {}).get("state") != "VERIFIED" for r in result["results"]):
                raise RuntimeError("Independent execution evidence is required for completion")
            completed = await asyncio.to_thread(self.tasks.complete, task["id"], result)
            self.memory.record_task(completed)
            self.events.publish("task.completed", completed)
        except Exception as exc:
            current = await asyncio.to_thread(self.tasks.repo.get, task['id'])
            if current and current.get('cancellation_requested') and current['status'] == 'RECOVERY_REQUIRED':
                self.events.publish('task.recovery_required', current)
                return  # Never requeue stopped work after its old execution returns.
            recovered = await asyncio.to_thread(self.tasks.retry_or_fail, task["id"], str(exc))
            if recovered["status"] == "failed":
                self.memory.record_task(recovered)
                actor_id = task.get("metadata", {}).get("actor", "system")
                self.dlq.push(task_id=task["id"], actor=actor_id, operation=f"Execute task {task['id']}",
                              failure_reason=str(exc), retry_count=recovered.get("retries", 0), metadata=task.get("metadata", {}))
            event_type = "task.requeued" if recovered["status"] == "queued" else "task.failed"
            self.events.publish(event_type, recovered)

    def authorize_task(self, task, *, execution_node=None, execution_capability=None):
        """Same exact owner approval boundary for local execution and remote dispatch."""
        from backend.runtime.standing_review import task_allowed
        if not task_allowed(self,task):
            return {'authorized':False,'reason':'Standing review consent or exact mission task binding changed','approval_id':None}
        actor = task["metadata"].get("actor", "system")
        capability = task["metadata"].get("capability", "node.execute")
        approval_id = task["metadata"].get("approval_id")
        policy = self.execution_policy.get()
        return self.security.authorize(
                actor_id=actor,
                token=(self.security.nodes.get_node(actor) or {}).get("token"),
                capability=capability,
                operation=f"Execute task {task['id']}",
                prompt=task["prompt"],
                approval_id=approval_id,
                require_human_approval=self.execution_policy.requires_approval(task),
                parameters={"task_id": task["id"], "prompt": task["prompt"],
                            "execution_context": {"node": execution_node,
                                "placement": "local" if execution_node is None else "remote",
                                "capability": execution_capability or capability,
                                "policy_level": policy["level"],
                                "policy_revision": policy.get("revision", "unversioned")},
                            "metadata": {k: v for k, v in task["metadata"].items() if k != "approval_id"}},
            )

    def dispatch_remote_task(self, task_id, node_id, capability, leases):
        with self.dispatch_lock:
            task = self.tasks.repo.get(task_id)
            if self.execution_policy.get()["level"] == 0 or not task or task["status"].lower() != "queued":
                return None
            meta=task.get('metadata',{})
            target=task.get('assigned_knight') or meta.get('assigned_knight')
            if target and target!=node_id:
                return None
            if meta.get('group_id'):
                from backend.cluster.hierarchy_api import hierarchy
                try:hierarchy.authorize_assignment('owner',meta['group_id'],node_id)
                except PermissionError:return None
            from backend.cluster.node_registry import node_registry
            from backend.cluster.power_policy import power_budget
            node=node_registry.get_node(node_id)
            measured=(getattr(node,'connection_metadata',{}) or {}).get('load_metrics',{})
            short_tools={'text.analyze@1.0.0','code.python.analyze@1.0.0'}
            estimated=10 if task.get('metadata',{}).get('tool') in short_tools else 180
            if not power_budget(measured.get('power'),estimated)['allowed']:
                self.events.publish('task.waiting_power',{'task_id':task_id,'node_id':node_id})
                return None
            if task.get('metadata', {}).get('tool') == 'build.run@1.0.0':
                from backend.cluster.hierarchy import offload_candidate
                from backend.cluster.node_registry import node_registry
                if capability != 'process.execute' or offload_candidate(node_registry, capability,
                        members=[node_id], busy_nodes=leases.busy_node_ids()) != node_id:
                    return None
            auth = self.authorize_task(task, execution_node=node_id, execution_capability=capability)
            if not auth["authorized"]:
                if auth.get("approval_id"):
                    waiting = self.tasks.transition_task(task_id, "WAITING_APPROVAL",
                        {"metadata": {**task["metadata"], "approval_id": auth["approval_id"]}})
                    self.events.publish("task.waiting_approval", waiting)
                return None
            admission = self.tasks.resource_admission.acquire(
                task_id, holder_id=node_id, allow_queued=True
            )
            if not admission["acquired"]:
                if admission.get("required"):
                    self.events.publish("task.waiting_resource", {
                        "task_id": task_id, "node_id": node_id,
                        "holder_task_id": admission.get("holder_task_id"),
                        "reason": admission.get("reason"),
                    })
                return None
            try:
                claimed = self.tasks.claim_remote_atomically(
                    task_id, node_id, capability, leases, expected_version=task['version']
                )
                if claimed is None and admission.get("created"):
                    self.tasks.resource_admission.release_unstarted(task_id, node_id)
                return claimed
            except Exception:
                if admission.get("created"):
                    self.tasks.resource_admission.release_unstarted(task_id, node_id)
                raise

    def recover_remote_tasks(self):
        from backend.cluster.task_leasing import task_lease_manager
        from backend.cluster.node_registry import node_registry
        import time
        from backend.cluster.heartbeat import heartbeat_manager
        leases = getattr(self, "lease_manager", task_lease_manager)
        heartbeat_manager.evaluate_cluster_health()
        for task in self.tasks.list('queued'):
            meta = task.get('metadata', {})
            if meta.get('offload') and meta.get('execution_target') == 'remote':
                node = node_registry.get_node(task.get('assigned_knight'))
                if not node or node.node_state not in {'APPROVED','CONNECTED'} or time.time() - node.last_heartbeat > 45:
                    with self.dispatch_lock:
                        current = self.tasks.get(task['id'])
                        if current and current['status'] == 'queued':
                            current_meta=current.get('metadata',{})
                            if (not current_meta.get('offload') or current_meta.get('group_id')
                                    or current_meta.get('execution_target')!='remote'
                                    or current.get('assigned_knight')!=task.get('assigned_knight')):
                                continue
                            recovered = self.tasks.transition_task(task['id'], 'queued', {'assigned_knight': None,
                                'metadata': {**current_meta, 'assigned_knight':None, 'execution_target': 'local', 'offload_reason': 'Offload computer unavailable before dispatch; retained locally'}})
                            self.events.publish('task.offload_fallback', recovered)
        for task in self.tasks.list("leased"):
            node = node_registry.get_node(task.get("assigned_knight"))
            try:
                # The database is authoritative: another controller may have
                # revoked or replaced a lease since this process cached it.
                leases.validate_lease_execution(task['id'], task.get('assigned_knight'), task.get('fencing_token'))
                valid = bool(node and node.node_state in {'APPROVED', 'CONNECTED'})
            except PermissionError:
                valid = False
            if not valid:
                with self.dispatch_lock:
                    current = self.tasks.get(task['id'])
                    if not current or current['status'].lower() != 'leased':
                        continue
                    leases.revoke_lease(task['id'])
                    recovered = self.tasks.transition_task(task['id'], 'RECOVERY_REQUIRED',
                        {'error': 'Remote execution was interrupted; retained evidence requires review before retrying side effects.'})
                    if not current.get('metadata',{}).get('group_id') and current.get('metadata', {}).get('tool') in {'text.analyze@1.0.0', 'code.python.analyze@1.0.0'}:
                        recovered = self.tasks.transition_task(task['id'], 'queued',
                            {'assigned_knight': None, 'lease_id': None,
                             'error': 'Remote analysis lease unavailable; idempotent analysis safely requeued'})
                        self.events.publish('task.requeued', recovered)
                    else:
                        self.events.publish('task.recovery_required', recovered)
