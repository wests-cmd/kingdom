"""The signed task-result path must require the exact active lease fencing token."""

from threading import RLock
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend import api
from backend.cluster.identity import KingdomIdentity, KnightIdentity
from backend.cluster.node_registry import NodeState
from backend.cluster.task_leasing import TaskLeaseManager
from backend.cluster.transport import RPCMessage
from backend.runtime.tasks import TaskManager
from backend.storage.db import Database
from backend.storage.repository import KnightRepository, TaskRepository

import backend.cluster.transport as transport_module
import backend.storage.db as database_module


MISSING = object()


def install_rpc_task(tmp_path, monkeypatch, metadata=None):
    database = Database(tmp_path / "task-result-fencing.db")
    monkeypatch.setattr(database_module, "db", database)

    commander = KingdomIdentity(kingdom_id="KG-task-result-fencing")
    worker = KnightIdentity("KN-task-result-fencing", "Fencing test worker")
    node = SimpleNamespace(
        node_state=NodeState.CONNECTED.value,
        granted_capabilities=["compute"],
        connection_metadata={},
        kingdom_id=commander.node_id,
        public_identity=worker.get_public_identity(),
    )
    KnightRepository(database).save({
        "id": worker.node_id,
        "role": "knight",
        "status": NodeState.CONNECTED.value,
        "node_state": NodeState.CONNECTED.value,
        "capabilities": ["compute"],
        "granted_capabilities": ["compute"],
        "health": "healthy",
        "last_heartbeat": 1.0,
    })
    registry = SimpleNamespace(
        get_node=lambda node_id: node if node_id == worker.node_id else None
    )
    monkeypatch.setattr(api.KingdomIdentity, "get_or_create", classmethod(lambda _cls: commander))
    monkeypatch.setattr(api, "node_registry", registry)
    monkeypatch.setattr(transport_module, "node_registry", registry)

    tasks = TaskManager(TaskRepository(database))
    task = tasks.create(
        "A harmless leased fixture task",
        {"capability": "compute", **(metadata or {})},
    )
    leases = TaskLeaseManager(database=database)
    lease = leases.issue_and_claim(
        task["id"], worker.node_id, "compute", expected_version=task["version"]
    )
    assert lease is not None
    assert lease.fencing_token == 1
    tasks.load_persisted_tasks()

    engine = SimpleNamespace(
        dispatch_lock=RLock(),
        tasks=tasks,
        events=SimpleNamespace(publish=lambda *_args, **_kwargs: None),
        memory=SimpleNamespace(record_task=lambda *_args, **_kwargs: None),
    )
    monkeypatch.setattr(api, "engine", engine)
    monkeypatch.setattr(api, "task_lease_manager", leases)
    monkeypatch.setattr(
        api,
        "capability_authorizer",
        SimpleNamespace(is_capability_granted=lambda *_args: True),
    )
    return commander, worker, tasks, leases, task, lease


def signed_result(commander, worker, payload, msg_id):
    message = RPCMessage(
        sender_id=worker.node_id,
        target_id=commander.node_id,
        msg_type="task_result",
        payload=payload,
        msg_id=msg_id,
    )
    signed = message.to_dict(
        signature=worker.sign_message(message.get_canonical_bytes()).hex()
    )
    return api.RPCMessageRequest(**signed)


@pytest.mark.parametrize(
    "fencing_token",
    [MISSING, None, True, 1.0, 0, 2],
    ids=["missing", "null", "boolean", "float", "zero", "stale"],
)
def test_signed_task_result_rejects_missing_or_nonexact_fencing_token(
    tmp_path, monkeypatch, fencing_token
):
    commander, worker, tasks, leases, task, lease = install_rpc_task(tmp_path, monkeypatch)
    payload = {
        "task_id": task["id"],
        "executed_by": worker.node_id,
        "lease_id": lease.lease_id,
        "status": "failed",
        "error": "This fixture result must not be accepted without exact fencing.",
    }
    if fencing_token is not MISSING:
        payload["fencing_token"] = fencing_token

    request = signed_result(commander, worker, payload, f"missing-fence-{fencing_token!r}")

    with pytest.raises(HTTPException) as rejected:
        api.handle_cluster_rpc(request)

    assert rejected.value.status_code == 403
    assert tasks.repo.get(task["id"])["status"] == "leased"
    assert leases.validate_lease_execution(task["id"], worker.node_id, lease.fencing_token)



def test_signed_task_result_with_exact_fencing_token_accepts_verified_tool_output(tmp_path, monkeypatch):
    tool = "text.analyze@1.0.0"
    metadata = {"tool": tool, "tool_parameters": {"text": "fixture"}}
    commander, worker, tasks, leases, task, lease = install_rpc_task(tmp_path, monkeypatch, metadata)
    from backend.runtime.execution import HANDLERS

    output = {"kind": "native_tool", "tool": tool, "output": HANDLERS[tool]({"text": "fixture"})}
    payload = {
        "task_id": task["id"],
        "executed_by": worker.node_id,
        "lease_id": lease.lease_id,
        "fencing_token": lease.fencing_token,
        "status": "completed",
        "output": output,
    }
    result = api.handle_cluster_rpc(
        signed_result(commander, worker, payload, "exact-fence-success")
    )

    assert result["status"] == "ok"
    assert result["completed"]["status"] == "completed"
    assert result["completed"]["result"]["verification"]["state"] == "VERIFIED"
    assert tasks.repo.get(task["id"])["status"] == "completed"
    with pytest.raises(PermissionError):
        leases.validate_lease_execution(task["id"], worker.node_id, lease.fencing_token)


@pytest.mark.parametrize("interleaving", ["lease_revoke", "grant_revoke", "node_revoke", "emergency_stop"])
def test_signed_task_result_cannot_win_after_concurrent_authority_change(
    tmp_path, monkeypatch, interleaving
):
    commander, worker, tasks, leases, task, lease = install_rpc_task(tmp_path, monkeypatch)
    payload = {
        "task_id": task["id"],
        "executed_by": worker.node_id,
        "lease_id": lease.lease_id,
        "fencing_token": lease.fencing_token,
        "status": "failed",
        "error": "This fixture result must be rejected after authority changes.",
    }
    request = signed_result(commander, worker, payload, f"authority-race-{interleaving}")
    accept = leases.accept_result
    database = leases.db

    def change_authority_before_atomic_accept(*args, **kwargs):
        if interleaving == "lease_revoke":
            leases.revoke_lease(task["id"])
        elif interleaving == "grant_revoke":
            KnightRepository(database).update_granted_capabilities(worker.node_id, [])
        elif interleaving == "node_revoke":
            with database.get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE knights SET node_state='REVOKED',status='REVOKED',granted_capabilities_json='[]' WHERE id=?",
                    (worker.node_id,),
                )
                conn.commit()
        elif interleaving == "emergency_stop":
            leases.emergency_stop("owner", "interleaved result acceptance test")
        return accept(*args, **kwargs)

    monkeypatch.setattr(leases, "accept_result", change_authority_before_atomic_accept)
    with pytest.raises(HTTPException) as rejected:
        api.handle_cluster_rpc(request)

    assert rejected.value.status_code == 403
    retained = tasks.repo.get(task["id"])
    assert retained["status"] in {"leased", "RECOVERY_REQUIRED"}
    assert retained["result"] is None


def test_signed_task_result_with_exact_fencing_token_keeps_failure_receipt_path(
    tmp_path, monkeypatch
):
    commander, worker, tasks, leases, task, lease = install_rpc_task(tmp_path, monkeypatch)
    payload = {
        "task_id": task["id"],
        "executed_by": worker.node_id,
        "lease_id": lease.lease_id,
        "fencing_token": lease.fencing_token,
        "status": "failed",
        "error": "Expected fixture worker failure",
    }

    result = api.handle_cluster_rpc(
        signed_result(commander, worker, payload, "exact-fence-control")
    )

    assert result["status"] == "ok"
    assert result["failed"]["status"] == "failed"
    assert tasks.repo.get(task["id"])["status"] == "failed"
    with pytest.raises(PermissionError):
        leases.validate_lease_execution(task["id"], worker.node_id, lease.fencing_token)

def test_local_task_result_requires_exact_active_execution_identity(tmp_path):
    database = Database(tmp_path / "local-task-identity.db")
    tasks = TaskManager(TaskRepository(database))
    task = tasks.create("A local identity fixture", {"max_attempts": 2})
    first = tasks.claim_next()
    assert first["id"] == task["id"]
    assert first["execution_id"]

    for supplied in (None, "", "another-execution"):
        with pytest.raises(ValueError, match="execution identity"):
            tasks.complete(task["id"], {"output": "must not commit"}, execution_id=supplied)
        assert tasks.repo.get(task["id"])["status"] == "running"

    requeued = tasks.retry_or_fail(
        task["id"], "retry the exact operation", execution_id=first["execution_id"]
    )
    assert requeued["status"] == "queued"
    assert requeued["execution_id"] is None

    second = tasks.claim_next()
    assert second["id"] == task["id"]
    assert second["execution_id"] and second["execution_id"] != first["execution_id"]
    with pytest.raises(ValueError, match="execution identity"):
        tasks.complete(task["id"], {"output": "stale first attempt"}, execution_id=first["execution_id"])
    assert tasks.repo.get(task["id"])["status"] == "running"
    completed = tasks.complete(
        task["id"], {"output": "current attempt"},
        execution_id=second["execution_id"],
    )
    assert completed["status"] == "completed"
    assert completed["result"] == {"output": "current attempt"}


def test_local_terminal_result_fails_closed_when_durable_execution_identity_is_missing(tmp_path):
    database = Database(tmp_path / "missing-task-identity.db")
    tasks = TaskManager(TaskRepository(database))
    task = tasks.create("A task with a damaged active identity")
    claimed = tasks.claim_next()
    assert claimed["id"] == task["id"]
    with database.get_connection() as conn:
        conn.execute("UPDATE tasks SET execution_id=NULL WHERE id=?", (task["id"],))
        conn.commit()

    with pytest.raises(ValueError, match="execution identity is missing"):
        tasks.complete(task["id"], {"output": "must not commit"}, execution_id=claimed["execution_id"])
    retained = tasks.repo.get(task["id"])
    assert retained["status"] == "running"
    assert retained["result"] is None

def test_transition_task_cannot_bypass_claim_or_execution_fenced_terminal_writes(tmp_path):
    database = Database(tmp_path / "transition-fencing.db")
    tasks = TaskManager(TaskRepository(database))
    task = tasks.create("A task that must use the claim API")

    for active_state in ("RUNNING", "LEASED"):
        with pytest.raises(ValueError, match="durable claim operation"):
            tasks.transition_task(task["id"], active_state)
        assert tasks.repo.get(task["id"])["status"] == "queued"

    claimed = tasks.claim_next()
    assert claimed["id"] == task["id"]
    for target in ("QUEUED", "COMPLETED", "SUCCEEDED", "FAILED", "CANCELLED"):
        with pytest.raises(ValueError, match="execution-fenced"):
            tasks.transition_task(task["id"], target)
        assert tasks.repo.get(task["id"])["status"] == "running"

    completed = tasks.complete(
        task["id"], {"output": "accepted"},
        execution_id=claimed["execution_id"],
    )
    assert completed["status"] == "completed"
