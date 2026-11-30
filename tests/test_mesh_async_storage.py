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

def test_peer_analysis_tick_offloads_post_poll_revocation_check(monkeypatch, tmp_path):
    from backend.cluster.identity import KingdomIdentity
    from backend.cluster.node_registry import NodeInfo
    from backend.cluster.peer_analysis import PeerAnalysis
    from backend.cluster import local_load, power_policy
    from backend.runtime import execution
    from backend.storage.db import Database

    observed_threads = []
    node = NodeInfo('controller', node_state_val='CONNECTED',
                    granted_capabilities=['compute'], last_heartbeat=time.time())

    def slow_lookup(_peer_id):
        observed_threads.append(threading.get_ident())
        time.sleep(0.12)
        return node

    task = {
        'id': 'job', 'status': 'leased', 'lease_id': 'lease-1', 'fencing_token': 1,
        'assigned_knight': 'worker',
        'metadata': {'execution_target': 'remote', 'capability': 'compute',
                     'tool': 'text.analyze@1.0.0', 'tool_parameters': {'text': 'literal'}}
    }

    async def exchange(_peer_id, message):
        if message['msg_type'] == 'task_poll':
            return {'status': 'ok', 'tasks': [task]}
        return {'completed': {
            'id': 'job', 'status': 'completed',
            'result': {'executed_by': 'worker', 'verification': {'state': 'VERIFIED'}}
        }}

    database = Database(tmp_path / 'peer-analysis-post-poll.db')
    worker = PeerAnalysis(database, SimpleNamespace(get_node=slow_lookup),
                          KingdomIdentity('worker'), lambda: True, exchange, lambda *args: None)
    monkeypatch.setattr(local_load, 'local_load_metrics', lambda: {
        'cpu_percent': 1, 'memory_percent': 1, 'power': None})
    monkeypatch.setattr(power_policy, 'power_budget', lambda *args, **kwargs: {'allowed': True})
    monkeypatch.setattr(execution, 'execute_request', lambda *_args, **_kwargs: {'text': 'analyzed'})
    monkeypatch.setattr(execution, 'verify_request_result', lambda *_args, **_kwargs: {'state': 'VERIFIED'})

    _assert_event_loop_responsive(worker.tick('controller'), observed_threads)


def test_sync_mesh_offloads_synchronous_rpc_acceptance(monkeypatch):
    from backend import api
    from backend.cluster import transport

    observed_threads = []
    authority = SimpleNamespace(
        node_id='controller',
        node_state='CONNECTED',
        connection_metadata={'kingdom_endpoint': 'https://peer.example'},
    )
    mesh = SimpleNamespace(
        identity=SimpleNamespace(node_id='worker'),
        config=lambda: {'authority_id': 'controller', 'ca_pem': ''},
        registry=SimpleNamespace(get_node=lambda _node_id: authority),
    )
    monkeypatch.setattr(mesh_api, 'membership', lambda: mesh)
    monkeypatch.setattr(mesh_api, 'endpoint', lambda value: value)

    class SignedTransport:
        def __init__(self, _identity):
            pass
        def create_signed_message(self, *_args):
            return {'msg_id': 'mesh-request'}

    class Response:
        content = b'{}'
        def raise_for_status(self):
            pass
        def json(self):
            return {'sender_id': 'controller', 'msg_type': 'mesh_roster_response'}

    class Client:
        def __init__(self, *_args, **_kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_args):
            pass
        async def post(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr(transport, 'RPCSecureTransport', SignedTransport)
    monkeypatch.setattr(mesh_api.httpx, 'AsyncClient', Client)
    monkeypatch.setattr(api, 'RPCMessageRequest', SimpleNamespace(model_validate=lambda value: value))

    def slow_accept(_request):
        observed_threads.append(threading.get_ident())
        time.sleep(0.4)
        return {'status': 'accepted'}

    monkeypatch.setattr(api, 'handle_cluster_rpc', slow_accept)
    _assert_event_loop_responsive(mesh_api.sync_mesh(), observed_threads)


def test_reconnect_offloads_local_reports_and_rpc_acceptance(monkeypatch):
    from backend import api
    from backend.cluster import apprentice_inventory, federation_api, mesh_api

    observed_threads = []

    def slow(value):
        observed_threads.append(threading.get_ident())
        time.sleep(0.12)
        return value

    class Identity:
        node_id = 'worker'

    node = SimpleNamespace(
        public_identity={'node_type': 'commander'},
        node_state='CONNECTED',
        connection_metadata={'kingdom_endpoint': 'https://peer.example'},
    )
    proof = {'sender_id': 'peer', 'msg_type': 'inventory_snapshot',
             'payload': {'node_id': 'peer', 'request_id': 'heartbeat-1'}}

    class SignedTransport:
        def __init__(self, _identity):
            pass
        def create_signed_message(self, *_args):
            return {'msg_id': 'heartbeat-1'}

    class Response:
        def __init__(self, payload):
            self.payload = payload
        def raise_for_status(self):
            pass
        def json(self):
            return self.payload

    class Client:
        def __init__(self, *_args, **_kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_args):
            pass
        async def get(self, *_args, **_kwargs):
            return Response({'node_type': 'commander'})
        async def post(self, *_args, **_kwargs):
            return Response({'status': 'ok', 'ping': {'success': True},
                             'inventory_proof': proof})

    monkeypatch.setattr(federation_api, 'node_registry',
                        SimpleNamespace(get_node=lambda _node_id: slow(node)))
    monkeypatch.setattr(federation_api, 'endpoint', lambda value: value)
    monkeypatch.setattr(federation_api, 'KingdomIdentity',
                        SimpleNamespace(get_or_create=lambda: slow(Identity())))
    monkeypatch.setattr(federation_api, 'RPCSecureTransport', SignedTransport)
    monkeypatch.setattr(federation_api, 'check_identity', lambda *_args: None)
    monkeypatch.setattr(federation_api, 'check_inventory_receipt', lambda *_args: None)
    monkeypatch.setattr(federation_api, 'local_load_metrics', lambda: slow({'cpu_percent': 1}))
    monkeypatch.setattr(apprentice_inventory, 'local_inventory', lambda: slow({'version': 1}))
    monkeypatch.setattr(mesh_api, 'mesh_tls', lambda: slow(True))
    monkeypatch.setattr(federation_api.httpx, 'AsyncClient', Client)
    monkeypatch.setattr(api, 'RPCMessageRequest', SimpleNamespace(model_validate=lambda value: value))

    def slow_accept(_request):
        return slow({'status': 'accepted'})

    monkeypatch.setattr(api, 'handle_cluster_rpc', slow_accept)
    _assert_event_loop_responsive(federation_api.reconnect('peer'), observed_threads)


def test_sync_mesh_uses_one_owner_selected_tls_snapshot(monkeypatch):
    from backend import api
    from backend.cluster import transport

    loop_thread = threading.get_ident()
    config_threads = []
    config_calls = []
    client_options = {}
    accepted = []
    authority = SimpleNamespace(
        node_id='controller',
        node_state='CONNECTED',
        connection_metadata={'kingdom_endpoint': 'https://peer.example'},
    )

    def read_config():
        config_calls.append(True)
        config_threads.append(threading.get_ident())
        return {'authority_id': 'controller', 'ca_pem': ''}

    mesh = SimpleNamespace(
        identity=SimpleNamespace(node_id='worker'),
        config=read_config,
        registry=SimpleNamespace(get_node=lambda _node_id: authority),
    )
    monkeypatch.setattr(mesh_api, 'membership', lambda: mesh)
    monkeypatch.setattr(mesh_api, 'endpoint', lambda value: value)
    monkeypatch.setattr(
        mesh_api, 'mesh_tls',
        lambda: (_ for _ in ()).throw(AssertionError('TLS config must use the same owner-selected snapshot')),
    )

    class SignedTransport:
        def __init__(self, _identity):
            pass
        def create_signed_message(self, *_args):
            return {'msg_id': 'mesh-request'}

    class Response:
        content = b'{}'
        def raise_for_status(self):
            pass
        def json(self):
            return {'sender_id': 'controller', 'msg_type': 'mesh_roster_response'}

    class Client:
        def __init__(self, *_args, **kwargs):
            client_options.update(kwargs)
        async def __aenter__(self):
            return self
        async def __aexit__(self, *_args):
            pass
        async def post(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr(transport, 'RPCSecureTransport', SignedTransport)
    monkeypatch.setattr(mesh_api.httpx, 'AsyncClient', Client)
    monkeypatch.setattr(api, 'RPCMessageRequest', SimpleNamespace(model_validate=lambda value: value))
    monkeypatch.setattr(api, 'handle_cluster_rpc', lambda request: accepted.append(request) or {'status': 'accepted'})

    result = asyncio.run(mesh_api.sync_mesh())

    assert result == {'status': 'accepted'}
    assert len(config_calls) == 1
    assert config_threads and config_threads[0] != loop_thread
    assert client_options['verify'] is True
    assert client_options['follow_redirects'] is False
    assert client_options['trust_env'] is False
    assert accepted
