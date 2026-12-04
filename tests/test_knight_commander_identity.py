"""Commander identity must be looked up, never guessed when a remote node fails."""
import pytest
from backend.cluster.knight_daemon import KnightDaemon


def daemon_for_test(answer):
    daemon = object.__new__(KnightDaemon)
    daemon.node_id = "test-worker"
    daemon._http_request = lambda method, path, payload=None: answer
    return daemon


@pytest.mark.parametrize("answer", [{}, {"node_id": None}, {"node_id": ""},
                                    {"node_id": "with whitespace"}, {"node_id": 42}])
def test_missing_or_invalid_commander_identity_refused(answer):
    daemon = daemon_for_test(answer)
    with pytest.raises(RuntimeError):
        daemon._get_commander_id()


def test_lookup_network_failure_does_not_fall_back_to_default():
    daemon = daemon_for_test({})
    def unreachable(*_args, **_kwargs):
        raise RuntimeError("Commander unreachable")
    daemon._http_request = unreachable
    with pytest.raises(RuntimeError, match="unreachable"):
        daemon._get_commander_id()


def test_valid_commander_identity_is_preserved():
    assert daemon_for_test({"node_id": "KG-MASTER-01"})._get_commander_id() == "KG-MASTER-01"


@pytest.mark.parametrize(
    ("removed", "overrides"),
    [
        (("fencing_token",), {}),
        (("status",), {}),
        ((), {"fencing_token": None}),
        ((), {"fencing_token": True}),
        ((), {"fencing_token": 1.0}),
        ((), {"fencing_token": 0}),
        ((), {"fencing_token": -1}),
        ((), {"lease_id": None}),
        ((), {"lease_id": ""}),
        ((), {"status": "queued"}),
        ((), {"status": "completed"}),
        ((), {"id": ""}),
    ],
)
def test_worker_refuses_incomplete_or_nonleased_task_before_execution(monkeypatch, removed, overrides):
    from backend.runtime import execution

    task = {
        "id": "task-1",
        "status": "leased",
        "lease_id": "lease-1",
        "fencing_token": 1,
        "prompt": "fixture",
        "metadata": {"tool": "text.analyze@1.0.0"},
    }
    for key in removed:
        task.pop(key, None)
    task.update(overrides)

    daemon = object.__new__(KnightDaemon)
    daemon.node_id = "test-worker"
    calls = []

    def send_rpc(msg_type, payload):
        calls.append(msg_type)
        if msg_type == "task_poll":
            return {"status": "ok", "tasks": [task]}
        pytest.fail("A task without an exact active lease must not submit a result")

    daemon.send_rpc = send_rpc
    monkeypatch.setattr(
        execution,
        "execute_request",
        lambda *_args, **_kwargs: pytest.fail("Unleased task must not execute"),
    )

    assert daemon.poll_and_execute_task() is None
    assert calls == ["task_poll"]


def test_worker_returns_the_exact_active_lease_identity(monkeypatch):
    from backend.runtime import execution
    from backend.cluster import local_load, power_policy

    task = {
        "id": "task-2",
        "status": "leased",
        "lease_id": "lease-7",
        "fencing_token": 7,
        "prompt": "fixture",
        "metadata": {"tool": "text.analyze@1.0.0"},
    }
    daemon = object.__new__(KnightDaemon)
    daemon.node_id = "test-worker"
    daemon.granted_capabilities = ["compute"]
    calls = []

    def send_rpc(msg_type, payload):
        calls.append((msg_type, payload))
        if msg_type == "task_poll":
            return {"status": "ok", "tasks": [task]}
        return {"status": "ok"}

    daemon.send_rpc = send_rpc
    monkeypatch.setattr(execution, "execute_request", lambda *_args, **_kwargs: {"output": "fixture"})
    monkeypatch.setattr(execution, "verify_request_result", lambda *_args, **_kwargs: {"state": "VERIFIED"})
    monkeypatch.setattr(
        local_load,
        "local_load_metrics",
        lambda: {"power": {"status": "no_battery", "plugged": None, "battery_percent": None}},
    )
    monkeypatch.setattr(power_policy, "power_budget", lambda *_args, **_kwargs: {"allowed": True})

    result = daemon.poll_and_execute_task()

    assert result["fencing_token"] == 7
    assert result["lease_id"] == "lease-7"
    assert [name for name, _payload in calls] == ["task_poll", "task_result"]
    assert calls[1][1]["fencing_token"] == 7
    assert calls[1][1]["lease_id"] == "lease-7"
