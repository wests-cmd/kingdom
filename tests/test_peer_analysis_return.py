"""Same-connection native analysis; real computation, leases and signed RPCs."""
import asyncio
import threading
import time
from types import SimpleNamespace
from copy import deepcopy
import pytest

from backend.cluster.peer_analysis_return import AnalysisReturn, dispatch_one
from backend.cluster.peer_analysis import PeerAnalysis
from backend.cluster.identity import KingdomIdentity
from backend.cluster.node_registry import NodeInfo
from backend.cluster.task_leasing import TaskLeaseManager
from backend.storage.db import Database
from backend.storage.repository import KnightRepository, TaskRepository
from backend.runtime.tasks import TaskManager


def responsive_pair(offered):
    native_worker, _, offer = offered
    database = Database(native_worker.db.db_path.parent/'controller.db')
    tasks, leases = TaskManager(TaskRepository(database)), TaskLeaseManager(database=database)
    node = NodeInfo('worker', fingerprint=native_worker.identity.fingerprint,
        public_identity=native_worker.identity.get_public_identity(), granted_capabilities=['compute'],
        connection_metadata={'native_analysis_return': True})
    # The atomic acceptance transaction reads the current grant from the
    # controller's durable Knight repository, not this in-memory projection.
    KnightRepository(database).save({
        'id': 'worker', 'role': 'knight', 'node_state': 'CONNECTED',
        'status': 'CONNECTED', 'capabilities': ['compute'],
        'granted_capabilities': ['compute'], 'health': 'healthy',
        'last_heartbeat': time.time(),
    })
    calls = []

    async def exchange(peer, message):
        calls.append(message)
        result = AnalysisReturn(native_worker).receive('controller', message['payload'])
        return RPCSecureTransport(native_worker.identity).create_signed_message('controller', 'task_result',
            {**result, 'request_id': message['msg_id']})

    from backend.cluster.transport import RPCSecureTransport
    controller = PeerAnalysis(database, SimpleNamespace(get_node=lambda _: node),
        KingdomIdentity('controller'), lambda: True, exchange, lambda *a: None)
    engine = SimpleNamespace(tasks=tasks, status=lambda: {'running': True}, dispatch_lock=threading.RLock(),
        execution_policy=SimpleNamespace(get=lambda: {'level': 5}),
        dispatch_remote_task=lambda ident, peer, cap, manager: tasks.claim_remote_atomically(ident, peer, cap, manager))

    def accept(proof):
        from backend.runtime.execution import verify_request_result
        payload = proof['payload']
        selected = tasks.get(payload['task_id'])
        leases.validate_lease_execution(selected['id'], 'worker', payload['fencing_token'])
        verified = verify_request_result(selected, payload['output'], allow_local_model=False)
        completed = tasks.accept_leased_result(
            leases, selected['id'], 'worker', payload['lease_id'],
            payload['fencing_token'], selected['version'],
            result={'output': payload['output'], 'verification': verified, 'executed_by': 'worker'},
        )
        return {'completed': completed}

    return database, controller, engine, leases, accept, calls, offer


def test_only_explicit_feature_reports_change_persisted_support(tmp_path, monkeypatch):
    from backend.cluster import heartbeat
    from backend.cluster.node_registry import NodeRegistry
    from backend.storage.repository import KnightRepository
    repository = KnightRepository(Database(tmp_path/'feature.db'))
    registry = NodeRegistry(repository=repository)
    metadata = {'kingdom_endpoint': 'https://127.0.0.1:11440', 'native_analysis_return': True}
    repository.save(NodeInfo('worker', node_state_val='CONNECTED', connection_metadata=metadata).to_dict())
    monkeypatch.setattr(heartbeat, 'node_registry', registry)
    manager = heartbeat.HeartbeatManager()
    assert manager.ping('worker')['success']
    assert repository.get('worker')['connection_metadata'] == metadata
    assert manager.ping('worker', native_analysis_return=False)['success']
    assert repository.get('worker')['connection_metadata'] == {**metadata, 'native_analysis_return': False}
    with pytest.raises(ValueError):
        manager.ping('worker', native_analysis_return='true')
    assert repository.get('worker')['connection_metadata']['native_analysis_return'] is False


@pytest.mark.parametrize('delay', ['sqlite', 'acceptance'])
def test_slow_sqlite_and_acceptance_leave_heartbeat_loop_responsive(offered, delay, monkeypatch):
    database, controller, engine, leases, accept, _, _ = responsive_pair(offered)
    worker_threads = []
    if delay == 'sqlite':
        # The fixture uses a pre-leased task, so selection is read-only. In WAL
        # mode BEGIN EXCLUSIVE does not block this reader; instead delay the
        # real connection acquisition to exercise the exact synchronous path.
        original_connection = database.get_connection
        delayed = threading.Event()

        def slow_connection():
            worker_threads.append(threading.get_ident())
            if not delayed.is_set():
                delayed.set()
                time.sleep(.35)
            return original_connection()

        monkeypatch.setattr(database, 'get_connection', slow_connection)
    else:
        original_accept = accept

        def accept(proof):
            worker_threads.append(threading.get_ident())
            time.sleep(.35)
            return original_accept(proof)

    async def observe():
        loop_thread = threading.get_ident()
        beats = 0
        pending = asyncio.create_task(dispatch_one(controller, 'worker', engine, leases, accept))
        while not pending.done():
            await asyncio.sleep(.01)
            beats += 1
        result = await pending
        return result, beats, loop_thread

    result, beats, loop_thread = asyncio.run(observe())
    assert result['status'] == 'verified'
    assert beats >= 8, 'Slow storage/verification blocked unrelated heartbeat ticks'
    assert worker_threads, 'The selected blocking operation was not exercised'
    assert all(thread_id != loop_thread for thread_id in worker_threads), (
        'Synchronous storage/verification ran on the network event-loop thread'
    )


def test_cancelling_blocked_selection_retains_lease_without_sending_or_detaching_claim(offered, monkeypatch):
    from backend.cluster import peer_analysis_return
    database, controller, engine, leases, accept, calls, offer = responsive_pair(offered)
    entered, release = threading.Event(), threading.Event()
    original = peer_analysis_return._prepare_offer

    def blocked(*args):
        entered.set()
        if not release.wait(5):
            raise AssertionError('Test did not release selection')
        return original(*args)

    monkeypatch.setattr(peer_analysis_return, '_prepare_offer', blocked)

    async def cancel_then_retry():
        pending = asyncio.create_task(dispatch_one(controller, 'worker', engine, leases, accept))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            pending.cancel()
            # Under WAL, an exclusive writer no longer blocks a snapshot reader.
            # This explicit barrier proves the cancellation race in either mode.
            await asyncio.sleep(0)
            assert controller.lock.locked(), 'Cancelled dispatcher released a still-running claim'
            assert (await dispatch_one(controller, 'worker', engine, leases, accept))['status'] == 'held'
            assert calls == []
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert calls == []
        retained = engine.tasks.get(offer['task']['id'])
        assert retained['status'] == 'leased' and retained['lease_id'] == offer['task']['lease_id']
        return await dispatch_one(controller, 'worker', engine, leases, accept)
    assert asyncio.run(cancel_then_retry())['status'] == 'verified'
    assert len(calls) == 1


def test_cancelling_acceptance_waits_for_commit_and_does_not_reexecute(offered, monkeypatch):
    _, controller, engine, leases, accept, calls, offer = responsive_pair(offered)
    started = threading.Event()
    def slow_accept(proof):
        started.set()
        time.sleep(.25)
        return accept(proof)

    async def cancel_after_acceptance_starts():
        pending = asyncio.create_task(dispatch_one(controller, 'worker', engine, leases, slow_accept))
        while not started.is_set():
            await asyncio.sleep(.005)
        pending.cancel()
        await asyncio.sleep(.02)
        assert controller.lock.locked()
        assert (await dispatch_one(controller, 'worker', engine, leases, accept))['status'] == 'held'
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert engine.tasks.get(offer['task']['id'])['status'] == 'completed'
        monkeypatch.setattr('backend.runtime.execution.execute_request', lambda *a: pytest.fail('Duplicate execution'))
        assert (await dispatch_one(controller, 'worker', engine, leases, accept))['status'] == 'idle'
    asyncio.run(cancel_after_acceptance_starts())
    assert len(calls) == 1


@pytest.fixture
def offered(tmp_path, monkeypatch):
    worker_id = KingdomIdentity('worker')
    controller_id = KingdomIdentity('controller')
    node = NodeInfo('controller', fingerprint=controller_id.fingerprint,
                    public_identity=controller_id.get_public_identity(), granted_capabilities=['compute'])
    worker = PeerAnalysis(Database(tmp_path/'worker.db'), SimpleNamespace(get_node=lambda _: node),
                          worker_id, lambda: True, None, lambda *args: None)
    monkeypatch.setattr('backend.cluster.local_load.local_load_metrics', lambda: {
        'cpu_percent': 10, 'memory_percent': 10,
        'power': {'status': 'no_battery', 'plugged': None, 'battery_percent': None}})
    db = Database(tmp_path/'controller.db')
    tasks = TaskManager(TaskRepository(db)); leases = TaskLeaseManager(database=db)
    task = tasks.create('Analyse literal text', {'execution_target': 'remote', 'capability': 'compute',
        'assigned_knight': 'worker', 'tool': 'text.analyze@1.0.0', 'tool_parameters': {'text': 'hello world'}})
    leased = tasks.claim_remote_atomically(task['id'], 'worker', 'compute', leases)
    offer = {'task': leased, 'lease': leases.leases[task['id']].model_dump()}
    return worker, node, offer


def test_lost_response_reuses_durable_receipt_without_reverse_connection(offered, monkeypatch):
    worker, node, offer = offered
    receiver = AnalysisReturn(worker)
    first = receiver.receive('controller', offer)
    assert first['status'] == 'completed'
    from backend.runtime.execution import verify_request_result
    assert verify_request_result(offer['task'], first['output'], allow_local_model=False)['state'] == 'VERIFIED'
    monkeypatch.setattr('backend.runtime.execution.execute_request', lambda *args: pytest.fail('Duplicate execution'))
    # Lost HTTP response / worker restart: caller can obtain the stored payload.
    assert AnalysisReturn(worker).receive('controller', offer) == first
    node.granted_capabilities = []
    with pytest.raises(PermissionError):
        receiver.receive('controller', offer)


@pytest.mark.parametrize('change', ['expired', 'node', 'tool', 'capability', 'token', 'changed_text'])
def test_invalid_or_modified_offer_cannot_reuse_or_execute(offered, monkeypatch, change):
    worker, _, offer = offered
    receiver = AnalysisReturn(worker)
    receiver.receive('controller', offer)
    wrong = deepcopy(offer)
    if change == 'expired': wrong['lease']['expires_at'] = 1
    elif change == 'node': wrong['task']['assigned_knight'] = 'other'
    elif change == 'tool': wrong['task']['metadata']['tool'] = 'process.run@1.0.0'
    elif change == 'capability': wrong['lease']['capability_scope'] = 'process.execute'
    elif change == 'token': wrong['task']['fencing_token'] = 2
    else: wrong['task']['metadata']['tool_parameters']['text'] = 'Different work'
    monkeypatch.setattr('backend.runtime.execution.execute_request', lambda *a: pytest.fail('Unexpected execution'))
    with pytest.raises((ValueError, PermissionError)):
        receiver.receive('controller', wrong)


def test_worker_crash_holds_durable_execution_claim_instead_of_reexecuting(offered, monkeypatch):
    worker, _, offer = offered
    def interrupted(*a): raise SystemExit('Simulated process loss')
    monkeypatch.setattr('backend.runtime.execution.execute_request', interrupted)
    with pytest.raises(SystemExit):
        AnalysisReturn(worker).receive('controller', offer)
    monkeypatch.setattr('backend.runtime.execution.execute_request', lambda *a: pytest.fail('Duplicate execution'))
    with pytest.raises(PermissionError, match='unresolved'):
        AnalysisReturn(worker).receive('controller', offer)


@pytest.mark.parametrize('preleased', [False, True])
@pytest.mark.parametrize('fault', [None, 'revocation', 'stale_lease', 'signature'])
def test_signed_rpc_return_is_independently_accepted_without_worker_outbound_rpc(tmp_path, monkeypatch, preleased, fault):
    import backend.api as api
    import backend.storage.db as storage
    from backend.cluster import federation_api
    from backend.cluster.node_registry import node_registry
    controller_id, worker_id = KingdomIdentity('controller'), KingdomIdentity('worker')
    current_identity = [controller_id]
    db = Database(tmp_path/'controller.db')
    monkeypatch.setattr(storage.db, 'db_path', db.db_path)
    monkeypatch.setattr(api.KingdomIdentity, 'get_or_create', lambda: current_identity[0])
    nodes = {ident.node_id: NodeInfo(ident.node_id, fingerprint=ident.fingerprint,
        public_identity=ident.get_public_identity(), granted_capabilities=['compute'],
        connection_metadata={'native_analysis_return': True}) for ident in (controller_id, worker_id)}
    # Atomic result acceptance reads current capability grants from the same durable
    # authority used in production, not the test's in-memory NodeInfo projection.
    KnightRepository(db).save(nodes['worker'].to_dict())
    registry = SimpleNamespace(get_node=nodes.get)
    monkeypatch.setattr(node_registry, 'get_node', nodes.get)
    # This scenario tests signed RPC / native result recovery, not the SQLite
    # heartbeat transaction (covered separately by real-database regressions).
    # Mock only the atomic repository boundary, never skip the RPC verifier.
    def memory_heartbeat(node_id, *, now, health, load_metrics=None,
                         apprentice_inventory=None, native_analysis_return=None):
        node = nodes.get(node_id)
        if node is None:
            return None
        if node.node_state not in {'APPROVED', 'CONNECTED', 'DISCONNECTED', 'RECONNECTING'}:
            return {'accepted': False, 'node_state': node.node_state}
        previous = node.node_state
        node.last_heartbeat, node.health = now, health
        metadata = dict(node.connection_metadata or {})
        if load_metrics is not None:
            metadata['load_metrics'] = load_metrics
        if apprentice_inventory is not None:
            metadata['apprentice_inventory'] = {'received_at': now, 'report': apprentice_inventory}
        if native_analysis_return is not None:
            metadata['native_analysis_return'] = native_analysis_return
        node.connection_metadata = metadata
        node.node_state_val = 'CONNECTED'
        return {'accepted': True, 'previous_state': previous,
                'node_state': 'CONNECTED', 'transitioned': previous != 'CONNECTED'}

    monkeypatch.setattr(node_registry.repo, 'refresh_heartbeat', memory_heartbeat)
    monkeypatch.setattr('backend.cluster.local_load.local_load_metrics', lambda: {
        'cpu_percent': 10, 'memory_percent': 10,
        'power': {'status': 'no_battery', 'plugged': None, 'battery_percent': None}})
    native_worker = PeerAnalysis(Database(tmp_path/'worker.db'), registry, worker_id,
                                 lambda: True, None, lambda *a: None)
    monkeypatch.setattr(federation_api, 'configured_analysis_worker', lambda: native_worker)
    tasks = TaskManager(TaskRepository(db)); leases = TaskLeaseManager(database=db)
    from backend.runtime.engine import RuntimeEngine
    from backend.runtime.policy import ExecutionPolicy
    from backend.state import STATE
    engine = RuntimeEngine()
    engine.tasks = tasks
    engine.execution_policy = ExecutionPolicy(db)
    engine.execution_policy.set(5)
    monkeypatch.setitem(STATE, 'running', True)
    monkeypatch.setattr(api, 'engine', engine)
    monkeypatch.setattr(api, 'task_lease_manager', leases)
    monkeypatch.setattr(api.capability_authorizer, 'is_capability_granted',
                        lambda node, cap: cap in nodes[node].granted_capabilities)
    from backend.cluster.transport import RPCSecureTransport
    nodes['worker'].connection_metadata['native_analysis_return'] = False
    advertised = RPCSecureTransport(worker_id).create_signed_message('controller', 'heartbeat', {
        'node_id': 'worker', 'native_analysis_return': True,
        'load_metrics': {'cpu_percent': 10, 'memory_percent': 10}})
    assert api.handle_cluster_rpc(api.RPCMessageRequest.model_validate(advertised))['status'] == 'ok'
    assert nodes['worker'].connection_metadata['native_analysis_return'] is True
    task = tasks.create('Analyse exact literal', {'execution_target': 'remote', 'capability': 'compute',
        'actor': 'owner', 'assigned_knight': 'worker', 'tool': 'text.analyze@1.0.0', 'tool_parameters': {'text': 'hello world'}})
    if preleased:
        tasks.claim_remote_atomically(task['id'], 'worker', 'compute', leases)
    calls, lost = [], [True]

    async def exchange(peer, message):
        calls.append(message['msg_type'])
        assert peer == 'worker' and message['msg_type'] == 'native_analysis_execute'
        current_identity[0] = worker_id
        try:
            reply = api.handle_cluster_rpc(api.RPCMessageRequest.model_validate(message))
        finally:
            current_identity[0] = controller_id
        if lost[0]:
            lost[0] = False
            raise TimeoutError('Simulated lost response')
        return reply

    controller = PeerAnalysis(db, registry, controller_id, lambda: True, exchange, lambda *a: None)
    def accept(proof):
        if fault == 'revocation': nodes['worker'].granted_capabilities = []
        elif fault == 'stale_lease': leases.revoke_lease(task['id'])
        elif fault == 'signature': proof['signature'] = '00'*64
        return api.handle_cluster_rpc(api.RPCMessageRequest.model_validate(proof))
    with pytest.raises(TimeoutError):
        asyncio.run(dispatch_one(controller, 'worker', engine, leases, accept))
    assert tasks.get(task['id'])['status'] == 'leased'
    monkeypatch.setattr('backend.runtime.execution.execute_request', lambda *a: pytest.fail('Duplicate execution'))
    if fault:
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as rejected:
            asyncio.run(dispatch_one(controller, 'worker', engine, leases, accept))
        assert rejected.value.status_code == 403
        assert tasks.get(task['id'])['result'] is None
        assert tasks.get(task['id'])['status'] == 'leased'
        return
    assert asyncio.run(dispatch_one(controller, 'worker', engine, leases, accept)) == {
        'status': 'verified', 'task_id': task['id']}
    completed = tasks.get(task['id'])
    assert completed['status'] == 'completed'
    assert completed['result']['verification']['state'] == 'VERIFIED'
    assert completed['result']['executed_by'] == 'worker'
    assert calls == ['native_analysis_execute', 'native_analysis_execute']
    with pytest.raises(PermissionError):
        leases.validate_lease_execution(task['id'], 'worker', completed['fencing_token'])


def test_poll_and_controller_offer_share_one_execution_receipt(offered, monkeypatch):
    worker, _, offer = offered
    receipt = AnalysisReturn(worker).receive('controller', offer)
    monkeypatch.setattr('backend.runtime.execution.execute_request', lambda *a: pytest.fail('Duplicate execution'))

    async def exchange(peer, message):
        if message['msg_type'] == 'task_poll':
            return {'status': 'ok', 'tasks': [offer['task']], 'analysis_lease': offer['lease']}
        assert message['payload'] == receipt
        return {'completed': {'id': offer['task']['id'], 'status': 'completed',
            'result': {'executed_by': 'worker', 'verification': {'state': 'VERIFIED'}}}}

    worker.exchange = exchange
    assert asyncio.run(worker.tick('controller')) == {'status': 'verified', 'task_id': offer['task']['id']}
