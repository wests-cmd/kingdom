"""Durable task leases with transactional, exact monotonic fencing."""
import secrets
import time
import math
import json
from datetime import datetime, timezone
from threading import RLock
from typing import Optional
from pydantic import BaseModel, Field
from backend.storage.db import db
from backend.storage.resource_admission import (
    release_heavy_slot,
    reserve_heavy_slot,
    set_heavy_slot_state,
    task_requires_heavy,
    verified_process_stop_evidence,
)

class TaskLease(BaseModel):
    lease_id: str = Field(default_factory=lambda: f"lease_{secrets.token_hex(12)}")
    task_id: str
    assigned_node_id: str
    fencing_token: int
    capability_scope: str
    issued_at: float = Field(default_factory=time.time)
    expires_at: float
    revoked: bool = False

class TaskLeaseManager:
    def __init__(self, default_lease_ttl_sec=60.0, database=None):
        self.default_ttl = default_lease_ttl_sec
        self.db = database or db
        self.leases = {}
        self.fencing_sequence = {}
        self._lock = RLock()
        self._load_persisted_leases()

    @staticmethod
    def _from_row(row):
        return TaskLease(lease_id=row["lease_id"], task_id=row["task_id"],
            assigned_node_id=row["node_id"], fencing_token=row["fencing_token"],
            capability_scope=row["capability_scope"], issued_at=row["issued_at"],
            expires_at=row["expires_at"], revoked=bool(row["revoked"]))

    def _load_persisted_leases(self):
        with self.db.get_connection() as conn:
            rows = conn.execute("SELECT * FROM leases ORDER BY fencing_token ASC").fetchall()
        for row in rows:
            lease = self._from_row(row)
            self.leases[lease.task_id] = lease
            self.fencing_sequence[lease.task_id] = lease.fencing_token

    def _save_lease(self, lease):
        with self.db.get_connection() as conn:
            conn.execute("""INSERT INTO leases
                (lease_id, task_id, node_id, fencing_token, capability_scope, issued_at, expires_at, revoked)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(lease_id) DO UPDATE SET revoked=excluded.revoked, expires_at=excluded.expires_at""",
                (lease.lease_id, lease.task_id, lease.assigned_node_id, lease.fencing_token,
                 lease.capability_scope, lease.issued_at, lease.expires_at, int(lease.revoked)))
            conn.commit()

    def issue_lease(self, task_id, assigned_node_id, capability_scope, ttl_sec: Optional[float] = None):
        ttl = self.default_ttl if ttl_sec is None else ttl_sec
        if not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("Lease lifetime must be positive")
        with self._lock, self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if self.stopped(conn):
                raise PermissionError('Owner emergency stop is latched')
            from backend.cluster.capabilities import CapabilityAuthorizer, task_required_capabilities
            task_row = conn.execute("SELECT metadata_json FROM tasks WHERE id=?", (task_id,)).fetchone()
            if task_row is None:
                raise ValueError("Task no longer exists")
            metadata = json.loads(task_row["metadata_json"] or "{}")
            required_capability = metadata.get("capability", "compute") if isinstance(metadata, dict) else None
            required_capabilities = task_required_capabilities(metadata)
            if (required_capabilities is None or required_capability != capability_scope
                    or not all(CapabilityAuthorizer.is_capability_granted_in_transaction(
                        conn, assigned_node_id, required
                    ) for required in required_capabilities)):
                raise PermissionError("Worker no longer holds every required task capability")
            if task_requires_heavy(metadata):
                raise ValueError("Heavy tasks must use atomic issue_and_claim admission")
            if self._node_busy(conn, assigned_node_id, task_id):
                raise ValueError("Node already has an active task lease")
            seq = conn.execute("SELECT coalesce(max(fencing_token), 0)+1 FROM leases WHERE task_id=?", (task_id,)).fetchone()[0]
            lease = TaskLease(task_id=task_id, assigned_node_id=assigned_node_id,
                fencing_token=seq, capability_scope=capability_scope, expires_at=time.time()+ttl)
            conn.execute("UPDATE leases SET revoked=1 WHERE task_id=?", (task_id,))
            conn.execute("""INSERT INTO leases
                (lease_id, task_id, node_id, fencing_token, capability_scope, issued_at, expires_at, revoked)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
                (lease.lease_id, task_id, assigned_node_id, seq, capability_scope, lease.issued_at, lease.expires_at))
            conn.commit()
        self.leases[task_id] = lease
        self.fencing_sequence[task_id] = seq
        return lease

    def issue_and_claim(self, task_id, assigned_node_id, capability_scope, expected_version):
        """Atomically reserve one node slot and claim a queued task.

        BEGIN IMMEDIATE serializes competing managers, including separate
        processes. The persisted lease, rather than a manager's cache, owns
        capacity until revocation or expiry.
        """
        if not math.isfinite(self.default_ttl) or self.default_ttl <= 0:
            raise ValueError("Lease lifetime must be positive")
        with self._lock, self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if self.stopped(conn):
                conn.rollback()
                return None
            # Authorization and capability removal share this controller DB.
            # Recheck every live grant inside the same BEGIN IMMEDIATE transaction
            # that reserves capacity, creates the lease and claims the task.
            from backend.cluster.capabilities import CapabilityAuthorizer, task_required_capabilities
            if self._node_busy(conn, assigned_node_id, task_id):
                conn.rollback()
                return None
            task_row = conn.execute(
                "SELECT status, version, metadata_json FROM tasks WHERE id=?",
                (task_id,),
            ).fetchone()
            if (task_row is None or str(task_row["status"]).lower() != "queued"
                    or task_row["version"] != expected_version):
                conn.rollback()
                return None
            metadata = json.loads(task_row["metadata_json"] or "{}")
            required_capability = metadata.get("capability", "compute") if isinstance(metadata, dict) else None
            required_capabilities = task_required_capabilities(metadata)
            if (required_capabilities is None or required_capability != capability_scope
                    or not all(CapabilityAuthorizer.is_capability_granted_in_transaction(
                        conn, assigned_node_id, required
                    ) for required in required_capabilities)):
                conn.rollback()
                return None
            seq = conn.execute("SELECT coalesce(max(fencing_token),0)+1 FROM leases WHERE task_id=?", (task_id,)).fetchone()[0]
            lease = TaskLease(task_id=task_id, assigned_node_id=assigned_node_id, fencing_token=seq,
                              capability_scope=capability_scope, expires_at=time.time()+self.default_ttl)
            if task_requires_heavy(metadata):
                slot_token = reserve_heavy_slot(conn, task_id, assigned_node_id, lease.lease_id)
                if slot_token is None:
                    conn.rollback()
                    return None
            updated = conn.execute("UPDATE tasks SET status='leased',execution_id=?,assigned_knight=?,lease_id=?,fencing_token=?,attempt=attempt+1,version=version+1,started_at=?,completed_at=NULL,result_json=NULL,error=NULL,cancellation_requested=0,updated_at=? WHERE id=? AND lower(status)='queued' AND version=?",
                                   (lease.lease_id, assigned_node_id, lease.lease_id, seq, str(time.time()), time.time(), task_id, expected_version))
            if updated.rowcount != 1:
                conn.rollback()
                return None
            conn.execute("UPDATE leases SET revoked=1 WHERE task_id=?", (task_id,))
            conn.execute("INSERT INTO leases(lease_id,task_id,node_id,fencing_token,capability_scope,issued_at,expires_at,revoked) VALUES(?,?,?,?,?,?,?,0)",
                         (lease.lease_id, task_id, assigned_node_id, seq, capability_scope, lease.issued_at, lease.expires_at))
            conn.commit()
        self.leases[task_id] = lease
        self.fencing_sequence[task_id] = seq
        return lease

    @staticmethod
    def _node_busy(conn, node_id, replacing_task_id):
        # Called only inside a write transaction: checking and inserting must
        # never be separated or two independent managers can overbook a node.
        return conn.execute(
            "SELECT 1 FROM leases WHERE node_id=? AND task_id<>? "
            "AND revoked=0 AND expires_at>? LIMIT 1",
            (node_id, replacing_task_id, time.time()),
        ).fetchone() is not None

    def busy_node_ids(self):
        """Scheduling hint; issue_and_claim remains the atomic authority."""
        with self.db.get_connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT node_id FROM leases WHERE revoked=0 AND expires_at>?",
                (time.time(),),
            ).fetchall()
        return {row["node_id"] for row in rows}

    def validate_lease_execution(self, task_id, node_id, fencing_token):
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT * FROM leases WHERE task_id=? ORDER BY fencing_token DESC LIMIT 1", (task_id,)).fetchone()
        if not row:
            raise PermissionError("No active task lease")
        lease = self._from_row(row)
        self.leases[task_id] = lease
        if lease.revoked or time.time() >= lease.expires_at:
            raise PermissionError("Task lease has expired or was revoked")
        if lease.assigned_node_id != node_id:
            raise PermissionError("Node mismatch for task lease")
        if type(fencing_token) is not int or fencing_token != lease.fencing_token:
            raise PermissionError("Fencing token error: must exactly match the active lease")
        return True

    def accept_result(self, task_id, node_id, lease_id, fencing_token, expected_version, *, result=None, error=None):
        """Atomically accept one worker result against current task, lease, grants and stop state.

        The write transaction is the linearization point shared with lease revocation,
        capability changes, node revocation and emergency stop. A prior read/check is
        only an early rejection; it cannot authorize this durable state transition.
        """
        if type(fencing_token) is not int or type(expected_version) is not int:
            raise PermissionError("Task result requires exact integer lease and task versions")
        if (result is None) == (error is None):
            raise ValueError("Exactly one completed result or failure reason is required")
        result_json = json.dumps(result, ensure_ascii=False, allow_nan=False) if result is not None else None
        error_text = str(error)[:500] if error is not None else None

        from backend.cluster.capabilities import CapabilityAuthorizer
        from backend.storage.repository import TaskRepository
        repository = TaskRepository(self.db)

        with self._lock, self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if self.stopped(conn):
                raise PermissionError("Owner emergency stop is latched")

            task_row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if task_row is None:
                raise PermissionError("Task no longer exists")
            task = repository._row_to_dict(task_row)
            if (task.get("status", "").lower() != "leased"
                    or task.get("version") != expected_version
                    or task.get("execution_id") != lease_id
                    or task.get("lease_id") != lease_id
                    or task.get("assigned_knight") != node_id
                    or task.get("fencing_token") != fencing_token):
                raise PermissionError("Task state or lease changed before result acceptance")

            capability = task.get("metadata", {}).get("capability", "compute")
            from backend.cluster.capabilities import task_required_capabilities
            required_capabilities = task_required_capabilities(task.get("metadata", {}))
            if (required_capabilities is None or capability not in required_capabilities):
                raise PermissionError("Task capability requirements are invalid")
            lease_row = conn.execute(
                "SELECT * FROM leases WHERE task_id=? ORDER BY fencing_token DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            if lease_row is None:
                raise PermissionError("No durable task lease exists")
            expires_at = lease_row["expires_at"]
            if (lease_row["revoked"] or type(expires_at) not in (int, float)
                    or not math.isfinite(expires_at) or time.time() >= expires_at):
                raise PermissionError("Task lease has expired or was revoked")
            if (lease_row["lease_id"] != lease_id
                    or lease_row["node_id"] != node_id
                    or lease_row["fencing_token"] != fencing_token
                    or lease_row["capability_scope"] != capability):
                raise PermissionError("Task result does not match the current lease scope")
            if not all(CapabilityAuthorizer.is_capability_granted_in_transaction(
                conn, node_id, required
            ) for required in required_capabilities):
                raise PermissionError("Worker no longer holds every required task capability")

            now = time.time()
            heavy = task_requires_heavy(task.get("metadata", {}))
            process_evidence = verified_process_stop_evidence(result) if result is not None else None
            if heavy and result is not None and process_evidence:
                if not release_heavy_slot(conn, task_id, lease_id, process_evidence, "verified_remote_process_exit"):
                    raise PermissionError("Heavy resource slot changed before verified result acceptance")
                status = "completed"
                accepted_error = None
                completed_at = datetime.now(timezone.utc).isoformat()
            elif heavy:
                if not set_heavy_slot_state(
                    conn, task_id, lease_id, "RECOVERY_REQUIRED",
                    "remote_result_without_verified_process_stop_evidence",
                ):
                    raise PermissionError("Heavy resource slot changed before recovery hold")
                status = "RECOVERY_REQUIRED"
                accepted_error = (
                    "Heavy worker result lacks independent process-stop evidence; owner recovery is required. "
                    + (error_text or "No verified process-exit receipt was supplied.")
                )[:500]
                completed_at = None
            else:
                status = "completed" if result is not None else "failed"
                accepted_error = error_text
                completed_at = datetime.now(timezone.utc).isoformat()
            updated = conn.execute(
                """UPDATE tasks SET status=?,result_json=?,error=?,completed_at=?,
                   version=version+1,updated_at=?
                   WHERE id=? AND lower(status)='leased' AND version=?
                     AND lease_id=? AND fencing_token=? AND assigned_knight=?""",
                (status, result_json, accepted_error, completed_at, now, task_id,
                 expected_version, lease_id, fencing_token, node_id),
            )
            if updated.rowcount != 1:
                raise PermissionError("Task changed during result acceptance")
            revoked = conn.execute(
                """UPDATE leases SET revoked=1
                   WHERE lease_id=? AND task_id=? AND node_id=? AND fencing_token=? AND revoked=0""",
                (lease_id, task_id, node_id, fencing_token),
            )
            if revoked.rowcount != 1:
                raise PermissionError("Lease changed during result acceptance")
            accepted_row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            accepted = repository._row_to_dict(accepted_row)
            conn.commit()

        accepted_lease = self._from_row(lease_row)
        accepted_lease.revoked = True
        self.leases[task_id] = accepted_lease
        self.fencing_sequence[task_id] = accepted_lease.fencing_token
        return accepted

    def revoke_lease(self, task_id):
        with self.db.get_connection() as conn:
            conn.execute("UPDATE leases SET revoked=1 WHERE task_id=?", (task_id,))
            conn.commit()
        if task_id in self.leases:
            self.leases[task_id].revoked = True

    @staticmethod
    def stopped(conn):
        return conn.execute("SELECT 1 FROM runtime_state WHERE key='runtime_emergency_stop'").fetchone() is not None

    def emergency_status(self):
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT value_json FROM runtime_state WHERE key='runtime_emergency_stop'").fetchone()
        return json.loads(row[0]) if row else None

    def emergency_stop(self, operator, reason):
        """Durably fence all leases and task completions in one transaction."""
        record = {'operator': operator, 'reason': reason, 'stopped_at': time.time(),
                  'stop_id': secrets.token_hex(16)}
        with self._lock, self.db.get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute("INSERT INTO runtime_state(key,value_json,updated_at) VALUES('runtime_emergency_stop',?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                         (json.dumps(record), record['stopped_at']))
            revoked = conn.execute('UPDATE leases SET revoked=1 WHERE revoked=0').rowcount
            held = conn.execute("UPDATE tasks SET status='RECOVERY_REQUIRED',cancellation_requested=1,"
                "error='Owner emergency stop; independent recovery review required',version=version+1,updated_at=? "
                "WHERE lower(status) IN ('leased','running','verifying')", (record['stopped_at'],)).rowcount
            slot = conn.execute(
                "SELECT task_id,holder_token FROM resource_admissions WHERE resource_class='heavy' AND state='HELD'"
            ).fetchone()
            if slot:
                set_heavy_slot_state(
                    conn, slot["task_id"], slot["holder_token"], "RECOVERY_REQUIRED", "owner_emergency_stop"
                )
            conn.commit()
        for lease in self.leases.values(): lease.revoked = True
        return {**record, 'revoked_leases': revoked, 'held_tasks': held}

    def reset_emergency_stop(self, stop_id):
        """Compare the owner's current stop identity; never resume old tasks."""
        with self._lock, self.db.get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute("SELECT value_json FROM runtime_state WHERE key='runtime_emergency_stop'").fetchone()
            if not row or json.loads(row[0])['stop_id'] != stop_id:
                raise ValueError('Emergency stop changed; review the current stop before resetting')
            conn.execute("INSERT INTO runtime_state(key,value_json,updated_at) VALUES('runtime_emergency_stop_last_reset',?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at", (row[0], time.time()))
            conn.execute("DELETE FROM runtime_state WHERE key='runtime_emergency_stop'")
            conn.commit()

task_lease_manager = TaskLeaseManager()
