import pytest

from backend.storage.db import Database
from sdk.kingdom_sdk import KingdomSDK


@pytest.mark.parametrize(
    ("configured", "expected"),
    [("NORMAL", 1), ("FULL", 2), ("EXTRA", 2), ("OFF", 2), ("unsafe;FULL", 2)],
)
def test_sqlite_sync_mode_is_bounded_and_applied_per_connection(
    tmp_path, monkeypatch, configured, expected
):
    monkeypatch.setenv("KINGDOM_SQLITE_SYNC", configured)
    database = Database(tmp_path / "sync-mode.sqlite")
    with database.get_connection() as connection:
        actual = connection.execute("PRAGMA synchronous").fetchone()[0]
    assert actual == expected


def test_sqlite_sync_mode_defaults_to_full(tmp_path, monkeypatch):
    monkeypatch.delenv("KINGDOM_SQLITE_SYNC", raising=False)
    database = Database(tmp_path / "default-sync-mode.sqlite")
    with database.get_connection() as connection:
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 2


class FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"ok": True}


class FakeClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.paths = []
        self.closed = False

    def get(self, path):
        self.paths.append(path)
        return FakeResponse()

    def close(self):
        self.closed = True


def test_sdk_context_manager_closes_http_client(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr("sdk.kingdom_sdk.httpx.Client", lambda **kwargs: client)
    with KingdomSDK("http://localhost:8000") as sdk:
        assert sdk.client is client
    assert client.closed


def test_sdk_encodes_task_and_skill_resource_identifiers(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr("sdk.kingdom_sdk.httpx.Client", lambda **kwargs: client)
    sdk = KingdomSDK("http://localhost:8000")
    assert sdk.get_task("task/with spaces") == {"ok": True}
    assert sdk.check_skill_readiness("skill/with spaces") == {"ok": True}
    assert client.paths == [
        "/tasks/task%2Fwith%20spaces",
        "/skills/skill%2Fwith%20spaces/readiness",
    ]
    sdk.close()
    assert client.closed
