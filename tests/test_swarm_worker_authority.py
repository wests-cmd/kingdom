"""Regression tests for swarm worker routing and execution authority."""

import asyncio
from types import SimpleNamespace

import pytest

from backend.security.node_security import NodeSecurityManager
from backend.swarm.manager import SwarmManager
from backend.swarm.workload_balancer import WorkloadBalancer


@pytest.mark.parametrize(
    ("prompt", "eligible", "expected"),
    [
        ("Run the Python tests and report the result", ["coder"], "coder"),
        ("Research the current issue", ["planner"], "planner"),
        ("Review this design", ["coder", "researcher"], "coder"),
    ],
)
def test_balancer_falls_back_only_within_enabled_candidates(prompt, eligible, expected):
    assert WorkloadBalancer().select_knight(prompt, eligible) == expected


def test_balancer_fails_closed_when_no_worker_is_enabled():
    with pytest.raises(RuntimeError, match="No Knight is enabled"):
        WorkloadBalancer().select_knight("Run the tests", [])


def _manager_with_registry_and_security(nodes, authorize):
    manager = SwarmManager.__new__(SwarmManager)
    manager.security = SimpleNamespace(nodes=nodes, authorize=authorize)
    manager.registry = SimpleNamespace(get=lambda _name: object())
    return manager


def test_revoked_worker_is_rejected_before_authorization():
    nodes = NodeSecurityManager()
    nodes.register_node("worker-a", token="server-owned-worker-token")
    nodes.revoke_node("worker-a")
    authorization_calls = []

    def authorize(**kwargs):
        authorization_calls.append(kwargs)
        raise AssertionError("authorize must not run for a revoked node")

    manager = _manager_with_registry_and_security(nodes, authorize)
    task = {"id": "task-1", "metadata": {}}

    with pytest.raises(PermissionError, match="not an active authorized worker"):
        asyncio.run(manager._run("worker-a", "Run a test", task))

    assert authorization_calls == []


def test_worker_token_comes_from_server_identity_not_task_metadata():
    nodes = NodeSecurityManager()
    nodes.register_node("worker-a", token="server-owned-worker-token")
    authorization_calls = []

    def authorize(**kwargs):
        authorization_calls.append(kwargs)
        return {"authorized": False, "reason": "test stops before execution"}

    manager = _manager_with_registry_and_security(nodes, authorize)
    task = {"id": "task-2", "metadata": {"worker_token": "caller-supplied-token"}}

    with pytest.raises(PermissionError, match="Security policy denied"):
        asyncio.run(manager._run("worker-a", "Run a test", task))

    assert len(authorization_calls) == 1
    assert authorization_calls[0]["token"] == "server-owned-worker-token"
