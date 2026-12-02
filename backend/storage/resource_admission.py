"""Durable single-slot admission for heavy work on the controller database.

This is transaction logic shared by local task claims and remote worker leases;
it is not a second scheduler. A held slot survives lease expiry and restart.
"""
import json
import time


HEAVY_TOOL_NAMES = frozenset({
    "process.run@1.0.0",
    "harness.run@1.0.0",
    "build.run@1.0.0",
})
HEAVY_RESOURCE_CLASSES = frozenset({"heavy", "model_lab", "model_matrix"})


def is_heavy_task(metadata):
    """Classify from authoritative task fields; an explicit light label cannot override execution."""
    if not isinstance(metadata, dict):
        return False
    tool = metadata.get("tool")
    capability = metadata.get("capability")
    resource_class = metadata.get("resource_class")
    return (
        (isinstance(resource_class, str) and resource_class in HEAVY_RESOURCE_CLASSES)
        or capability == "process.execute"
        or metadata.get("allow_process") is True
        or (isinstance(tool, str) and (
            tool in HEAVY_TOOL_NAMES
            or tool.startswith(("model_lab.train@", "model_matrix.run@"))
        ))
    )


def ensure_resource_schema(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS execution_resource_slots (
            resource_class TEXT PRIMARY KEY,
            task_id TEXT,
            execution_id TEXT,
            node_id TEXT,
            fencing_token INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL,
            updated_at REAL NOT NULL,
            receipt_json TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS execution_resource_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            resource_class TEXT NOT NULL,
            task_id TEXT,
            execution_id TEXT,
            node_id TEXT,
            fencing_token INTEGER NOT NULL,
            state TEXT NOT NULL,
            reason TEXT,
            receipt_json TEXT,
            created_at REAL NOT NULL
        )
    """)
    conn.execute("""
        INSERT OR IGNORE INTO execution_resource_slots
            (resource_class, fencing_token, state, updated_at)
        VALUES ('heavy', 0, 'FREE', ?)
    """, (time.time(),))
    backfill_legacy_active_tasks(conn)


def _receipt_json(receipt):
    if not isinstance(receipt, dict):
        raise ValueError("A structured resource release receipt is required")
    encoded = json.dumps(receipt, ensure_ascii=False, sort_keys=True, allow_nan=False)
    if len(encoded.encode("utf-8")) > 4096:
        raise ValueError("Resource release receipt exceeds the audit limit")
    return encoded


def _event(conn, *, task_id, execution_id, node_id, token, state, reason=None, receipt=None):
    encoded = _receipt_json(receipt) if receipt is not None else None
    conn.execute("""
        INSERT INTO execution_resource_events
            (resource_class, task_id, execution_id, node_id, fencing_token,
             state, reason, receipt_json, created_at)
        VALUES ('heavy', ?, ?, ?, ?, ?, ?, ?, ?)
    """, (task_id, execution_id, node_id, token, state, reason, encoded, time.time()))


def reserve_heavy_slot(conn, task_id, execution_id, node_id):
    """Reserve the one global heavy slot inside the caller's BEGIN IMMEDIATE transaction."""
    if not all(isinstance(value, str) and value for value in (task_id, execution_id, node_id)):
        raise ValueError("Heavy admission requires task, execution and node identities")
    row = conn.execute(
        "SELECT * FROM execution_resource_slots WHERE resource_class='heavy'"
    ).fetchone()
    if row is None or row["state"] != "FREE":
        return None
    token = row["fencing_token"] + 1
    updated = conn.execute("""
        UPDATE execution_resource_slots
        SET task_id=?, execution_id=?, node_id=?, fencing_token=?,
            state='RUNNING', updated_at=?, receipt_json=NULL
        WHERE resource_class='heavy' AND state='FREE' AND fencing_token=?
    """, (task_id, execution_id, node_id, token, time.time(), row["fencing_token"]))
    if updated.rowcount != 1:
        return None
    _event(conn, task_id=task_id, execution_id=execution_id, node_id=node_id,
           token=token, state="RUNNING", reason="atomic heavy-job admission")
    return token


def mark_heavy_slot_state(conn, task_id, execution_id, state, *, reason):
    if state not in {"VERIFYING", "RECOVERY_REQUIRED"}:
        raise ValueError("Unsupported heavy slot state transition")
    row = conn.execute(
        "SELECT * FROM execution_resource_slots WHERE resource_class='heavy'"
    ).fetchone()
    if (row is None or row["state"] == "FREE" or row["task_id"] != task_id
            or row["execution_id"] != execution_id):
        return False
    if row["state"] == "RECOVERY_REQUIRED" and state != "RECOVERY_REQUIRED":
        return False
    if row["state"] == state:
        return True
    now = time.time()
    conn.execute("""
        UPDATE execution_resource_slots SET state=?, updated_at=?
        WHERE resource_class='heavy' AND task_id=? AND execution_id=?
          AND fencing_token=?
    """, (state, now, task_id, execution_id, row["fencing_token"]))
    _event(conn, task_id=task_id, execution_id=execution_id, node_id=row["node_id"],
           token=row["fencing_token"], state=state, reason=reason)
    return True


def hold_heavy_slot_for_recovery(conn, *, reason, receipt=None):
    row = conn.execute(
        "SELECT * FROM execution_resource_slots WHERE resource_class='heavy'"
    ).fetchone()
    if row is None or row["state"] == "FREE" or row["state"] == "RECOVERY_REQUIRED":
        return False
    encoded = _receipt_json(receipt) if receipt is not None else None
    now = time.time()
    conn.execute("""
        UPDATE execution_resource_slots SET state='RECOVERY_REQUIRED',
            updated_at=?, receipt_json=?
        WHERE resource_class='heavy' AND state<>'FREE'
          AND fencing_token=?
    """, (now, encoded, row["fencing_token"]))
    _event(conn, task_id=row["task_id"], execution_id=row["execution_id"],
           node_id=row["node_id"], token=row["fencing_token"],
           state="RECOVERY_REQUIRED", reason=reason, receipt=receipt)
    return True


def release_heavy_slot(conn, task_id, execution_id, *, node_id=None, reason, receipt):
    """Release only for a verified local result, signed worker receipt, or proven no-effect path."""
    encoded = _receipt_json(receipt)
    if receipt.get("process_stopped") is not True or not (
        receipt.get("verified") is True
        or receipt.get("signed_worker_result") is True
        or receipt.get("no_effect_started") is True
    ):
        raise PermissionError("Heavy slot release requires independent stopped-process evidence")
    if receipt.get("task_id") != task_id or receipt.get("execution_id") != execution_id:
        raise PermissionError("Heavy slot release receipt identity mismatch")
    row = conn.execute(
        "SELECT * FROM execution_resource_slots WHERE resource_class='heavy'"
    ).fetchone()
    if (row is None or row["state"] not in {"RUNNING", "VERIFYING"}
            or row["task_id"] != task_id or row["execution_id"] != execution_id
            or (node_id is not None and row["node_id"] != node_id)
            or (receipt.get("node_id") is not None and receipt.get("node_id") != row["node_id"])):
        raise PermissionError("Heavy slot is no longer owned by this execution")
    token = row["fencing_token"]
    now = time.time()
    conn.execute("""
        UPDATE execution_resource_slots
        SET task_id=NULL, execution_id=NULL, node_id=NULL, state='FREE',
            updated_at=?, receipt_json=?
        WHERE resource_class='heavy' AND task_id=? AND execution_id=?
          AND fencing_token=? AND state IN ('RUNNING','VERIFYING')
    """, (now, encoded, task_id, execution_id, token))
    _event(conn, task_id=task_id, execution_id=execution_id, node_id=row["node_id"],
           token=token, state="FREE", reason=reason, receipt=receipt)
    return token


def backfill_legacy_active_tasks(conn):
    """Hold the slot on upgrade if older code left heavy work active without admission evidence."""
    slot = conn.execute(
        "SELECT * FROM execution_resource_slots WHERE resource_class='heavy'"
    ).fetchone()
    if slot is None or slot["state"] != "FREE":
        return
    rows = conn.execute("""
        SELECT id, execution_id, assigned_knight, status, metadata_json
        FROM tasks
        WHERE lower(status) IN ('running','leased','verifying','recovery_required')
        ORDER BY created_at
    """).fetchall()
    active = []
    for row in rows:
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
        except (TypeError, ValueError):
            metadata = {"resource_class": "heavy"}
        if not isinstance(metadata, dict):
            metadata = {"resource_class": "heavy"}
        if is_heavy_task(metadata):
            active.append(row)
    if not active:
        return
    token = slot["fencing_token"] + 1
    now = time.time()
    if len(active) == 1:
        task = active[0]
        task_id = task["id"]
        execution_id = task["execution_id"] or ("legacy:" + task_id)
        node_id = task["assigned_knight"] or "controller"
        receipt = {"kind": "legacy_active_task_migration", "task_id": task_id,
                   "source_status": task["status"], "automatic_release": False}
        reason = "upgrade found an active heavy task without a global admission receipt"
    else:
        task_id = "__legacy_heavy_slot_conflict__"
        execution_id = "legacy-conflict"
        node_id = "migration"
        receipt = {"kind": "legacy_active_task_conflict",
                   "task_ids": [task["id"] for task in active[:100]], "task_count": len(active),
                   "automatic_release": False}
        reason = "upgrade found multiple active heavy tasks; owner reconciliation required"
    encoded = _receipt_json(receipt)
    conn.execute("""
        UPDATE execution_resource_slots
        SET task_id=?, execution_id=?, node_id=?, fencing_token=?,
            state='RECOVERY_REQUIRED', updated_at=?, receipt_json=?
        WHERE resource_class='heavy' AND state='FREE' AND fencing_token=?
    """, (task_id, execution_id, node_id, token, now, encoded, slot["fencing_token"]))
    _event(conn, task_id=task_id, execution_id=execution_id, node_id=node_id,
           token=token, state="RECOVERY_REQUIRED", reason=reason, receipt=receipt)


def get_heavy_slot_status(database):
    with database.get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM execution_resource_slots WHERE resource_class='heavy'"
        ).fetchone()
    if row is None:
        return {"resource_class": "heavy", "state": "UNAVAILABLE", "active": True}
    return {
        "resource_class": "heavy",
        "state": row["state"],
        "active": row["state"] != "FREE",
        "task_id": row["task_id"],
        "execution_id": row["execution_id"],
        "node_id": row["node_id"],
        "fencing_token": row["fencing_token"],
        "updated_at": row["updated_at"],
    }
