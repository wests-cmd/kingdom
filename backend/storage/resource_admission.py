"""One controller-owned, durable heavy-job slot shared by local and remote execution.

The database is local to the Laptop 2 controller. Workers receive signed leases;
they never open this database. There is deliberately no lease-timeout auto-release:
ambiguous work remains held until verified process-stop evidence or owner review.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

HEAVY_RESOURCE_CLASS = "heavy"
HEAVY_TOOLS = frozenset({
    "process.run@1.0.0",
    "harness.run@1.0.0",
    "build.run@1.0.0",
})
ACTIVE_STATES = frozenset({"HELD", "WAITING_APPROVAL", "RECOVERY_REQUIRED"})


def task_requires_heavy(metadata) -> bool:
    """Classify from server-known effect capabilities, never caller-supplied resource labels."""
    if not isinstance(metadata, dict):
        return True  # malformed/unknown task metadata is never admitted as light
    for field in ("tool", "capability"):
        value = metadata.get(field)
        if value is not None and not isinstance(value, str):
            return True
    required = metadata.get("required_capabilities", [])
    if (not isinstance(required, (list, tuple, set))
            or any(not isinstance(capability, str) for capability in required)):
        return True  # malformed capability declarations fail closed
    return (
        metadata.get("tool") in HEAVY_TOOLS
        or metadata.get("capability") == "process.execute"
        or "process.execute" in required
        or "model_lab_job_id" in metadata
    )


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _record_event(conn, *, task_id, node_id, holder_token, fencing_token, event_type, reason, evidence_sha256=None):
    conn.execute(
        """INSERT INTO resource_admission_events
           (event_id, resource_class, task_id, node_id, holder_token, fencing_token,
            event_type, reason, evidence_sha256, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (uuid4().hex, HEAVY_RESOURCE_CLASS, task_id, node_id, holder_token,
         fencing_token, event_type, str(reason)[:300], evidence_sha256, time.time()),
    )


def reserve_heavy_slot(conn, task_id: str, node_id: str, holder_token: str):
    """Reserve inside the caller's BEGIN IMMEDIATE transaction; return monotonic slot token or None."""
    if not all(isinstance(value, str) and value.strip() for value in (task_id, node_id, holder_token)):
        raise ValueError("Heavy admission requires exact task, node and execution identities")
    if conn.execute("SELECT 1 FROM runtime_state WHERE key='runtime_emergency_stop'").fetchone():
        raise PermissionError("Owner emergency stop is latched")
    slot = conn.execute(
        "SELECT * FROM resource_admissions WHERE resource_class=?",
        (HEAVY_RESOURCE_CLASS,),
    ).fetchone()
    if slot is None:
        raise RuntimeError("Controller heavy-admission schema is not initialized")
    previous_state = slot["state"]
    if previous_state == "FREE":
        event_type = "ACQUIRED"
    elif previous_state == "WAITING_APPROVAL" and slot["task_id"] == task_id:
        # The same task may resume after its exact owner approval. A new
        # execution identity and fencing generation replace the preflight one.
        event_type = "REACQUIRED_AFTER_APPROVAL"
    else:
        return None
    token = int(slot["fencing_token"]) + 1
    now = time.time()
    changed = conn.execute(
        """UPDATE resource_admissions
           SET task_id=?, node_id=?, holder_token=?, fencing_token=?, state='HELD',
               acquired_at=?, updated_at=?, release_evidence_sha256=NULL, release_reason=NULL
           WHERE resource_class=? AND state=? AND fencing_token=?""",
        (task_id, node_id, holder_token, token, now, now,
         HEAVY_RESOURCE_CLASS, previous_state, slot["fencing_token"]),
    )
    if changed.rowcount != 1:
        return None
    _record_event(conn, task_id=task_id, node_id=node_id, holder_token=holder_token,
                  fencing_token=token, event_type=event_type, reason="atomic_controller_admission")
    return token


def set_heavy_slot_state(conn, task_id: str, holder_token: str, state: str, reason: str) -> bool:
    if state not in {"WAITING_APPROVAL", "RECOVERY_REQUIRED"}:
        raise ValueError("Unsupported heavy-slot state")
    changed = conn.execute(
        """UPDATE resource_admissions SET state=?, updated_at=?, release_reason=?
           WHERE resource_class=? AND task_id=? AND holder_token=?
             AND state IN ('HELD','WAITING_APPROVAL','RECOVERY_REQUIRED')""",
        (state, time.time(), str(reason)[:300], HEAVY_RESOURCE_CLASS, task_id, holder_token),
    )
    if changed.rowcount != 1:
        return False
    slot = conn.execute(
        "SELECT node_id, fencing_token FROM resource_admissions WHERE resource_class=?",
        (HEAVY_RESOURCE_CLASS,),
    ).fetchone()
    _record_event(conn, task_id=task_id, node_id=slot["node_id"], holder_token=holder_token,
                  fencing_token=slot["fencing_token"], event_type=state, reason=reason)
    return True


def ensure_heavy_recovery_hold(conn, task_id: str, node_id: str, holder_token: str, reason: str):
    """Keep the singleton slot held when a heavy execution outcome is ambiguous."""
    if not all(isinstance(value, str) and value.strip() for value in (task_id, node_id, holder_token)):
        raise ValueError("Recovery hold requires exact task, node and execution identities")
    slot = conn.execute(
        "SELECT * FROM resource_admissions WHERE resource_class=?",
        (HEAVY_RESOURCE_CLASS,),
    ).fetchone()
    if slot is None:
        raise RuntimeError("Controller heavy-admission schema is not initialized")
    now = time.time()
    if slot["state"] == "FREE":
        token = int(slot["fencing_token"]) + 1
        changed = conn.execute(
            """UPDATE resource_admissions SET task_id=?,node_id=?,holder_token=?,fencing_token=?,
               state='RECOVERY_REQUIRED',acquired_at=?,updated_at=?,release_reason=?
               WHERE resource_class=? AND state='FREE' AND fencing_token=?""",
            (task_id, node_id, holder_token, token, now, now, str(reason)[:300],
             HEAVY_RESOURCE_CLASS, slot["fencing_token"]),
        )
        if changed.rowcount != 1:
            raise RuntimeError("Could not establish fail-closed heavy recovery hold")
        _record_event(conn, task_id=task_id, node_id=node_id, holder_token=holder_token,
                      fencing_token=token, event_type="RECOVERY_REQUIRED", reason=reason)
        return True
    if slot["task_id"] == task_id and slot["holder_token"] == holder_token:
        if slot["state"] != "RECOVERY_REQUIRED":
            return set_heavy_slot_state(conn, task_id, holder_token, "RECOVERY_REQUIRED", reason)
        _record_event(conn, task_id=task_id, node_id=slot["node_id"], holder_token=holder_token,
                      fencing_token=slot["fencing_token"], event_type="RECOVERY_RECONFIRMED", reason=reason)
        return True
    # A second active heavy task indicates legacy or concurrent corruption.
    # Do not replace the current holder; quarantine the single slot and record
    # the conflicting task identity for explicit owner reconciliation.
    if slot["state"] != "RECOVERY_REQUIRED":
        set_heavy_slot_state(
            conn, slot["task_id"], slot["holder_token"], "RECOVERY_REQUIRED",
            "heavy_admission_conflict_with:" + task_id,
        )
        slot = conn.execute(
            "SELECT * FROM resource_admissions WHERE resource_class=?",
            (HEAVY_RESOURCE_CLASS,),
        ).fetchone()
    _record_event(conn, task_id=task_id, node_id=node_id, holder_token=holder_token,
                  fencing_token=slot["fencing_token"], event_type="ADMISSION_CONFLICT",
                  reason="slot_held_by:" + str(slot["task_id"]))
    return True


def release_heavy_slot(conn, task_id: str, holder_token: str, evidence: dict, reason: str):
    """Release only the exact current holder and persist a digest of its evidence."""
    if not isinstance(evidence, dict) or not evidence:
        raise ValueError("Heavy-slot release requires non-empty evidence")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("Heavy-slot release requires a reason")
    evidence_sha256 = hashlib.sha256(_canonical(evidence).encode("utf-8")).hexdigest()
    slot = conn.execute(
        "SELECT * FROM resource_admissions WHERE resource_class=?",
        (HEAVY_RESOURCE_CLASS,),
    ).fetchone()
    if (slot is None or slot["task_id"] != task_id or slot["holder_token"] != holder_token
            or slot["state"] not in ACTIVE_STATES):
        return None
    changed = conn.execute(
        """UPDATE resource_admissions
           SET task_id=NULL, node_id=NULL, holder_token=NULL, state='FREE',
               acquired_at=NULL, updated_at=?, release_evidence_sha256=?, release_reason=?
           WHERE resource_class=? AND task_id=? AND holder_token=? AND fencing_token=? AND state=?""",
        (time.time(), evidence_sha256, reason[:300], HEAVY_RESOURCE_CLASS,
         task_id, holder_token, slot["fencing_token"], slot["state"]),
    )
    if changed.rowcount != 1:
        return None
    _record_event(conn, task_id=task_id, node_id=slot["node_id"], holder_token=holder_token,
                  fencing_token=slot["fencing_token"], event_type="RELEASED",
                  reason=reason, evidence_sha256=evidence_sha256)
    return evidence_sha256


def verified_process_stop_evidence(result):
    """Extract only independently verified, completed process receipts.

    Accepts the local SwarmManager result shape and the signed remote RPC result
    shape. A timeout, missing exit code, truncated receipt or unverified outcome
    is intentionally not sufficient.
    """
    if not isinstance(result, dict):
        return None

    entries = result.get("results")
    normalized = []
    if isinstance(entries, list) and entries:
        for entry in entries:
            if not isinstance(entry, dict):
                return None
            normalized.append((entry.get("outcome"), entry.get("verification")))
    else:
        normalized.append((result.get("output"), result.get("verification")))

    outcomes = []
    for outcome, verification in normalized:
        if not isinstance(outcome, dict) or not isinstance(verification, dict):
            return None
        method = verification.get("method")
        if (verification.get("state") != "VERIFIED" or not isinstance(method, str)
                or not method.strip() or outcome.get("kind") != "native_tool"):
            return None
        tool = outcome.get("tool")
        output = outcome.get("output")
        if tool not in HEAVY_TOOLS or not isinstance(output, dict):
            return None
        exit_code = output.get("exit_code")
        if type(exit_code) is not int or output.get("timed_out") is True:
            return None
        # process.run and harness.run always return this field. Missing means
        # truncation state is unknown, so it cannot release a fleet-wide slot.
        # build.run has its own lease-bound artifact verifier and bounded log.
        if tool in {"process.run@1.0.0", "harness.run@1.0.0"}:
            if output.get("output_truncated") is not False:
                return None
        outcomes.append({
            "tool": tool,
            "exit_code": exit_code,
            "verification_method": verification.get("method"),
        })
    if not outcomes:
        return None
    return {"kind": "verified_process_stop", "outcomes": outcomes}


def resource_slot_matches(conn, task_id: str, holder_token: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM resource_admissions WHERE resource_class=? AND task_id=? AND holder_token=? AND state IN ('HELD','WAITING_APPROVAL','RECOVERY_REQUIRED')",
        (HEAVY_RESOURCE_CLASS, task_id, holder_token),
    ).fetchone()
    return row is not None


def _open_existing_controller_db(database_path, *, readonly=False):
    raw = str(database_path)
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise ValueError("Shared-network SQLite paths are not supported; use the local Laptop 2 controller database")
    path = Path(database_path).expanduser()
    if path.is_symlink():
        raise ValueError("Controller database path cannot be a symbolic link")
    try:
        path = path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ValueError("Controller database must be an existing local file") from exc
    if not path.is_file():
        raise ValueError("Controller database must be an existing local file")
    uri = path.as_uri() + ("?mode=ro" if readonly else "?mode=rw")
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


@contextmanager
def _controller_connection(database_path, *, readonly=False):
    conn = _open_existing_controller_db(database_path, readonly=readonly)
    try:
        yield conn
    finally:
        conn.close()


def reserve_external_heavy_job(database_path, job_id: str, node_id="controller-local"):
    """Reserve the controller slot for a local CLI job without HTTP credentials or schema creation."""
    with _controller_connection(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        token = reserve_heavy_slot(conn, job_id, node_id, job_id)
        if token is None:
            conn.rollback()
            raise RuntimeError("A heavy job already holds the controller fleet slot")
        conn.commit()
        return token


def release_external_heavy_job(database_path, job_id: str, evidence: dict, reason: str):
    with _controller_connection(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        digest = release_heavy_slot(conn, job_id, job_id, evidence, reason)
        if not digest:
            conn.rollback()
            raise RuntimeError("External heavy-job reservation changed; slot remains held")
        conn.commit()
        return digest


def mark_external_heavy_job_recovery(database_path, job_id: str, reason: str):
    with _controller_connection(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        changed = set_heavy_slot_state(conn, job_id, job_id, "RECOVERY_REQUIRED", reason)
        if not changed:
            conn.rollback()
            raise RuntimeError("External heavy-job reservation changed; no automatic release attempted")
        conn.commit()
        return True


def read_resource_slot(database_path):
    with _controller_connection(database_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT * FROM resource_admissions WHERE resource_class=?",
            (HEAVY_RESOURCE_CLASS,),
        ).fetchone()
        events = conn.execute(
            """SELECT task_id,node_id,fencing_token,event_type,reason,evidence_sha256,created_at
               FROM resource_admission_events WHERE resource_class=?
               ORDER BY created_at DESC LIMIT 20""",
            (HEAVY_RESOURCE_CLASS,),
        ).fetchall()
        active_rows = conn.execute(
            """SELECT id,status,assigned_knight,execution_id,metadata_json
               FROM tasks WHERE lower(status) IN ('running','leased','verifying','recovery_required')"""
        ).fetchall()
        active = []
        for item in active_rows:
            try:
                heavy = task_requires_heavy(json.loads(item["metadata_json"] or "{}"))
            except (TypeError, ValueError, json.JSONDecodeError):
                heavy = True  # malformed active metadata is quarantined, never treated as light
            if heavy:
                active.append({
                    "task_id": item["id"], "status": item["status"],
                    "node_id": item["assigned_knight"], "execution_id": item["execution_id"],
                })
        if row is None:
            raise RuntimeError("Controller heavy-admission schema is not initialized")
        return dict(row), [dict(item) for item in events], active


def owner_reconcile_heavy_slot(database_path, task_id: str, holder_token: str, evidence_path, reason: str):
    evidence_file = Path(evidence_path).expanduser()
    if evidence_file.is_symlink() or not evidence_file.is_file() or evidence_file.stat().st_size > 1_000_000:
        raise ValueError("Supply an existing non-symlink evidence file no larger than 1 MB")
    raw = evidence_file.read_bytes()
    try:
        evidence_document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Owner evidence must be a UTF-8 JSON object") from exc
    if not isinstance(evidence_document, dict):
        raise ValueError("Owner evidence must be a JSON object")
    stopped_ids = evidence_document.get("stopped_task_ids")
    if (not isinstance(stopped_ids, list)
            or any(not isinstance(item, str) or not item.strip() for item in stopped_ids)
            or len(stopped_ids) != len(set(stopped_ids))):
        raise ValueError("Owner evidence must list distinct stopped_task_ids")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("Owner reconciliation requires a reason")

    with _controller_connection(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        active_rows = conn.execute(
            """SELECT id,status,assigned_knight,execution_id,metadata_json
               FROM tasks WHERE lower(status) IN ('running','leased','verifying','recovery_required')"""
        ).fetchall()
        active = []
        for row in active_rows:
            try:
                heavy = task_requires_heavy(json.loads(row["metadata_json"] or "{}"))
            except (TypeError, ValueError, json.JSONDecodeError):
                heavy = True
            if heavy:
                active.append(row)
        expected_ids = sorted(row["id"] for row in active)
        if sorted(stopped_ids) != expected_ids:
            conn.rollback()
            raise ValueError("Evidence stopped_task_ids must exactly match every active heavy task in the controller DB")
        # This is an explicit owner assertion backed by a local evidence file.
        # Record every affected task as failed before releasing the singleton
        # slot; a new attempt must be a new explicit task admission.
        now = time.time()
        for row in active:
            conn.execute(
                """UPDATE tasks SET status='failed',error=?,completed_at=?,version=version+1,updated_at=?
                   WHERE id=? AND lower(status) IN ('running','leased','verifying','recovery_required')""",
                ("Owner reconciled process stop; create a new task for any retry: " + reason[:350],
                 now, now, row["id"]),
            )
            conn.execute("UPDATE leases SET revoked=1 WHERE task_id=?", (row["id"],))
        evidence = {
            "kind": "explicit_owner_reconciliation",
            "actor": "owner",
            "reason": reason,
            "evidence_file_sha256": hashlib.sha256(raw).hexdigest(),
            "stopped_task_ids": expected_ids,
        }
        digest = release_heavy_slot(
            conn, task_id, holder_token, evidence, "owner_reconciliation: " + reason
        )
        if not digest:
            conn.rollback()
            raise RuntimeError("Owner reconciliation did not match the current slot holder")
        conn.commit()
        return digest
