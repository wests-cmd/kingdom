import time
from threading import RLock
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend import api
from backend.cluster import capabilities as capabilities_module
from backend.cluster.identity import KingdomIdentity, KnightIdentity
from backend.cluster.node_registry import NodeRegistry
from backend.cluster.task_leasing import TaskLeaseManager
from backend.cluster.transport import RPCMessage
from backend.events.event_bus import event_bus
from backend.runtime import execution as execution_module
from backend.runtime.tasks import TaskManager
from backend.storage.db import Database
from backend.storage.repository import KnightRepository, TaskRepository

import backend.cluster.transport as transport_module
import backend.storage.db as database_module


@pytest.mark.parametrize("authority_change", ["revoke", "remove_capability"])
@pytest.mark.parametrize("result_status", ["completed", "failed"])
def test_signed_task_result_cannot_commit_after_worker_authority_changes(
    tmp_path, monkeypatch, authority_change, result_status
):
    database = Database(tmp_path / f"authority-race-{authority_change}-{result_status}.db")
    monkeypatch.setattr(database_module, "db", database)

    commander = KingdomIdentity(kingdom_id=f"KG-authority-race-{authority_change}-{result_status}")
    worker = KnightIdentity(f"KN-authority-race-{authority_change}-{result_status}", "Authority race fixture")
    knight_repository = KnightRepository(database)
    registry = NodeRegistry(repository=knight_repository)
    assert knight_repository.save({
        "id": worker.node_id,
        "role": "knight",
        "status": "CONNECTED",
        "node_state": "CONNECTED",
        "capabilities": ["compute"],
        "granted_capabilities": ["compute"],
        "health": "healthy",
        "is_local": False,
        "last_heartbeat": time.time(),
        "public_identity": worker.get_public_identity(),
        "fingerprint": worker.fingerprint,
        "kingdom_id": commander.node_id,
        "connection_metadata": {},
        "hardware_profile": {},
    })

    monkeypatch.setattr(api.KingdomIdentity, "get_or_create", classmethod(lambda _cls: commander))
    monkeypatch.setattr(api, "node_registry", registry)
    monkeypatch.setattr(capabilities_module, "node_registry", registry)
    monkeypatch.setattr(transport_module, "node_registry", registry)

    tasks = TaskManager(TaskRepository(database))
    task = tasks.create("Authority race fixture task", {"capability": "compute"})
    leases = TaskLeaseManager(database=database)
    lease = leases.issue_and_claim(
        task["id"], worker.node_id, "compute", expected_version=task["version"]
    )
    assert lease is not None
    tasks.load_persisted_tasks()

    observed_events = []
    runtime_events = []
    monkeypatch.setattr(
        event_bus,
        "publish",
        lambda event_type, data=None, source="system", task_id=None, **extra:
            observed_events.append((event_type, task_id, data)),
    )
    engine = SimpleNamespace(
        dispatch_lock=RLock(),
        tasks=tasks,
        events=SimpleNamespace(
            publish=lambda event_type, data=None, **kwargs:
                runtime_events.append((event_type, data, kwargs)),
        ),
        memory=SimpleNamespace(record_task=lambda *_args, **_kwargs: None),
    )
    monkeypatch.setattr(api, "engine", engine)
    monkeypatch.setattr(api, "task_lease_manager", leases)
    monkeypatch.setattr(
        execution_module,
        "verify_request_result",
        lambda *_args, **_kwargs: {"accepted": True},
    )

    original_validate = leases.validate_lease_execution

    def validate_then_change_authority(task_id, node_id, fencing_token):
        validated = original_validate(task_id, node_id, fencing_token)
        if authority_change == "revoke":
            capabilities_module.CapabilityAuthorizer.revoke_node(
                node_id, reason="Owner revoked worker during result acceptance"
            )
        else:
            capabilities_module.CapabilityAuthorizer.update_capabilities(node_id, [])
        return validated

    monkeypatch.setattr(leases, "validate_lease_execution", validate_then_change_authority)

    payload = {
        "task_id": task["id"],
        "executed_by": worker.node_id,
        "lease_id": lease.lease_id,
        "fencing_token": lease.fencing_token,
        "status": "failed" if result_status == "failed" else "completed",
    }
    if result_status == "failed":
        payload["error"] = "Worker-reported failure after authority change"
    else:
        payload["output"] = {"answer": "fixture output"}

    message = RPCMessage(
        sender_id=worker.node_id,
        target_id=commander.node_id,
        msg_type="task_result",
        payload=payload,
        msg_id=f"authority-race-{authority_change}-{result_status}",
    )
    request = api.RPCMessageRequest(**message.to_dict(
        signature=worker.sign_message(message.get_canonical_bytes()).hex()
    ))

    with pytest.raises(HTTPException) as rejected:
        api.handle_cluster_rpc(request)

    assert rejected.value.status_code == 403
    current = tasks.get(task["id"])
    assert current["status"] == "RECOVERY_REQUIRED"
    # A fresh manager must reconstruct the held state from the same durable database.
    restarted = TaskManager(TaskRepository(database))
    assert restarted.get(task["id"])["status"] == "RECOVERY_REQUIRED"
    assert restarted.counts()["recovery_required"] == 1
    assert current["cancellation_requested"] is True
    assert any(
        event_type == "task.recovery_required" and event_task_id == task["id"]
        for event_type, event_task_id, _data in observed_events
    )
    with database.get_connection() as conn:
        saved_lease = conn.execute(
            "SELECT revoked FROM leases WHERE lease_id=?", (lease.lease_id,)
        ).fetchone()
    assert saved_lease["revoked"] == 1
    assert not any(event_type in {"task.completed", "task.failed"} for event_type, _data, _kwargs in runtime_events)
    assert any(item["id"] == task["id"] and item["status"] == "RECOVERY_REQUIRED" for item in tasks.list())


def test_capability_change_only_holds_tasks_that_require_the_removed_capability(tmp_path, monkeypatch):
    database = Database(tmp_path / "capability-hold.db")
    repository = KnightRepository(database)
    registry = NodeRegistry(repository=repository)
    commander = KingdomIdentity(kingdom_id="KG-capability-hold")
    compute_worker = KnightIdentity("KN-capability-hold-compute", "Unaffected compute fixture")
    storage_worker = KnightIdentity("KN-capability-hold-storage", "Affected storage fixture")
    for worker in (compute_worker, storage_worker):
        repository.save({
            "id": worker.node_id,
            "role": "knight",
            "status": "CONNECTED",
            "node_state": "CONNECTED",
            "capabilities": ["compute", "storage_write"],
            "granted_capabilities": ["compute", "storage_write"],
            "health": "healthy",
            "is_local": False,
            "last_heartbeat": time.time(),
            "public_identity": worker.get_public_identity(),
            "fingerprint": worker.fingerprint,
            "kingdom_id": commander.node_id,
            "connection_metadata": {},
            "hardware_profile": {},
        })
    monkeypatch.setattr(capabilities_module, "node_registry", registry)
    monkeypatch.setattr(event_bus, "publish", lambda *_args, **_kwargs: None)

    tasks = TaskManager(TaskRepository(database))
    leases = TaskLeaseManager(database=database)
    compute_task = tasks.create("Compute fixture", {"capability": "compute"})
    compute_lease = leases.issue_and_claim(
        compute_task["id"], compute_worker.node_id, "compute", expected_version=compute_task["version"]
    )
    assert compute_lease is not None

    storage_task = tasks.create("Storage write fixture", {"capability": "storage_write"})
    storage_lease = leases.issue_and_claim(
        storage_task["id"], storage_worker.node_id, "storage_write", expected_version=storage_task["version"]
    )
    assert storage_lease is not None

    capabilities_module.CapabilityAuthorizer.update_capabilities(storage_worker.node_id, ["compute"])

    affected = tasks.get(storage_task["id"])
    assert affected["status"] == "RECOVERY_REQUIRED"
    assert tasks.counts()["recovery_required"] == 1
    unaffected = tasks.get(compute_task["id"])
    assert unaffected["status"] == "leased"
    assert leases.validate_lease_execution(
        compute_task["id"], compute_worker.node_id, compute_lease.fencing_token
    )
    with pytest.raises(PermissionError):
        leases.validate_lease_execution(
            storage_task["id"], storage_worker.node_id, storage_lease.fencing_token
        )

def test_capability_removal_holds_task_for_additional_required_capability(tmp_path, monkeypatch):
    database = Database(tmp_path / "additional-capability-hold.db")
    repository = KnightRepository(database)
    registry = NodeRegistry(repository=repository)
    worker = KnightIdentity("KN-additional-capability-hold", "Additional capability fixture")
    commander = KingdomIdentity(kingdom_id="KG-additional-capability-hold")
    assert repository.save({
        "id": worker.node_id,
        "role": "knight",
        "status": "CONNECTED",
        "node_state": "CONNECTED",
        "capabilities": ["compute", "process.execute"],
        "granted_capabilities": ["compute", "process.execute"],
        "health": "healthy",
        "last_heartbeat": time.time(),
        "public_identity": worker.get_public_identity(),
        "fingerprint": worker.fingerprint,
        "kingdom_id": commander.node_id,
        "connection_metadata": {},
        "hardware_profile": {},
    })
    monkeypatch.setattr(capabilities_module, "node_registry", registry)
    monkeypatch.setattr(event_bus, "publish", lambda *_args, **_kwargs: None)

    tasks = TaskManager(TaskRepository(database))
    leases = TaskLeaseManager(database=database)
    task = tasks.create("Model Lab harness", {
        "tool": "harness.run@1.0.0",
        "capability": "compute",
        "required_capabilities": ["process.execute"],
    })
    lease = leases.issue_and_claim(
        task["id"], worker.node_id, "compute", expected_version=task["version"]
    )
    assert lease is not None

    # The primary lease scope remains granted; the additional process.execute
    # requirement is the capability being removed.
    capabilities_module.CapabilityAuthorizer.update_capabilities(worker.node_id, ["compute"])

    current = tasks.get(task["id"])
    assert current["status"] == "RECOVERY_REQUIRED"
    assert current["cancellation_requested"] is True
    with database.get_connection() as conn:
        saved_lease = conn.execute(
            "SELECT revoked FROM leases WHERE lease_id=?", (lease.lease_id,)
        ).fetchone()
    assert saved_lease["revoked"] == 1
    restarted = TaskManager(TaskRepository(database))
    assert restarted.get(task["id"])["status"] == "RECOVERY_REQUIRED"


def test_capability_removal_holds_task_with_malformed_required_capability_metadata(tmp_path, monkeypatch):
    database = Database(tmp_path / "malformed-required-capability.db")
    repository = KnightRepository(database)
    registry = NodeRegistry(repository=repository)
    worker = KnightIdentity("KN-malformed-required-capability", "Malformed capability fixture")
    commander = KingdomIdentity(kingdom_id="KG-malformed-required-capability")
    repository.save({
        "id": worker.node_id,
        "role": "knight",
        "status": "CONNECTED",
        "node_state": "CONNECTED",
        "capabilities": ["compute", "process.execute"],
        "granted_capabilities": ["compute", "process.execute"],
        "health": "healthy",
        "last_heartbeat": time.time(),
        "public_identity": worker.get_public_identity(),
        "fingerprint": worker.fingerprint,
        "kingdom_id": commander.node_id,
        "connection_metadata": {},
        "hardware_profile": {},
    })
    monkeypatch.setattr(capabilities_module, "node_registry", registry)
    monkeypatch.setattr(event_bus, "publish", lambda *_args, **_kwargs: None)

    tasks = TaskManager(TaskRepository(database))
    leases = TaskLeaseManager(database=database)
    task = tasks.create("Malformed task", {
        "capability": "compute",
        "required_capabilities": "process.execute",
    })
    lease = leases.issue_and_claim(
        task["id"], worker.node_id, "compute", expected_version=task["version"]
    )
    assert lease is not None

    capabilities_module.CapabilityAuthorizer.update_capabilities(worker.node_id, ["compute"])
    assert tasks.get(task["id"])["status"] == "RECOVERY_REQUIRED"


@pytest.mark.parametrize(
    "corrupt_grants",
    ["not-json", "{}", '["compute", 7]'],
)
def test_capability_change_fences_active_tasks_when_persisted_grants_are_corrupt(
    tmp_path, monkeypatch, corrupt_grants
):
    database = Database(tmp_path / "corrupt-worker-grants.db")
    repository = KnightRepository(database)
    registry = NodeRegistry(repository=repository)
    worker = KnightIdentity("KN-corrupt-grants", "Corrupt grants fixture")
    commander = KingdomIdentity(kingdom_id="KG-corrupt-grants")
    repository.save({
        "id": worker.node_id,
        "role": "knight",
        "status": "CONNECTED",
        "node_state": "CONNECTED",
        "capabilities": ["compute"],
        "granted_capabilities": ["compute"],
        "health": "healthy",
        "last_heartbeat": time.time(),
        "public_identity": worker.get_public_identity(),
        "fingerprint": worker.fingerprint,
        "kingdom_id": commander.node_id,
        "connection_metadata": {},
        "hardware_profile": {},
    })
    monkeypatch.setattr(capabilities_module, "node_registry", registry)
    monkeypatch.setattr(event_bus, "publish", lambda *_args, **_kwargs: None)

    tasks = TaskManager(TaskRepository(database))
    leases = TaskLeaseManager(database=database)
    task = tasks.create("Compute task", {"capability": "compute"})
    lease = leases.issue_and_claim(
        task["id"], worker.node_id, "compute", expected_version=task["version"]
    )
    assert lease is not None
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE knights SET granted_capabilities_json=? WHERE id=?",
            (corrupt_grants, worker.node_id),
        )
        conn.commit()

    capabilities_module.CapabilityAuthorizer.update_capabilities(worker.node_id, ["compute"])
    assert tasks.get(task["id"])["status"] == "RECOVERY_REQUIRED"
    with database.get_connection() as conn:
        saved = conn.execute(
            "SELECT revoked FROM leases WHERE lease_id=?", (lease.lease_id,)
        ).fetchone()
    assert saved["revoked"] == 1


def test_node_registry_keeps_in_memory_repository_adapter_for_capability_updates(monkeypatch):
    class MemoryRepository:
        def __init__(self):
            self.nodes = {}

        def get(self, node_id):
            value = self.nodes.get(node_id)
            return dict(value) if value else None

        def save(self, node):
            self.nodes[node["id"]] = dict(node)
            return dict(node)

    repository = MemoryRepository()
    registry = NodeRegistry(repository=repository)
    repository.save({
        "id": "KN-memory-adapter",
        "role": "knight",
        "status": "CONNECTED",
        "node_state": "CONNECTED",
        "granted_capabilities": ["compute"],
        "capabilities": ["compute"],
    })
    monkeypatch.setattr(event_bus, "publish", lambda *_args, **_kwargs: None)

    updated = registry.update_granted_capabilities("KN-memory-adapter", ["storage_read"])
    assert updated["granted_capabilities"] == ["storage_read"]
    assert repository.get("KN-memory-adapter")["granted_capabilities"] == ["storage_read"]
