from concurrent.futures import ThreadPoolExecutor

from backend.cluster.identity import KingdomIdentity
from backend.cluster.node_registry import node_registry
from backend.cluster.transport import RPCMessage, RPCSecureTransport
from backend.storage.db import Database


class CountingDatabase(Database):
    def __init__(self, path):
        self.connection_calls = 0
        super().__init__(path)

    def get_connection(self):
        self.connection_calls += 1
        return super().get_connection()


def signed_heartbeat(identity, msg_id):
    message = RPCMessage(
        sender_id=identity.node_id,
        target_id=identity.node_id,
        msg_type="heartbeat",
        payload={"node_id": identity.node_id},
        msg_id=msg_id,
    )
    return message.to_dict(signature=identity.sign_message(message.get_canonical_bytes()).hex())


def verify(message, identity):
    return RPCSecureTransport(identity).verify_and_unwrap_message(
        message, expected_target_id=identity.node_id
    )


def rpc_environment(tmp_path, monkeypatch):
    import backend.storage.db as database_module

    database = CountingDatabase(tmp_path / "rpc-replay.db")
    database.connection_calls = 0
    monkeypatch.setattr(database_module, "db", database)
    # The sender is the receiving identity in these isolated transport tests;
    # avoid consulting the process-global fleet repository.
    monkeypatch.setattr(node_registry, "get_node", lambda _node_id: None)
    identity = KingdomIdentity(kingdom_id="replay-test-commander")
    return database, identity


def test_untrusted_rpc_signature_never_reads_replay_ledger(tmp_path, monkeypatch):
    database, identity = rpc_environment(tmp_path, monkeypatch)
    message = signed_heartbeat(identity, "untrusted-message")
    message["signature"] = "00" * 64

    result = verify(message, identity)

    assert result["valid"] is False
    assert "signature" in result["error"].lower()
    assert database.connection_calls == 0


def test_replay_admission_persists_across_transport_instances(tmp_path, monkeypatch):
    database, identity = rpc_environment(tmp_path, monkeypatch)
    message = signed_heartbeat(identity, "one-use-message")

    first = verify(message, identity)
    second = verify(message, identity)

    assert first["valid"] is True
    assert second["valid"] is False
    assert "duplicate" in second["error"].lower()


def test_concurrent_duplicate_rpc_id_is_accepted_exactly_once(tmp_path, monkeypatch):
    _database, identity = rpc_environment(tmp_path, monkeypatch)
    message = signed_heartbeat(identity, "concurrent-message")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: verify(message, identity), range(2)))

    assert sum(result["valid"] is True for result in results) == 1
    assert sum(result["valid"] is False for result in results) == 1


def test_unavailable_replay_ledger_fails_closed_without_claiming_replay(tmp_path, monkeypatch):
    database, identity = rpc_environment(tmp_path, monkeypatch)
    message = signed_heartbeat(identity, "ledger-unavailable-message")

    def unavailable_connection():
        raise OSError("database unavailable")

    monkeypatch.setattr(database, "get_connection", unavailable_connection)
    result = verify(message, identity)

    assert result["valid"] is False
    assert "ledger" in result["error"].lower()
    assert "unavailable" in result["error"].lower()
    assert "replay attack" not in result["error"].lower()
