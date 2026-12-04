import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from backend.cluster import capabilities as capabilities_module
from backend.cluster.node_registry import NodeRegistry, NodeState
from backend.cluster.identity import KingdomIdentity, KnightIdentity
from backend.cluster.pairing import PairingManager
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

    with pytest.raises(ValueError, match="terminal"):
        registry.update_node_state("remote-worker", NodeState.CONNECTED, reason="late heartbeat")

    saved = repository.get("remote-worker")
    assert saved["node_state"] == "REVOKED"
    assert saved["granted_capabilities"] == []


def test_admin_override_cannot_resurrect_a_revoked_identity(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)

    registry.update_node_state("remote-worker", NodeState.REVOKED, reason="owner revoke")

    with pytest.raises(ValueError, match="terminal"):
        registry.update_node_state(
            "remote-worker", NodeState.APPROVED, reason="unsafe override", admin_override=True
        )

    saved = repository.get("remote-worker")
    assert saved["node_state"] == "REVOKED"
    assert saved["granted_capabilities"] == []


def test_revoked_node_cannot_be_reapproved_or_regranted(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    monkeypatch.setattr(capabilities_module, "node_registry", registry)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)

    registry.update_node_state("remote-worker", NodeState.REVOKED, reason="owner revoke")

    with pytest.raises(ValueError, match="PENDING_APPROVAL"):
        capabilities_module.CapabilityAuthorizer.approve_node_and_capabilities(
            "remote-worker", ["compute"]
        )
    with pytest.raises(ValueError, match="approved node"):
        capabilities_module.CapabilityAuthorizer.update_capabilities(
            "remote-worker", ["compute"]
        )

    saved = repository.get("remote-worker")
    assert saved["node_state"] == "REVOKED"
    assert saved["granted_capabilities"] == []


def test_fresh_pending_pairing_is_the_only_approval_source(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    monkeypatch.setattr(capabilities_module, "node_registry", registry)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)

    pending = repository.get("remote-worker")
    pending["node_state"] = "PENDING_APPROVAL"
    pending["status"] = "PENDING_APPROVAL"
    pending["granted_capabilities"] = []
    assert repository.save(pending) is True

    approved = capabilities_module.CapabilityAuthorizer.approve_node_and_capabilities(
        "remote-worker", ["compute", "tool_execution"]
    )

    assert approved["node_state"] == "APPROVED"
    assert approved["granted_capabilities"] == ["compute", "tool_execution"]


def test_concurrent_approval_and_revocation_never_leave_grants(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    monkeypatch.setattr(capabilities_module, "node_registry", registry)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)

    pending = repository.get("remote-worker")
    pending["node_state"] = "PENDING_APPROVAL"
    pending["status"] = "PENDING_APPROVAL"
    pending["granted_capabilities"] = []
    assert repository.save(pending) is True
    barrier = Barrier(2)

    def approve():
        barrier.wait(timeout=5)
        try:
            return capabilities_module.CapabilityAuthorizer.approve_node_and_capabilities(
                "remote-worker", ["compute"]
            )
        except ValueError:
            return None

    def revoke():
        barrier.wait(timeout=5)
        return registry.update_node_state("remote-worker", NodeState.REVOKED, reason="concurrent revoke")

    with ThreadPoolExecutor(max_workers=2) as pool:
        approved, revoked = list(pool.map(lambda fn: fn(), (approve, revoke)))

    saved = repository.get("remote-worker")
    assert revoked["node_state"] == "REVOKED"
    assert saved["node_state"] == "REVOKED"
    assert saved["granted_capabilities"] == []
    assert approved is None or approved["node_state"] == "APPROVED"


def test_revoked_identity_cannot_reenroll_with_a_fresh_invitation(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)
    kingdom = KingdomIdentity(kingdom_id="local-commander")
    knight = KnightIdentity(knight_id="remote-worker")

    existing = repository.get("remote-worker")
    existing["public_identity"] = knight.get_public_identity()
    existing["fingerprint"] = knight.fingerprint
    existing["kingdom_id"] = kingdom.node_id
    assert repository.save(existing) is True
    registry.update_node_state("remote-worker", NodeState.REVOKED, reason="owner revoke")

    manager = PairingManager(kingdom_identity=kingdom, registry=registry)
    invitation = manager.create_invitation()
    code = invitation["code"]
    signature = knight.sign_message(
        f"{code}:{knight.node_id}:{kingdom.node_id}".encode("utf-8")
    ).hex()
    result = manager.process_pairing_request({
        "code": code,
        "expected_kingdom_id": kingdom.node_id,
        "knight_public_identity": knight.get_public_identity(),
        "requested_capabilities": ["compute"],
        "signature": signature,
        "is_local": False,
    })

    saved = repository.get("remote-worker")
    assert result["success"] is False
    assert "revoked" in result["error"].lower()
    assert invitation["used"] is False
    assert saved["node_state"] == "REVOKED"
    assert saved["granted_capabilities"] == []


def test_pairing_cannot_downgrade_an_already_approved_identity(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)
    kingdom = KingdomIdentity(kingdom_id="local-commander")
    knight = KnightIdentity(knight_id="remote-worker")
    existing = repository.get("remote-worker")
    existing["public_identity"] = knight.get_public_identity()
    existing["fingerprint"] = knight.fingerprint
    existing["kingdom_id"] = kingdom.node_id
    existing["granted_capabilities"] = ["compute"]
    assert repository.save(existing) is True

    manager = PairingManager(kingdom_identity=kingdom, registry=registry)
    invitation = manager.create_invitation()
    code = invitation["code"]
    signature = knight.sign_message(
        f"{code}:{knight.node_id}:{kingdom.node_id}".encode("utf-8")
    ).hex()
    result = manager.process_pairing_request({
        "code": code,
        "expected_kingdom_id": kingdom.node_id,
        "knight_public_identity": knight.get_public_identity(),
        "requested_capabilities": ["gpu"],
        "signature": signature,
        "is_local": False,
    })

    saved = repository.get("remote-worker")
    assert result["success"] is False
    assert saved["node_state"] == "APPROVED"
    assert saved["granted_capabilities"] == ["compute"]


def test_pairing_invitation_is_consumed_once_under_concurrency(tmp_path, monkeypatch):
    _repository, registry = _registry(tmp_path)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)
    manager = PairingManager(
        kingdom_identity=KingdomIdentity(kingdom_id="local-commander"),
        registry=registry,
    )
    invitation = manager.create_invitation()
    code = invitation["code"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        consumed = list(pool.map(lambda _index: manager._consume_invitation(code), range(2)))
    assert sorted(consumed) == [False, True]
    assert invitation["used"] is True


def test_quarantined_identity_cannot_be_reapproved_with_admin_override(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)
    quarantined = repository.get("remote-worker")
    quarantined["node_state"] = "QUARANTINED"
    quarantined["status"] = "QUARANTINED"
    assert repository.save(quarantined) is True

    with pytest.raises(ValueError, match="Quarantined"):
        registry.update_node_state(
            "remote-worker", NodeState.APPROVED, reason="unsafe unquarantine", admin_override=True
        )

    saved = repository.get("remote-worker")
    assert saved["node_state"] == "QUARANTINED"
    assert saved["granted_capabilities"] == []


def test_unknown_persisted_node_state_fails_closed(tmp_path, monkeypatch):
    repository, registry = _registry(tmp_path)
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)
    with repository.db.get_connection() as conn:
        conn.execute("UPDATE knights SET node_state='UNKNOWN' WHERE id='remote-worker'")
        conn.commit()

    with pytest.raises(ValueError, match="Unknown node state"):
        registry.update_node_state("remote-worker", NodeState.CONNECTED, reason="late heartbeat")

    saved = repository.get("remote-worker")
    assert saved["node_state"] == "UNKNOWN"
    assert saved["granted_capabilities"] == ["compute"]


def test_legacy_repository_adapter_fails_closed_for_unknown_and_quarantined_states(monkeypatch):
    class LegacyRepository:
        def __init__(self):
            self.data = {
                "unknown": {"id": "unknown", "node_state": "UNKNOWN", "status": "UNKNOWN",
                            "granted_capabilities": ["compute"]},
                "quarantined": {"id": "quarantined", "node_state": "QUARANTINED", "status": "QUARANTINED",
                                "granted_capabilities": []},
            }
        def get(self, node_id):
            return self.data.get(node_id)
        def save(self, node):
            self.data[node["id"]] = node
            return node
        def list_all(self):
            return list(self.data.values())

    registry = NodeRegistry(repository=LegacyRepository())
    monkeypatch.setattr(event_bus, "publish", lambda *args, **kwargs: None)

    with pytest.raises(ValueError, match="Unknown node state"):
        registry.update_node_state("unknown", NodeState.CONNECTED)
    with pytest.raises(ValueError, match="Quarantined"):
        registry.update_node_state("quarantined", NodeState.APPROVED, admin_override=True)


def test_missing_node_does_not_publish_approval_success(tmp_path, monkeypatch):
    _repository, registry = _registry(tmp_path)
    events = []
    monkeypatch.setattr(capabilities_module, "node_registry", registry)
    monkeypatch.setattr(event_bus, "publish", lambda name, *args, **kwargs: events.append(name))

    assert capabilities_module.CapabilityAuthorizer.approve_node_and_capabilities(
        "missing-node", ["compute"]
    ) is None
    assert events == []
