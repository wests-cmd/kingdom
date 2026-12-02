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
from backend.storage.repository import TaskRepository

import backend.cluster.transport as transport_module
import backend.storage.db as database_module


MISSING = object()


def install_rpc_task(tmp_path, monkeypatch):
    database = Database(tmp_path / "task-result-fencing.db")
    monkeypatch.setattr(database_module, "db", database)

    commander = KingdomIdentity(kingdom_id="KG-task-result-fencing")
    worker = KnightIdentity("KN-task-result-fencing", "Fencing test worker")
    node = SimpleNamespace(
        node_state=NodeState.CONNECTED.value,
        connection_metadata={},
        kingdom_id=commander.node_id,
        public_identity=worker.get_public_identity(),
    )
    registry = SimpleNamespace(
        get_node=lambda node_id: node if node_id == worker.node_id else None
    )
    monkeypatch.setattr(api.KingdomIdentity, "get_or_create", classmethod(lambda _cls: commander))
    monkeypatch.setattr(api, "node_registry", registry)
    monkeypatch.setattr(transport_module, "node_registry", registry)

    tasks = TaskManager(TaskRepository(database))
    task = tasks.create("A harmless leased fixture task", {"capability": "compute"})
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
