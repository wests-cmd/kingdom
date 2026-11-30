import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from backend.cluster import capabilities as capabilities_module
from backend.cluster.node_registry import NodeRegistry, NodeState
from backend.events.event_bus import event_bus
from backend.storage.db import Database
from backend.storage.repository import KnightRepository


def _registry(tmp_path):
    database = Database(tmp_path / "revocation.db")
    repository = KnightRepository(database)
    registry = NodeRegistry(repository=repository)
    repository.save({
        "id": "remote-worker",
        "role": "knight",
        "status": "APPROVED",
        "node_state": "APPROVED",
        "capabilities": ["compute"],
        "granted_capabilities": ["compute"],
        "health": "healthy",
        "is_local": False,
        "last_heartbeat": time.time(),
        "public_identity": {"node_id": "remote-worker"},
        "fingerprint": "remote-worker-fingerprint",
        "kingdom_id": "local-commander",
        "connection_metadata": {},
        "hardware_profile": {},
    })
    return repository, registry


def test_revoke_atomically_clears_grants_and_persists_one_revocation_event(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    events = []

    def publish(event_type, data=None, source="system", task_id=None, *, persist=True, **extra):
        events.append((event_type, persist, data))
        return {"event_type": event_type}

    monkeypatch.setattr(capabilities_module, "node_registry", registry)
    monkeypatch.setattr(event_bus, "publish", publish)

    revoked = capabilities_module.CapabilityAuthorizer.revoke_node(
        "remote-worker", "Owner removed the device"
    )
    saved = repository.get("remote-worker")

    assert revoked["node_state"] == "REVOKED"
    assert saved["node_state"] == "REVOKED"
    assert saved["granted_capabilities"] == []
    assert saved["health"] == "unhealthy"
    assert repository.record_heartbeat("remote-worker", "healthy", time.time() + 1) is None
    assert [(name, durable) for name, durable, _ in events] == [
        ("cluster.node_state_changed", False),
        ("cluster.node_revoked", True),
    ]


def test_concurrent_heartbeat_cannot_restore_revoked_node_or_grants(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)
    barrier = Barrier(2)

    def heartbeat():
        barrier.wait(timeout=5)
        return repository.record_heartbeat("remote-worker", "healthy", time.time() + 1)

    def revoke():
        barrier.wait(timeout=5)
        return registry.update_node_state("remote-worker", NodeState.REVOKED, reason="concurrent owner revoke")

    with ThreadPoolExecutor(max_workers=2) as pool:
        heartbeat_result, revoke_result = list(pool.map(lambda fn: fn(), (heartbeat, revoke)))

    saved = repository.get("remote-worker")
    assert revoke_result["node_state"] == "REVOKED"
    assert saved["node_state"] == "REVOKED"
    assert saved["granted_capabilities"] == []
    assert heartbeat_result is None or heartbeat_result["node_state"] in {"APPROVED", "CONNECTED"}


def test_revoked_node_cannot_be_reconnected_by_a_late_state_transition(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)

    registry.update_node_state("remote-worker", NodeState.REVOKED, reason="owner revoke")

    with pytest.raises(ValueError, match="Invalid node state transition"):
        registry.update_node_state("remote-worker", NodeState.CONNECTED, reason="late heartbeat")

    saved = repository.get("remote-worker")
    assert saved["node_state"] == "REVOKED"
    assert saved["granted_capabilities"] == []
