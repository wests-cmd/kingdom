"""Regression tests for synchronous mesh storage used by async network paths."""
import asyncio
import threading
import time
from types import SimpleNamespace

from backend.cluster import mesh_api


def _assert_event_loop_responsive(coroutine, observed_threads):
    async def run():
        loop_thread = threading.get_ident()
        task = asyncio.create_task(coroutine)
        started = time.monotonic()
        await asyncio.sleep(0.05)
        assert time.monotonic() - started < 0.25
        await task
        assert observed_threads
        assert all(thread_id != loop_thread for thread_id in observed_threads)

    asyncio.run(run())


def test_sync_mesh_offloads_membership_config_read(monkeypatch):
    observed_threads = []

    def slow_config():
        observed_threads.append(threading.get_ident())
        time.sleep(0.4)
        return {"authority_id": "local"}

    mesh = SimpleNamespace(
        identity=SimpleNamespace(node_id="local"),
        config=slow_config,
        registry=SimpleNamespace(),
    )
    monkeypatch.setattr(mesh_api, "membership", lambda: mesh)

    # Warm imports before timing so the assertion measures storage, not imports.
    from backend.api import handle_cluster_rpc  # noqa: F401
    from backend.cluster.transport import RPCSecureTransport  # noqa: F401

    _assert_event_loop_responsive(mesh_api.sync_mesh(), observed_threads)


def test_sync_mesh_offloads_approved_peer_lookup(monkeypatch):
    observed_threads = []

    def slow_lookup(_node_id):
        observed_threads.append(threading.get_ident())
        time.sleep(0.4)
        return SimpleNamespace(node_state="REVOKED")

    mesh = SimpleNamespace(
        identity=SimpleNamespace(node_id="local"),
        config=lambda: {"authority_id": "remote"},
        registry=SimpleNamespace(get_node=slow_lookup),
    )
    monkeypatch.setattr(mesh_api, "membership", lambda: mesh)

    from backend.api import handle_cluster_rpc  # noqa: F401
    from backend.cluster.transport import RPCSecureTransport  # noqa: F401

    _assert_event_loop_responsive(mesh_api.sync_mesh(), observed_threads)
