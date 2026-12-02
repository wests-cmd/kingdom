"""Durable one-at-a-time admission for process-heavy tasks in one Kingdom fleet.

The slot lives in the authoritative controller's SQLite runtime_state table.
It deliberately has no TTL: an interrupted or unknown task keeps the slot
until terminal evidence or an explicit owner-reviewed recovery transition.
"""
from __future__ import annotations

import json
import time

SLOT_KEY = "resource_admission:fleet_heavy"
TERMINAL_RESOURCE_STATUSES = frozenset({
    "completed", "succeeded", "failed", "cancelled", "denied", "expired",
})
UNSTARTED_STATUSES = frozenset({
    "queued", "waiting_approval", "waiting_resource", "blocked",
    "cancelled", "failed", "denied", "expired",
})
HEAVY_TOOLS = frozenset({
    "process.run@1.0.0",
    "harness.run@1.0.0",
    "build.run@1.0.0",
})


def requires_heavy_slot(task_or_metadata: dict) -> bool:
    """Classify from trusted persisted task metadata, never a queue-supplied flag."""
    if not isinstance(task_or_metadata, dict):
        return True
    metadata = task_or_metadata.get("metadata", task_or_metadata)
    if not isinstance(metadata, dict):
        return True  # malformed metadata fails closed
    return (
        metadata.get("tool") in HEAVY_TOOLS
        or metadata.get("capability") == "process.execute"
        or bool(metadata.get("model_lab_job_id"))
    )


class FleetResourceAdmission:
    """One durable heavy-process slot shared by local and remote task claim paths."""

    def __init__(self, database=None):
        if database is None:
            from backend.storage.db import db
            database = db
        self.db = database

    @staticmethod
    def _slot_payload(raw):
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if (not isinstance(value, dict)
                or not isinstance(value.get("task_id"), str)
                or not value["task_id"]
                or not isinstance(value.get("holder_id"), str)
                or not value["holder_id"]):
            return None
        return value

    def holder(self):
        """Return the current holder; clear only a positively terminal stale holder."""
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT value_json FROM runtime_state WHERE key=?", (SLOT_KEY,)
            ).fetchone()
            if row is None:
                conn.commit()
                return None
            payload = self._slot_payload(row["value_json"])
            if payload is None:
                conn.commit()
                return {"task_id": None, "holder_id": None, "status": "unknown"}
            task = conn.execute(
                "SELECT status FROM tasks WHERE id=?", (payload["task_id"],)
            ).fetchone()
            status = task["status"].lower() if task else "unknown"
            if status in TERMINAL_RESOURCE_STATUSES:
                conn.execute("DELETE FROM runtime_state WHERE key=?", (SLOT_KEY,))
                conn.commit()
                return None
            conn.commit()
            return {
                "task_id": payload["task_id"],
                "holder_id": payload["holder_id"],
                "status": status,
                "acquired_at": payload.get("acquired_at"),
            }

    def status(self):
        current = self.holder()
        return {
            "resource": "fleet-heavy",
            "busy": current is not None,
            "task_id": current.get("task_id") if current else None,
            "holder_id": current.get("holder_id") if current else None,
            "task_status": current.get("status") if current else None,
        }

    def acquire(self, task_id, holder_id, *, allow_queued=False):
        """Atomically reserve the slot before a local or remote heavy process starts.

        Returns a small decision record. A slot held by RECOVERY_REQUIRED or an
        unknown task is never expired or stolen automatically.
        """
        if not isinstance(task_id, str) or not task_id or len(task_id) > 128:
            raise ValueError("Invalid task identity for resource admission")
        if not isinstance(holder_id, str) or not holder_id or len(holder_id) > 128:
            raise ValueError("Invalid worker identity for resource admission")

        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute(
                "SELECT status,metadata_json FROM tasks WHERE id=?", (task_id,)
            ).fetchone()
            if task is None:
                conn.commit()
                return {"required": True, "acquired": False, "created": False,
                        "reason": "task_missing"}
            try:
                metadata = json.loads(task["metadata_json"] or "{}")
            except (TypeError, ValueError):
                conn.commit()
                return {"required": True, "acquired": False, "created": False,
                        "reason": "task_metadata_invalid"}
            if not isinstance(metadata, dict):
                conn.commit()
                return {"required": True, "acquired": False, "created": False,
                        "reason": "task_metadata_invalid"}
            if not requires_heavy_slot(metadata):
                conn.commit()
                return {"required": False, "acquired": True, "created": False,
                        "reason": "not_required"}

            if conn.execute(
                "SELECT 1 FROM runtime_state WHERE key='runtime_emergency_stop'"
            ).fetchone():
                conn.commit()
                return {"required": True, "acquired": False, "created": False,
                        "reason": "emergency_stop"}

            status = task["status"].lower()
            allowed = {"running", "leased"}
            if allow_queued:
                allowed.add("queued")
            if status not in allowed:
                conn.commit()
                return {"required": True, "acquired": False, "created": False,
                        "reason": "task_not_claimed"}

            row = conn.execute(
                "SELECT value_json FROM runtime_state WHERE key=?", (SLOT_KEY,)
            ).fetchone()
            if row is not None:
                current = self._slot_payload(row["value_json"])
                if current is None:
                    conn.commit()
                    return {"required": True, "acquired": False, "created": False,
                            "reason": "slot_record_invalid"}
                if current["task_id"] == task_id:
                    if current["holder_id"] == holder_id:
                        conn.commit()
                        return {"required": True, "acquired": True, "created": False,
                                "reason": "already_held"}
                    if current["holder_id"] == "unassigned":
                        current["holder_id"] = holder_id
                        current["transferred_at"] = time.time()
                        conn.execute(
                            "UPDATE runtime_state SET value_json=?,updated_at=? WHERE key=?",
                            (json.dumps(current, sort_keys=True), time.time(), SLOT_KEY),
                        )
                        conn.commit()
                        return {"required": True, "acquired": True, "created": False,
                                "reason": "recovery_handoff"}
                    conn.commit()
                    return {"required": True, "acquired": False, "created": False,
                            "reason": "holder_mismatch", "holder_task_id": task_id}

                holder_task = conn.execute(
                    "SELECT status FROM tasks WHERE id=?", (current["task_id"],)
                ).fetchone()
                holder_status = holder_task["status"].lower() if holder_task else "unknown"
                if holder_status in TERMINAL_RESOURCE_STATUSES:
                    conn.execute("DELETE FROM runtime_state WHERE key=?", (SLOT_KEY,))
                else:
                    conn.commit()
                    return {"required": True, "acquired": False, "created": False,
                            "reason": "slot_busy", "holder_task_id": current["task_id"],
                            "holder_status": holder_status}

            now = time.time()
            payload = {
                "task_id": task_id,
                "holder_id": holder_id,
                "acquired_at": now,
                "schema": 1,
            }
            conn.execute(
                "INSERT INTO runtime_state(key,value_json,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,"
                "updated_at=excluded.updated_at",
                (SLOT_KEY, json.dumps(payload, sort_keys=True), now),
            )
            conn.commit()
            return {"required": True, "acquired": True, "created": True,
                    "reason": "acquired"}

    def release_terminal(self, task_id):
        """Release only after the durable task row is positively terminal."""
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT value_json FROM runtime_state WHERE key=?", (SLOT_KEY,)
            ).fetchone()
            if row is None:
                conn.commit()
                return False
            payload = self._slot_payload(row["value_json"])
            if payload is None or payload["task_id"] != task_id:
                conn.commit()
                return False
            task = conn.execute(
                "SELECT status FROM tasks WHERE id=?", (task_id,)
            ).fetchone()
            if not task or task["status"].lower() not in TERMINAL_RESOURCE_STATUSES:
                conn.commit()
                return False
            conn.execute("DELETE FROM runtime_state WHERE key=?", (SLOT_KEY,))
            conn.commit()
            return True

    def release_unstarted(self, task_id, holder_id):
        """Undo only a newly-created reservation when the remote CAS claim lost."""
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT value_json FROM runtime_state WHERE key=?", (SLOT_KEY,)
            ).fetchone()
            if row is None:
                conn.commit()
                return False
            payload = self._slot_payload(row["value_json"])
            if (payload is None or payload["task_id"] != task_id
                    or payload["holder_id"] != holder_id):
                conn.commit()
                return False
            task = conn.execute(
                "SELECT status FROM tasks WHERE id=?", (task_id,)
            ).fetchone()
            status = task["status"].lower() if task else "unknown"
            if status not in UNSTARTED_STATUSES:
                conn.commit()
                return False
            conn.execute("DELETE FROM runtime_state WHERE key=?", (SLOT_KEY,))
            conn.commit()
            return True

    def prepare_recovery_retry(self, task_id):
        """Keep the slot attached to the same task while permitting reviewed handoff."""
        with self.db.get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT value_json FROM runtime_state WHERE key=?", (SLOT_KEY,)
            ).fetchone()
            if row is None:
                conn.commit()
                return False
            payload = self._slot_payload(row["value_json"])
            if payload is None or payload["task_id"] != task_id:
                conn.commit()
                return False
            task = conn.execute(
                "SELECT status FROM tasks WHERE id=?", (task_id,)
            ).fetchone()
            if not task or task["status"].lower() != "queued":
                conn.commit()
                return False
            payload["holder_id"] = "unassigned"
            payload["handoff_ready_at"] = time.time()
            conn.execute(
                "UPDATE runtime_state SET value_json=?,updated_at=? WHERE key=?",
                (json.dumps(payload, sort_keys=True), time.time(), SLOT_KEY),
            )
            conn.commit()
            return True
