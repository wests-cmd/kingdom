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


def test_peer_analysis_tick_offloads_blocking_registry_reads(monkeypatch, tmp_path):
    from backend.cluster.identity import KingdomIdentity
    from backend.cluster.node_registry import NodeInfo
    from backend.cluster.peer_analysis import PeerAnalysis
    from backend.cluster import local_load, power_policy
    from backend.storage.db import Database

    observed_threads = []
    def slow_lookup(_peer_id):
        observed_threads.append(threading.get_ident())
        time.sleep(0.4)
        return NodeInfo('controller', node_state_val='CONNECTED',
                        granted_capabilities=['compute'], last_heartbeat=time.time())

    async def exchange(_peer_id, _message):
        return {'status': 'ok', 'tasks': []}

    database = Database(tmp_path / 'peer-analysis-registry.db')
    worker = PeerAnalysis(database, SimpleNamespace(get_node=slow_lookup),
                          KingdomIdentity('worker'), lambda: True, exchange, lambda *args: None)
    monkeypatch.setattr(local_load, 'local_load_metrics', lambda: {
        'cpu_percent': 1, 'memory_percent': 1, 'power': None})
    monkeypatch.setattr(power_policy, 'power_budget', lambda *args, **kwargs: {'allowed': True})

    _assert_event_loop_responsive(worker.tick('controller'), observed_threads)


def test_peer_analysis_tick_offloads_legacy_receipt_sqlite(monkeypatch, tmp_path):
    from backend.cluster.identity import KingdomIdentity
    from backend.cluster.node_registry import NodeInfo
    from backend.cluster.peer_analysis import PeerAnalysis
    from backend.cluster import local_load, power_policy
    from backend.runtime import execution
    from backend.storage.db import Database

    observed_threads = []
    database = Database(tmp_path / 'peer-analysis-receipts.db')
    original_connection = database.get_connection

    async def exchange(_peer_id, message):
        if message['msg_type'] == 'task_poll':
            return {'status': 'ok', 'tasks': [task]}
        return {'completed': {
            'id': 'job', 'status': 'completed',
            'result': {'executed_by': 'worker', 'verification': {'state': 'VERIFIED'}}
        }}

    identity = KingdomIdentity('worker')
    node = NodeInfo('controller', node_state_val='CONNECTED',
                    granted_capabilities=['compute'], last_heartbeat=time.time())
    worker = PeerAnalysis(database, SimpleNamespace(get_node=lambda _peer_id: node),
                          identity, lambda: True, exchange, lambda *args: None)
    def slow_connection():
        observed_threads.append(threading.get_ident())
        time.sleep(0.4)
        return original_connection()
    monkeypatch.setattr(database, 'get_connection', slow_connection)
    monkeypatch.setattr(local_load, 'local_load_metrics', lambda: {
        'cpu_percent': 1, 'memory_percent': 1, 'power': None})
    monkeypatch.setattr(power_policy, 'power_budget', lambda *args, **kwargs: {'allowed': True})
    monkeypatch.setattr(execution, 'execute_request', lambda *_args, **_kwargs: {'text': 'analyzed'})
    monkeypatch.setattr(execution, 'verify_request_result', lambda *_args, **_kwargs: {'state': 'VERIFIED'})

    task = {
        'id': 'job', 'status': 'leased', 'lease_id': 'lease-1', 'fencing_token': 1,
        'assigned_knight': 'worker',
        'metadata': {'execution_target': 'remote', 'capability': 'compute',
                     'tool': 'text.analyze@1.0.0', 'tool_parameters': {'text': 'literal'}}
    }
    _assert_event_loop_responsive(worker.tick('controller'), observed_threads)


def test_consume_peer_analysis_offloads_first_use_storage_initialization(monkeypatch):
    from backend.cluster import federation_api, peer_analysis_return

    observed_threads = []
    class Worker:
        async def tick(self, _node_id):
            return {'status': 'idle'}

    def slow_factory():
        observed_threads.append(threading.get_ident())
        time.sleep(0.4)
        return Worker()

    async def idle_dispatch(*_args, **_kwargs):
        return {'status': 'idle'}

    from backend.api import engine, task_lease_manager, handle_cluster_rpc  # noqa: F401
    monkeypatch.setattr(federation_api, 'configured_analysis_worker', slow_factory)
    monkeypatch.setattr(peer_analysis_return, 'dispatch_one', idle_dispatch)

    _assert_event_loop_responsive(federation_api.consume_peer_analysis('controller'), observed_threads)
