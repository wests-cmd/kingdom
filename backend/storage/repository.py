import json
import time
from uuid import uuid4
from backend.storage.db import db

class TaskRepository:

    def __init__(self, database=None):
        self.db = database or db

    def save(self, task, expected_version=None, *, create_only=False):
        """Insert new tasks without overwriting retained execution state.

        Legacy updates retain their version check; admission uses the atomic
        create-only branch and resolves any conflict from the authoritative DB.
        """
        if create_only and expected_version is not None:
            raise ValueError("Creation cannot specify an expected version")
        task_id = task["id"]
        now = time.time()
        input_json = json.dumps(task.get("input", {}))
        meta_json = json.dumps(task.get("metadata", {}))
        result_json = json.dumps(task.get("result")) if task.get("result") is not None else None
        created_at_val = task.get("created_at") or str(now)

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            insert_sql = """
            INSERT INTO tasks (
                id, execution_id, prompt, type, status, input_json, metadata_json,
                assigned_knight, attempt, max_attempts, started_at, completed_at,
                result_json, error, cancellation_requested, version, lease_id,
                fencing_token, idempotency_key, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            update_sql = """
            ON CONFLICT(id) DO UPDATE SET
                execution_id=excluded.execution_id,
                prompt=excluded.prompt,
                type=excluded.type,
                status=excluded.status,
                input_json=excluded.input_json,
                metadata_json=excluded.metadata_json,
                assigned_knight=excluded.assigned_knight,
                attempt=excluded.attempt,
                max_attempts=excluded.max_attempts,
                started_at=excluded.started_at,
                completed_at=excluded.completed_at,
                result_json=excluded.result_json,
                error=excluded.error,
                cancellation_requested=excluded.cancellation_requested,
                version=excluded.version,
                lease_id=excluded.lease_id,
                fencing_token=excluded.fencing_token,
                idempotency_key=excluded.idempotency_key,
                updated_at=excluded.updated_at
            WHERE ? IS NULL OR tasks.version = ?
            """
            values = (
                task_id,
                task.get("execution_id"),
                task.get("prompt"),
                task.get("type", "generic"),
                task.get("status", "queued"),
                input_json,
                meta_json,
                task.get("assigned_knight"),
                task.get("attempt", 0),
                task.get("max_attempts", 1),
                task.get("started_at"),
                task.get("completed_at"),
                result_json,
                task.get("error"),
                1 if task.get("cancellation_requested") else 0,
                task.get("version", 1),
                task.get("lease_id"),
                task.get("fencing_token", 0),
                task.get("idempotency_key"),
                created_at_val,
                now,
            )
            if create_only:
                cursor.execute(insert_sql + " ON CONFLICT(id) DO NOTHING", values)
                inserted = cursor.rowcount == 1
                conn.commit()
                return inserted
            cursor.execute(insert_sql + update_sql, (*values, expected_version, expected_version))
            if cursor.rowcount != 1:
                raise ValueError("Task state changed concurrently; stale write rejected")
            conn.commit()

    def get(self, task_id):
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_dict(row)

    def list_all(self, status=None, limit=100):
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            if limit is None and status:
                cursor.execute("SELECT * FROM tasks WHERE lower(status)=lower(?) ORDER BY created_at ASC", (status,))
            elif limit is None:
                cursor.execute("SELECT * FROM tasks ORDER BY created_at ASC")
            elif status:
                cursor.execute("SELECT * FROM tasks WHERE lower(status)=lower(?) ORDER BY updated_at DESC LIMIT ?", (status, limit))
            else:
                cursor.execute("SELECT * FROM tasks ORDER BY updated_at DESC LIMIT ?", (limit,))
            rows = cursor.fetchall()
            return [self._row_to_dict(r) for r in rows]

    def claim(self, task_id, expected_version, *, status="running", assigned_knight=None, lease_id=None, fencing_token=0):
        """Claim one queued version and issue a fresh execution identity for this attempt."""
        execution_id = lease_id or str(uuid4())
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            updated = conn.execute("""UPDATE tasks SET status=?, execution_id=?, started_at=?, completed_at=NULL,
                result_json=NULL, error=NULL, cancellation_requested=0, attempt=attempt+1,
                version=version+1, assigned_knight=?, lease_id=?, fencing_token=?, updated_at=?
                WHERE id=? AND lower(status)='queued' AND version=?
                AND NOT EXISTS (SELECT 1 FROM runtime_state WHERE key='runtime_emergency_stop')""",
                (status, execution_id, str(time.time()), assigned_knight, lease_id, fencing_token,
                 time.time(), task_id, expected_version))
            if updated.rowcount != 1:
                conn.rollback()
                return None
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            conn.commit()
            return self._row_to_dict(row)

    def _row_to_dict(self, row):
        keys = row.keys()
        return {
            "id": row["id"],
            "execution_id": row["execution_id"] if "execution_id" in keys else None,
            "prompt": row["prompt"] if "prompt" in keys else None,
            "type": row["type"],
            "status": row["status"],
            "input": json.loads(row["input_json"]) if "input_json" in keys and row["input_json"] else {},
            "metadata": json.loads(row["metadata_json"]) if "metadata_json" in keys and row["metadata_json"] else {},
            "assigned_knight": row["assigned_knight"],
            "attempt": row["attempt"] if "attempt" in keys and row["attempt"] is not None else 0,
            "max_attempts": row["max_attempts"] if "max_attempts" in keys and row["max_attempts"] is not None else 1,
            "started_at": row["started_at"] if "started_at" in keys else None,
            "completed_at": row["completed_at"] if "completed_at" in keys else None,
            "result": json.loads(row["result_json"]) if "result_json" in keys and row["result_json"] else None,
            "error": row["error"],
            "cancellation_requested": bool(row["cancellation_requested"]),
            "version": row["version"] if "version" in keys and row["version"] is not None else 1,
            "lease_id": row["lease_id"] if "lease_id" in keys else None,
            "fencing_token": row["fencing_token"] if "fencing_token" in keys and row["fencing_token"] is not None else 0,
            "idempotency_key": row["idempotency_key"] if "idempotency_key" in keys else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"]
        }


class KnightRepository:

    def __init__(self, database=None):
        self.db = database or db

    def save(self, knight):
        knight_id = knight["id"]
        now = time.time()
        node_state = knight.get("node_state", "CONNECTED")
        caps_json = json.dumps(knight.get("capabilities", []))
        granted = [] if node_state in {"REVOKED", "QUARANTINED"} else knight.get("granted_capabilities", [])
        granted_caps_json = json.dumps(granted)
        pub_ident_json = json.dumps(knight.get("public_identity")) if knight.get("public_identity") else None
        conn_meta_json = json.dumps(knight.get("connection_metadata", {}))
        hw_prof_json = json.dumps(knight.get("hardware_profile", {}))

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO knights (
                id, role, status, node_state, capabilities_json, granted_capabilities_json,
                current_task, health, is_local, last_heartbeat, public_identity_json,
                fingerprint, kingdom_id, connection_metadata_json, hardware_profile_json, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                role=excluded.role,
                status=excluded.status,
                node_state=excluded.node_state,
                capabilities_json=excluded.capabilities_json,
                granted_capabilities_json=excluded.granted_capabilities_json,
                current_task=excluded.current_task,
                health=excluded.health,
                is_local=excluded.is_local,
                last_heartbeat=excluded.last_heartbeat,
                public_identity_json=excluded.public_identity_json,
                fingerprint=excluded.fingerprint,
                kingdom_id=excluded.kingdom_id,
                connection_metadata_json=excluded.connection_metadata_json,
                hardware_profile_json=excluded.hardware_profile_json,
                updated_at=excluded.updated_at
            WHERE knights.node_state NOT IN ('REVOKED','QUARANTINED')
            """, (
                knight_id,
                knight.get("role", "knight"),
                knight.get("status", "idle"),
                node_state,
                caps_json,
                granted_caps_json,
                knight.get("current_task"),
                knight.get("health", "healthy"),
                1 if knight.get("is_local", True) else 0,
                knight.get("last_heartbeat", now),
                pub_ident_json,
                knight.get("fingerprint"),
                knight.get("kingdom_id"),
                conn_meta_json,
                hw_prof_json,
                knight.get("created_at", now),
                now
            ))
            applied = cursor.rowcount == 1
            conn.commit()
            return applied



    def register_pending_node(self, knight):
        """Atomically admit a fresh pairing without overwriting an approved or revoked identity."""
        if knight.get("node_state") != "PENDING_APPROVAL":
            raise ValueError("Pairing registration must begin in PENDING_APPROVAL")
        knight_id = knight["id"]
        now = time.time()
        capabilities_json = json.dumps(knight.get("capabilities", []))
        public_identity_json = json.dumps(knight.get("public_identity")) if knight.get("public_identity") else None
        connection_metadata_json = json.dumps(knight.get("connection_metadata", {}))
        hardware_profile_json = json.dumps(knight.get("hardware_profile", {}))
        fingerprint = knight.get("fingerprint")
        kingdom_id = knight.get("kingdom_id")

        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM knights WHERE id=?", (knight_id,)).fetchone()
            if row:
                current = self._row_to_dict(row)
                state = current["node_state"]
                if state in {"REVOKED", "QUARANTINED"}:
                    conn.rollback()
                    raise ValueError("Revoked or quarantined node identities cannot be re-enrolled; use a new node ID and key")
                if state in {"APPROVED", "CONNECTED", "DISCONNECTED", "RECONNECTING"}:
                    conn.rollback()
                    raise ValueError("This node identity is already approved; pairing cannot replace its grants")
                if current.get("fingerprint") and fingerprint and current["fingerprint"] != fingerprint:
                    conn.rollback()
                    raise ValueError("Pairing identity fingerprint changed; owner review is required")
                if current.get("kingdom_id") and kingdom_id and current["kingdom_id"] != kingdom_id:
                    conn.rollback()
                    raise ValueError("Pairing identity belongs to a different Kingdom")
                if state == "PENDING_APPROVAL":
                    conn.commit()
                    return current, False
                if state not in {"REJECTED", "DISCOVERED", "PAIRING", "VERIFYING"}:
                    conn.rollback()
                    raise ValueError("Current node state does not permit a new pairing request")

                updated = conn.execute("""UPDATE knights SET
                    role=?,status='PENDING_APPROVAL',node_state='PENDING_APPROVAL',
                    capabilities_json=?,granted_capabilities_json='[]',current_task=NULL,
                    health=?,is_local=?,last_heartbeat=?,public_identity_json=?,fingerprint=?,
                    kingdom_id=?,connection_metadata_json=?,hardware_profile_json=?,updated_at=?
                    WHERE id=? AND node_state=?""", (
                    knight.get("role", "knight"), capabilities_json,
                    knight.get("health", "healthy"), 1 if knight.get("is_local", False) else 0,
                    knight.get("last_heartbeat", 0), public_identity_json, fingerprint, kingdom_id,
                    connection_metadata_json, hardware_profile_json, now, knight_id, state
                ))
                if updated.rowcount != 1:
                    conn.rollback()
                    raise ValueError("Node state changed during pairing; request was not admitted")
            else:
                conn.execute("""INSERT INTO knights (
                    id,role,status,node_state,capabilities_json,granted_capabilities_json,
                    current_task,health,is_local,last_heartbeat,public_identity_json,
                    fingerprint,kingdom_id,connection_metadata_json,hardware_profile_json,created_at,updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    knight_id, knight.get("role", "knight"), "PENDING_APPROVAL", "PENDING_APPROVAL",
                    capabilities_json, "[]", None, knight.get("health", "healthy"),
                    1 if knight.get("is_local", False) else 0, knight.get("last_heartbeat", now),
                    public_identity_json, fingerprint, kingdom_id, connection_metadata_json,
                    hardware_profile_json, knight.get("created_at", now), now
                ))
            saved = conn.execute("SELECT * FROM knights WHERE id=?", (knight_id,)).fetchone()
            conn.commit()
            return self._row_to_dict(saved), True

    def approve_pending_node(self, node_id, granted_capabilities):
        """Commit the owner approval and grants in one serialized transaction."""
        grants_json = json.dumps(list(granted_capabilities))
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT node_state FROM knights WHERE id=?", (node_id,)).fetchone()
            if row is None:
                conn.commit()
                return None
            if row["node_state"] != "PENDING_APPROVAL":
                conn.rollback()
                raise ValueError("Only a fresh PENDING_APPROVAL pairing request can be approved")
            updated = conn.execute("""UPDATE knights
                SET node_state='APPROVED',status='APPROVED',granted_capabilities_json=?,updated_at=?
                WHERE id=? AND node_state='PENDING_APPROVAL'""",
                (grants_json, time.time(), node_id))
            if updated.rowcount != 1:
                conn.rollback()
                raise ValueError("Node state changed during approval; no capabilities were granted")
            saved = conn.execute("SELECT * FROM knights WHERE id=?", (node_id,)).fetchone()
            conn.commit()
            return self._row_to_dict(saved)

    def update_granted_capabilities(self, node_id, granted_capabilities):
        """Update grants and fence in-flight tasks that lose a required capability."""
        allowed = {"APPROVED", "CONNECTED", "DISCONNECTED", "RECONNECTING"}
        grants = list(granted_capabilities)
        grants_json = json.dumps(grants)
        held_task_ids = []
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT node_state,granted_capabilities_json FROM knights WHERE id=?",
                (node_id,),
            ).fetchone()
            if row is None:
                conn.commit()
                return None, held_task_ids
            if row["node_state"] not in allowed:
                conn.rollback()
                raise ValueError("Capabilities can only be changed for an approved node")
            try:
                previous = json.loads(row["granted_capabilities_json"] or "[]")
                if not isinstance(previous, list) or any(not isinstance(value, str) for value in previous):
                    raise ValueError("Malformed persisted worker grants")
            except (TypeError, ValueError):
                previous = None
            removed = (
                {value for value in previous if isinstance(value, str)} - {
                    value for value in grants if isinstance(value, str)
                }
                if previous is not None else None
            )
            now = time.time()
            updated = conn.execute("""UPDATE knights SET granted_capabilities_json=?,updated_at=?
                WHERE id=? AND node_state IN ('APPROVED','CONNECTED','DISCONNECTED','RECONNECTING')""",
                (grants_json, now, node_id))
            if updated.rowcount != 1:
                conn.rollback()
                raise ValueError("Node state changed while capabilities were being updated")
            # Corrupt prior grants cannot establish that any in-flight task remains authorized.
            # Treat unknown prior authority as a restrictive change and fence every active task.
            if previous is None or removed:
                active = conn.execute(
                    """SELECT id,metadata_json,version FROM tasks
                       WHERE lower(status) IN ('leased','running','verifying')
                         AND (assigned_knight=? OR EXISTS (
                           SELECT 1 FROM leases
                           WHERE leases.task_id=tasks.id AND leases.node_id=? AND leases.revoked=0
                         ))""",
                    (node_id, node_id),
                ).fetchall()
                for task in active:
                    try:
                        metadata = json.loads(task["metadata_json"] or "{}")
                    except (TypeError, ValueError):
                        metadata = None
                    from backend.cluster.capabilities import task_required_capabilities
                    required = task_required_capabilities(metadata)
                    # A task may have one primary lease scope plus additional
                    # conjunctive tool capabilities. Removing any requirement
                    # must fence the task; malformed metadata fails closed.
                    if previous is not None and required is not None and not (set(required) & removed):
                        continue
                    held = conn.execute(
                        """UPDATE tasks SET status='RECOVERY_REQUIRED',cancellation_requested=1,
                           error='Worker capability changed during execution; independent recovery review required',
                           version=version+1,updated_at=?
                           WHERE id=? AND version=? AND lower(status) IN ('leased','running','verifying')""",
                        (now, task["id"], task["version"]),
                    )
                    if held.rowcount == 1:
                        held_task_ids.append(task["id"])
                        conn.execute(
                            "UPDATE leases SET revoked=1 WHERE task_id=? AND node_id=? AND revoked=0",
                            (task["id"], node_id),
                        )
            if held_task_ids:
                conn.execute(
                    "UPDATE knights SET current_task=NULL,updated_at=? WHERE id=?",
                    (now, node_id),
                )
            saved = conn.execute("SELECT * FROM knights WHERE id=?", (node_id,)).fetchone()
            conn.commit()
            return self._row_to_dict(saved), held_task_ids

    def transition_state(self, node_id, new_state, valid_transitions, admin_override=False):
        """Atomically transition a Knight and fence its in-flight execution authority."""
        held_task_ids = []
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT node_state FROM knights WHERE id=?", (node_id,)).fetchone()
            if row is None:
                conn.commit()
                return None
            stored_state = row["node_state"]
            if stored_state not in valid_transitions:
                conn.rollback()
                raise ValueError(f"Unknown node state '{stored_state}'; refusing transition")
            current_state = stored_state
            if stored_state == "REVOKED" and new_state != "REVOKED":
                conn.rollback()
                raise ValueError("Revoked node identities are terminal; use a new node ID and key")
            if (stored_state == "QUARANTINED"
                    and new_state not in valid_transitions.get("QUARANTINED", ())):
                conn.rollback()
                raise ValueError("Quarantined node identities cannot be reactivated; only reject or revoke")
            if (new_state != current_state
                    and new_state not in valid_transitions.get(current_state, ())
                    and not admin_override):
                raise ValueError(
                    f"Invalid node state transition from '{current_state}' to '{new_state}'."
                )

            restricted = new_state in {"REVOKED", "QUARANTINED", "REJECTED"}
            assignments = ["node_state=?", "status=?", "updated_at=?"]
            values = [new_state, new_state, time.time()]
            if new_state in {"REVOKED", "QUARANTINED"}:
                assignments.append("health='unhealthy'")
            if restricted:
                assignments.extend(["granted_capabilities_json='[]'", "current_task=NULL"])
            updated = conn.execute(
                f"UPDATE knights SET {', '.join(assignments)} WHERE id=? AND node_state IS ?",
                (*values, node_id, stored_state),
            )
            if updated.rowcount != 1:
                conn.rollback()
                return None

            if restricted:
                now = time.time()
                active = conn.execute(
                    """SELECT id,version FROM tasks
                       WHERE lower(status) IN ('leased','running','verifying')
                         AND (assigned_knight=? OR EXISTS (
                           SELECT 1 FROM leases
                           WHERE leases.task_id=tasks.id AND leases.node_id=? AND leases.revoked=0
                         ))""",
                    (node_id, node_id),
                ).fetchall()
                for task in active:
                    held = conn.execute(
                        """UPDATE tasks SET status='RECOVERY_REQUIRED',cancellation_requested=1,
                           error='Worker authorization was restricted; independent recovery review required',
                           version=version+1,updated_at=?
                           WHERE id=? AND version=? AND lower(status) IN ('leased','running','verifying')""",
                        (now, task["id"], task["version"]),
                    )
                    if held.rowcount == 1:
                        held_task_ids.append(task["id"])
                conn.execute("UPDATE leases SET revoked=1 WHERE node_id=? AND revoked=0", (node_id,))

            saved = conn.execute("SELECT * FROM knights WHERE id=?", (node_id,)).fetchone()
            conn.commit()
            return self._row_to_dict(saved), current_state, held_task_ids

    def refresh_heartbeat(
        self, node_id, *, now, health, load_metrics=None,
        apprentice_inventory=None, native_analysis_return=None,
    ):
        """Atomically accept a signed peer heartbeat without rewriting trust.

        Current on-disk approval is read under a SQLite write transaction,
        serializing this update with an owner revocation or roster change.
        Only liveness and submitted *validated* inventory fields are updated.
        """
        allowed = {"APPROVED", "CONNECTED", "DISCONNECTED", "RECONNECTING"}
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT node_state,status,connection_metadata_json FROM knights WHERE id=?",
                (node_id,),
            ).fetchone()
            if row is None:
                conn.commit()
                return None
            state = row["node_state"]
            if state not in allowed:
                conn.commit()
                return {"accepted": False, "node_state": state}
            metadata = json.loads(row["connection_metadata_json"] or "{}")
            if native_analysis_return is not None:
                metadata["native_analysis_return"] = native_analysis_return
            if apprentice_inventory is not None:
                metadata["apprentice_inventory"] = {"received_at": now, "report": apprentice_inventory}
            if load_metrics is not None:
                metadata["load_metrics"] = load_metrics
            transitioned = state != "CONNECTED"
            next_status = "CONNECTED" if transitioned else row["status"]
            conn.execute("""
                UPDATE knights SET node_state='CONNECTED', status=?,
                    last_heartbeat=?, health=?, connection_metadata_json=?, updated_at=?
                WHERE id=? AND node_state IN ('APPROVED','CONNECTED','DISCONNECTED','RECONNECTING')
            """, (next_status, now, health, json.dumps(metadata), now, node_id))
            conn.commit()
            return {"accepted": True, "previous_state": state,
                    "node_state": "CONNECTED", "transitioned": transitioned}

    def mark_degraded_heartbeat(self, node_id, *, older_than, newer_than, observed_at):
        """Mark only a *still-current approved* row degraded, never a revoked one."""
        with self.db.get_connection() as conn:
            result = conn.execute("""
                UPDATE knights SET health='degraded',updated_at=?
                WHERE id=? AND node_state IN ('APPROVED','CONNECTED')
                  AND last_heartbeat > ? AND last_heartbeat < ?
            """, (observed_at, node_id, newer_than, older_than))
            conn.commit()
            return result.rowcount > 0

    def set_peer_endpoint(self, knight_id, expected_identity, endpoint):
        """Update only the route of the currently approved, pinned peer.

        Never save an old full NodeInfo snapshot: it may predate a revocation,
        grant change, heartbeat or membership update.
        """
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM knights WHERE id=?", (knight_id,)).fetchone()
            if row is None or row["is_local"] or row["node_state"] not in (
                    "APPROVED", "CONNECTED", "DISCONNECTED", "RECONNECTING"):
                return None
            current = self._row_to_dict(row)
            identity = current["public_identity"]
            if (not identity or identity.get("node_type") != "commander"
                    or identity != expected_identity):
                return None
            meta = current["connection_metadata"]
            deadline = meta.get("membership_expires_at")
            if deadline is not None:
                import math
                if (type(deadline) not in (int, float) or not math.isfinite(deadline)
                        or deadline <= time.time()):
                    return None
            meta["kingdom_endpoint"] = endpoint
            conn.execute("UPDATE knights SET connection_metadata_json=?,updated_at=? WHERE id=?",
                         (json.dumps(meta), time.time(), knight_id))
            conn.commit()
            return endpoint

    def record_heartbeat(self, knight_id, health, observed_at):
        """Atomic heartbeat; a stale reader must never restore a revoked member.

        Update only heartbeat-related columns, never identity, capabilities,
        membership authority, or an owner-modified node state.
        """
        with self.db.get_connection() as conn:
            cursor = conn.execute("""
                UPDATE knights
                SET last_heartbeat=?,
                    health=?,
                    node_state=CASE WHEN node_state IN ('DISCONNECTED','RECONNECTING')
                                    THEN 'CONNECTED' ELSE node_state END,
                    status=CASE WHEN status='offline' THEN 'idle' ELSE status END,
                    updated_at=?
                WHERE id=?
                  AND node_state IN ('APPROVED','CONNECTED','DISCONNECTED','RECONNECTING')
            """, (observed_at, health, observed_at, knight_id))
            row = conn.execute("SELECT * FROM knights WHERE id=?", (knight_id,)).fetchone() if cursor.rowcount else None
            conn.commit()
            return self._row_to_dict(row) if row else None

    def mark_stale_heartbeat(self, knight_id, cutoff, observed_at):
        """Mark stale only if the *current* persisted row is still approved.

        A previous list_nodes snapshot may predate owner revocation, roster
        removal, fresh heartbeat or device quarantine. The transaction
        serializes that check with the conditional state transition.
        """
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("""
                SELECT current_task FROM knights
                WHERE id=? AND node_state IN ('APPROVED','CONNECTED')
                  AND last_heartbeat < ?
            """, (knight_id, cutoff)).fetchone()
            if row is None:
                conn.commit()
                return None
            conn.execute("""
                UPDATE knights
                SET node_state='DISCONNECTED', health='unhealthy',
                    current_task=NULL, updated_at=?
                WHERE id=? AND node_state IN ('APPROVED','CONNECTED')
                  AND last_heartbeat < ?
            """, (observed_at, knight_id, cutoff))
            conn.commit()
            return {"id": knight_id, "current_task": row["current_task"]}

    def get(self, knight_id):
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM knights WHERE id = ?", (knight_id,))
            row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_dict(row)

    def list_all(self):
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM knights ORDER BY id ASC")
            rows = cursor.fetchall()
            return [self._row_to_dict(r) for r in rows]

    def _row_to_dict(self, row):
        return {
            "id": row["id"],
            "role": row["role"],
            "status": row["status"],
            "node_state": row["node_state"] if "node_state" in row.keys() else "CONNECTED",
            "capabilities": json.loads(row["capabilities_json"]) if row["capabilities_json"] else [],
            "granted_capabilities": json.loads(row["granted_capabilities_json"]) if "granted_capabilities_json" in row.keys() and row["granted_capabilities_json"] else [],
            "current_task": row["current_task"],
            "health": row["health"],
            "is_local": bool(row["is_local"]),
            "last_heartbeat": row["last_heartbeat"],
            "public_identity": json.loads(row["public_identity_json"]) if "public_identity_json" in row.keys() and row["public_identity_json"] else None,
            "fingerprint": row["fingerprint"] if "fingerprint" in row.keys() else None,
            "kingdom_id": row["kingdom_id"] if "kingdom_id" in row.keys() else None,
            "connection_metadata": json.loads(row["connection_metadata_json"]) if "connection_metadata_json" in row.keys() and row["connection_metadata_json"] else {},
            "hardware_profile": json.loads(row["hardware_profile_json"]) if "hardware_profile_json" in row.keys() and row["hardware_profile_json"] else {},
            "created_at": row["created_at"],
            "updated_at": row["updated_at"]
        }


class EventRepository:

    def __init__(self, database=None):
        self.db = database or db

    def save(self, event):
        event_id = event["event_id"]
        payload_json = json.dumps(event.get("payload", {}))

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO events (event_id, event_type, timestamp, source, task_id, payload_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO NOTHING
            """, (
                event_id,
                event["event_type"],
                event.get("timestamp", time.time()),
                event.get("source", "system"),
                event.get("task_id"),
                payload_json
            ))
            conn.commit()

    def query(self, task_id=None, event_type=None, limit=100):
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            query_str = "SELECT * FROM events"
            params = []
            conditions = []

            if task_id:
                conditions.append("task_id = ?")
                params.append(task_id)
            if event_type:
                conditions.append("event_type = ?")
                params.append(event_type)

            if conditions:
                query_str += " WHERE " + " AND ".join(conditions)

            query_str += " ORDER BY timestamp DESC LIMIT ?"
            params.append(limit)

            cursor.execute(query_str, params)
            rows = cursor.fetchall()
            return [self._row_to_dict(r) for r in rows]

    def _row_to_dict(self, row):
        return {
            "event_id": row["event_id"],
            "event_type": row["event_type"],
            "timestamp": row["timestamp"],
            "source": row["source"],
            "task_id": row["task_id"],
            "payload": json.loads(row["payload_json"]) if row["payload_json"] else {}
        }


class MemoryRepository:

    def __init__(self, database=None):
        self.db = database or db

    def save(self, record):
        rec_id = record["id"]
        now = time.time()
        meta_json = json.dumps(record.get("metadata", {}))

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO memory (id, content, metadata_json, source, trust, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                content=excluded.content,
                metadata_json=excluded.metadata_json,
                source=excluded.source,
                trust=excluded.trust,
                updated_at=excluded.updated_at
            """, (
                rec_id,
                record["content"],
                meta_json,
                record.get("source", "user"),
                record.get("trust", 1.0),
                record.get("created_at", now),
                now
            ))
            conn.commit()

    def search(self, query=None, limit=50):
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            if query:
                cursor.execute("""
                SELECT * FROM memory WHERE content LIKE ? OR metadata_json LIKE ?
                ORDER BY created_at DESC LIMIT ?
                """, (f"%{query}%", f"%{query}%", limit))
            else:
                cursor.execute("SELECT * FROM memory ORDER BY created_at DESC LIMIT ?", (limit,))
            rows = cursor.fetchall()
            return [self._row_to_dict(r) for r in rows]

    def _row_to_dict(self, row):
        return {
            "id": row["id"],
            "content": row["content"],
            "metadata": json.loads(row["metadata_json"]) if row["metadata_json"] else {},
            "source": row["source"],
            "trust": row["trust"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"]
        }


# Global repository instances
task_repo = TaskRepository()
knight_repo = KnightRepository()
event_repo = EventRepository()
memory_repo = MemoryRepository()
