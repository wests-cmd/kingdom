import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time

from fastapi import FastAPI
import httpx
import pytest

from backend.models.capacity import ModelCapacity
import backend.models.capacity as capacity_module

_ORIGINAL_VISIBLE_CGROUP_MEMORY = capacity_module.visible_cgroup_memory
from backend.models.profiles import ModelProfiles
from backend.models.service import ModelService
from backend.storage.db import Database


@contextmanager
def model_server(barrier=None, tool=False, fail=False):
    state = {'active': 0, 'peak': 0, 'bodies': [], 'paths': []}
    lock = threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            with lock:
                state['active'] += 1
                state['peak'] = max(state['peak'], state['active'])
                state['bodies'].append(body)
                state['paths'].append(self.path)
            try:
                if barrier: barrier.wait(timeout=3)
                time.sleep(.1)
                message = {'role': 'assistant', 'content': 'READY'}
                if tool:
                    message = {'role': 'assistant', 'content': None, 'tool_calls': [
                        {'id': 'test-call', 'type': 'function', 'function': {'name': 'get_status', 'arguments': '{}'}}]}
                payload = {'id': 'test-response', 'created': 1, 'model': body['model'], 'choices': [
                    {'index': 0, 'message': message, 'finish_reason': 'tool_calls' if tool else 'stop'}],
                    'usage': {'prompt_tokens': 3, 'completion_tokens': 1}}
                if self.path == '/api/generate': payload = {'response': 'READY'}
                if self.path == '/api/chat':
                    native = {'role': 'assistant', 'content': 'READY'}
                    if tool:
                        native = {'role': 'assistant', 'content': '', 'tool_calls': [
                            {'id': 'test-call', 'function': {'name': 'get_status', 'arguments': {}}}]}
                    payload = {'model': body['model'], 'message': native, 'done': True, 'done_reason': 'stop',
                               'prompt_eval_count': 3, 'eval_count': 1}
                data = json.dumps(payload).encode()
                self.send_response(503 if fail else 200)
                self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(data)))
                self.end_headers(); self.wfile.write(data)
            finally:
                with lock: state['active'] -= 1
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try: yield 'http://127.0.0.1:' + str(server.server_port), state
    finally: server.shutdown(); server.server_close(); thread.join()


@pytest.fixture
def profiles(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    database = Database(tmp_path / 'models.db')
    monkeypatch.setattr('backend.storage.db.db', database)
    monkeypatch.setattr('backend.models.capacity.capacity', ModelCapacity())
    # HTTP fixtures do not load a model; keep their host and cgroup metrics deterministic.
    memory_snapshot(monkeypatch)
    monkeypatch.setattr('backend.models.capacity.visible_cgroup_memory', lambda: None)
    # These HTTP fixtures exercise capacity and request paths, not discovery.
    # Their availability is deterministic; discovery behavior is tested separately.
    async def available(_profile):
        return {'available': True, 'retryable': False}
    monkeypatch.setattr('backend.models.selection.availability', available, raising=False)
    return ModelProfiles(database)


def save(profiles, name, endpoint, **kwargs):
    return profiles.save(name, {'provider': 'ollama', 'endpoint': endpoint, 'model': name,
                               'variant': 'standard', 'pool_group': 'chat', 'max_parallel': 1, **kwargs})


def memory_snapshot(monkeypatch, total=4*2**30, available=2*2**30, swap_total=2**30, swap_used=0):
    import psutil
    from types import SimpleNamespace
    monkeypatch.setattr(psutil, 'virtual_memory', lambda: SimpleNamespace(total=total, available=available))
    monkeypatch.setattr(psutil, 'swap_memory', lambda: SimpleNamespace(total=swap_total, used=swap_used))


@pytest.mark.asyncio
@pytest.mark.parametrize('method', ['chat', 'generate'])
@pytest.mark.parametrize('snapshot,code', [
    ({'available': 750*2**20, 'swap_used': 2**30}, 'model_resource_pressure'),
    ({'total': 32*2**30, 'available': 4*2**30}, 'model_resource_pressure'),
    ({'total': 5*2**30, 'available': 1100*2**20, 'swap_used': 2**30}, 'model_resource_pressure'),
    ({'available': -1}, 'model_resource_unavailable'),
    ({'available': float('nan')}, 'model_resource_unavailable'),
    ({'swap_used': 2**31}, 'model_resource_unavailable'),
])
async def test_local_memory_admission_blocks_post_and_releases_slot(profiles, monkeypatch, method, snapshot, code):
    from backend.models.capacity import capacity
    from backend.runtime.agent_activity import AgentRejection
    memory_snapshot(monkeypatch, **snapshot)
    with model_server() as (endpoint, state):
        save(profiles, 'local', endpoint)
        service = ModelService()
        async def request():
            if method == 'chat':
                return await service.chat('local', {'messages': [{'role': 'user', 'content': 'Hello'}]})
            return await service.generate('Hello', profile='local')
        with pytest.raises(AgentRejection) as failure:
            await request()
        assert failure.value.code == code
        assert state['bodies'] == [] and service.usage['requests'] == 0
        assert capacity.status(profiles.list())[0]['active'] == 0
        # A later explicit attempt can proceed after actual headroom recovers.
        memory_snapshot(monkeypatch)
        await request()
        assert len(state['bodies']) == 1 and capacity.status(profiles.list())[0]['active'] == 0


@pytest.mark.asyncio
async def test_unavailable_local_memory_measurement_fails_closed(profiles, monkeypatch):
    import psutil
    from backend.runtime.agent_activity import AgentRejection
    def unavailable():
        raise OSError('private-measurement-details')
    monkeypatch.setattr(psutil, 'virtual_memory', unavailable)
    with model_server() as (endpoint, state):
        save(profiles, 'local', endpoint)
        with pytest.raises(AgentRejection) as failure:
            await ModelService().chat('local', {'messages': [{'role': 'user', 'content': 'Hello'}]})
        assert failure.value.code == 'model_resource_unavailable'
        assert 'private-measurement-details' not in str(failure.value)
        assert state['bodies'] == []


@pytest.mark.asyncio
@pytest.mark.parametrize('measurement', ['virtual_memory', 'swap_memory'])
async def test_access_denied_local_memory_measurement_fails_closed(profiles, monkeypatch, measurement):
    import psutil
    from backend.models.capacity import capacity
    from backend.runtime.agent_activity import AgentRejection

    def denied():
        raise psutil.AccessDenied(pid=123)

    monkeypatch.setattr(psutil, measurement, denied)
    with model_server() as (endpoint, state):
        save(profiles, 'local', endpoint)
        service = ModelService()
        with pytest.raises(AgentRejection) as failure:
            await service.chat('local', {'messages': [{'role': 'user', 'content': 'Hello'}]})
        assert failure.value.code == 'model_resource_unavailable'
        assert 'AccessDenied' not in str(failure.value)
        assert state['bodies'] == []
        assert service.usage['requests'] == 0
        assert capacity.status(profiles.list())[0]['active'] == 0


@pytest.mark.asyncio
async def test_resource_pressure_never_silently_selects_another_pool_profile(profiles, monkeypatch):
    from backend.models.capacity import capacity
    from backend.runtime.agent_activity import AgentRejection
    memory_snapshot(monkeypatch, available=750*2**20)
    with model_server() as (endpoint, state):
        save(profiles, 'a-local', endpoint, hosting='local')
        save(profiles, 'z-relay', endpoint, hosting='cloud')
        with pytest.raises(AgentRejection) as failure:
            await ModelService().chat('pool:chat', {'messages': [{'role': 'user', 'content': 'Hello'}]})
        assert failure.value.code == 'model_resource_pressure'
        assert state['bodies'] == []
        assert all(row['active'] == 0 for row in capacity.status(profiles.list()))


@pytest.mark.asyncio
@pytest.mark.parametrize('available,admitted', [(2**30-1,False), (2**30,True)])
async def test_local_headroom_minimum_boundary(profiles, monkeypatch, available, admitted):
    from backend.runtime.agent_activity import AgentRejection
    memory_snapshot(monkeypatch, available=available)
    with model_server() as (endpoint, state):
        save(profiles, 'local', endpoint)
        if admitted:
            await ModelService().chat('local', {'messages': [{'role': 'user', 'content': 'Hello'}]})
        else:
            with pytest.raises(AgentRejection):
                await ModelService().chat('local', {'messages': [{'role': 'user', 'content': 'Hello'}]})
        assert len(state['bodies']) == int(admitted)


@pytest.mark.asyncio
async def test_local_profile_memory_rejection_is_durable_and_request_cannot_override_hosting(profiles, monkeypatch):
    from types import SimpleNamespace
    from backend.runtime.agent_activity import AgentRejection
    from backend.runtime.request_service import RequestService
    memory_snapshot(monkeypatch, available=750*2**20, swap_used=2**30)
    with model_server() as (endpoint, state):
        save(profiles, 'local', endpoint, provider='openai_compatible', hosting='local')
        models = ModelService()
        # Caller-supplied chat data cannot replace the owner-configured hosting.
        with pytest.raises(AgentRejection):
            await models.chat('local', {'messages': [{'role': 'user', 'content': 'Hello'}], 'hosting': 'cloud'})
        engine, agents = SimpleNamespace(), SimpleNamespace()
        service = RequestService(profiles.db, engine, models, agents)
        saved = service.create({'idempotency_key':'memory', 'session_scope':'chat', 'project_scope':'projects/a',
            'prompt':'Hello', 'mode':'quick', 'model_profile':'local', 'allow_process':False})
        with pytest.raises(AgentRejection):
            await service.run(saved['id'])
        failed = RequestService(profiles.db, engine, models, agents).get(saved['id'])
        assert failed['status'] == 'failed' and failed['error_code'] == 'model_resource_pressure'
        assert 'No inference request was sent' in failed['error']
        assert await service.run(saved['id']) == failed
        assert state['bodies'] == []


@pytest.mark.asyncio
@pytest.mark.parametrize('provider,hosting', [('ollama','cloud'), ('openai_compatible','cloud'), ('openai_compatible','auto')])
async def test_loopback_relay_keeps_existing_hosting_classification(profiles, monkeypatch, provider, hosting):
    import psutil
    def must_not_measure():
        raise AssertionError('Controller RAM is not remote model host evidence')
    monkeypatch.setattr(psutil, 'virtual_memory', must_not_measure)
    with model_server() as (endpoint, state):
        save(profiles, 'relay', endpoint, provider=provider, hosting=hosting)
        await ModelService().chat('relay', {'messages': [{'role': 'user', 'content': 'Hello'}]})
        assert len(state['bodies']) == 1


@pytest.mark.asyncio
async def test_nonloopback_model_never_uses_controller_ram_for_remote_admission(profiles, monkeypatch):
    import psutil
    def must_not_measure():
        raise AssertionError('Controller RAM is not remote model host evidence')
    monkeypatch.setattr(psutil, 'virtual_memory', must_not_measure)
    calls = []
    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={'choices':[{'message':{'content':'READY'}}]})
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs))
    save(profiles, 'remote', 'https://knight.example.invalid', provider='openai_compatible', hosting='local')
    result = await ModelService().chat('remote', {'messages': [{'role': 'user', 'content': 'Hello'}]})
    assert result['choices'][0]['message']['content'] == 'READY'
    assert calls == ['https://knight.example.invalid/chat/completions']


@pytest.mark.asyncio
@pytest.mark.parametrize('provider', ['ollama', 'openai_compatible'])
async def test_generate_returns_selected_profile_identity_for_both_transports(profiles, provider):
    # Profile IDs and upstream model names are separate identities. Exercise
    # the actual HTTP return path, not a mocked _generate_connection result.
    with model_server() as (endpoint, state):
        save(profiles, 'selected-computer', endpoint, provider=provider, model='upstream-model')
        service = ModelService()
        result = await service.generate('Answer this bounded request.', profile='selected-computer')
        assert result['profile'] == 'selected-computer'
        assert result['model'] == 'upstream-model'
        assert result['provider'] == provider
        assert result['text'] == 'READY'
        assert 'text' not in result['context']
        assert state['bodies'][0]['model'] == 'upstream-model'
        assert service.usage['requests'] == 1
        if provider == 'openai_compatible':
            assert result['usage'] == {'prompt_tokens': 3, 'completion_tokens': 1}
            assert service.usage['prompt_tokens'] == 3


@pytest.mark.asyncio
async def test_two_computers_run_chats_at_the_same_time(profiles):
    barrier = threading.Barrier(2)
    with model_server(barrier) as (first, a), model_server(barrier) as (second, b):
        save(profiles, 'local', first); save(profiles, 'laptop3', second)
        request = {'messages': [{'role': 'user', 'content': 'Hello'}]}
        results = await asyncio.gather(ModelService().chat('pool:chat', request), ModelService().chat('pool:chat', request))
        assert {r['kingdom_profile'] for r in results} == {'local', 'laptop3'}
        assert a['peak'] == b['peak'] == 1


@pytest.mark.asyncio
async def test_same_computer_serializes_across_service_instances(profiles):
    with model_server() as (endpoint, state):
        save(profiles, 'first', endpoint); save(profiles, 'alias', endpoint)
        await asyncio.gather(ModelService().generate('one', profile='first'), ModelService().generate('two', profile='alias'))
        assert state['peak'] == 1
        assert len(state['bodies']) == 2
        assert 'options' not in state['bodies'][0]  # Existing profiles keep their provider's runtime settings.


@pytest.mark.asyncio
async def test_explicit_computer_budgets_and_client_output_caps(profiles):
    with model_server() as (endpoint, state):
        save(profiles, 'small', endpoint, num_ctx=1024, max_output_tokens=32)
        await ModelService().generate('one', profile='small')
        assert state['bodies'][0]['options'] == {'num_ctx':1024,'num_predict':32}
        await ModelService().chat('small', {'messages':[{'role':'user','content':'hello'}], 'max_completion_tokens':100000})
        assert state['paths'][1] == '/api/chat'
        assert state['bodies'][1]['options'] == {'num_predict': 32, 'num_ctx': 1024}


@pytest.mark.asyncio
async def test_failed_request_releases_capacity(profiles):
    with model_server(fail=True) as (endpoint, state):
        save(profiles, 'broken', endpoint)
        with pytest.raises(httpx.HTTPStatusError): await ModelService().generate('one', profile='broken')
        with pytest.raises(httpx.HTTPStatusError): await ModelService().generate('two', profile='broken')
        assert len(state['bodies']) == 2
        assert state['peak'] == 1


@pytest.mark.asyncio
async def test_cancelled_request_and_queue_timeout_release_slots():
    slots = ModelCapacity()
    profile = {'id': 'one', 'endpoint': 'http://127.0.0.1:1', 'max_parallel': 1}
    started = asyncio.Event()
    async def held():
        async with slots.acquire([profile]):
            started.set(); await asyncio.sleep(20)
    task = asyncio.create_task(held()); await started.wait()
    with pytest.raises(TimeoutError):
        async with slots.acquire([profile], wait_seconds=.05): pass
    task.cancel()
    with pytest.raises(asyncio.CancelledError): await task
    async with slots.acquire([profile], wait_seconds=.05): pass
    assert slots.status([profile])[0]['active'] == 0


@pytest.mark.asyncio
async def test_different_ports_on_same_computer_share_capacity():
    slots = ModelCapacity()
    first = {'id':'a','computer_id':'laptop3','endpoint':'https://one:1','max_parallel':4}
    second = {'id':'b','computer_id':'laptop3','endpoint':'https://one:2','max_parallel':1}
    configured = [first, second]
    async with slots.acquire([first],server_profiles=configured):
        with pytest.raises(TimeoutError):
            async with slots.acquire([second],wait_seconds=.05,server_profiles=configured): pass
        assert slots.status(configured)[0]['max_parallel'] == 1


@pytest.mark.asyncio
async def test_tool_calls_survive_authenticated_chat_sse(profiles):
    from backend.runtime.workspace_api import router
    from backend.security.http_auth import owner_auth
    app = FastAPI(); app.include_router(router)
    with model_server(tool=True) as (endpoint, state):
        save(profiles, 'laptop3', endpoint)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            body = {'messages': [{'role': 'user', 'content': 'get status'}], 'stream': True,
                    'tools': [{'type': 'function', 'function': {'name': 'get_status', 'parameters': {'type': 'object', 'properties': {}}}}]}
            assert (await client.post('/workspace/model-chat/laptop3/chat/completions', json=body)).status_code in {401, 403}
            response = await client.post('/workspace/model-chat/laptop3/chat/completions', json=body,
                                         headers={'Authorization': 'Bearer ' + owner_auth.token})
            assert response.status_code == 200
            chunks = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: {')]
            call = chunks[0]['choices'][0]['delta']['tool_calls'][0]
            assert call['function']['name'] == 'get_status' and call['index'] == 0
            assert response.headers['x-kingdom-model-profile'] == 'laptop3'
            assert state['bodies'][0]['tools'] == body['tools']


@pytest.mark.asyncio
async def test_pool_excludes_text_only_models_for_images(profiles):
    with model_server() as (endpoint, state):
        save(profiles, 'text', endpoint)
        with pytest.raises(ValueError): await ModelService().chat('pool:chat', {'messages': [
            {'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AA=='}}]}]})
        assert not state['bodies']


@pytest.mark.parametrize('config', [{'max_parallel': 0}, {'timeout_seconds': 5000}, {'pool_group': '../escape'}, {'num_ctx': -1}])
def test_invalid_computer_configuration_rejected(profiles, config):
    with pytest.raises(ValueError): save(profiles, 'invalid', 'http://127.0.0.1:1', **config)


def test_certificate_validation_cannot_be_disabled(profiles):
    import ssl
    from backend.models.profiles import model_tls_context

    context = model_tls_context({})
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert context.keylog_filename is None
    with pytest.raises(ValueError): save(profiles, 'badcert', 'https://example.com', ca_certificate='not a certificate')
    with pytest.raises(ValueError): save(profiles, 'wrongtransport', 'http://127.0.0.1:1', ca_certificate='not a certificate')


@pytest.mark.asyncio
async def test_native_backend_rejects_unauthenticated_clients_and_hides_invalid_input():
    from backend.main import app
    from backend.security.http_auth import owner_auth
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        assert (await client.get('/workspace/model-profiles')).status_code == 401
        response = await client.post('/workspace/model-chat/one/chat/completions', json={'messages':'synthetic-private-input'},
                                     headers={'Authorization':'Bearer '+owner_auth.token})
        assert response.status_code == 422
        assert 'synthetic-private-input' not in response.text


@pytest.mark.asyncio
async def test_legacy_loopback_ollama_generate_uses_shared_headroom_guard(profiles, monkeypatch):
    from backend.runtime.agent_activity import AgentRejection
    service = ModelService()
    service.ollama.base_url = 'http://localhost:11434'
    calls = []
    async def fake_generate(model, prompt, stream=False):
        calls.append((model, prompt))
        return {'response': 'READY', 'prompt_eval_count': 1, 'eval_count': 1}
    monkeypatch.setattr(service.ollama, 'generate', fake_generate)
    memory_snapshot(monkeypatch, available=750*2**20, swap_used=2**30)
    with pytest.raises(AgentRejection) as failure:
        await service.generate('hello', model='tiny', provider='ollama')
    assert failure.value.code == 'model_resource_pressure'
    assert calls == []
    memory_snapshot(monkeypatch)
    result = await service.generate('hello', model='tiny', provider='ollama')
    assert result['text'] == 'READY' and calls == [('tiny', 'hello')]


@pytest.mark.asyncio
async def test_legacy_remote_ollama_generate_does_not_use_controller_memory(profiles, monkeypatch):
    import psutil
    service = ModelService()
    service.ollama.base_url = 'https://192.0.2.10:11434'
    def must_not_measure():
        raise AssertionError('Controller RAM is not remote Ollama host evidence')
    monkeypatch.setattr(psutil, 'virtual_memory', must_not_measure)
    async def fake_generate(model, prompt, stream=False):
        return {'response': 'READY', 'prompt_eval_count': 1, 'eval_count': 1}
    monkeypatch.setattr(service.ollama, 'generate', fake_generate)
    result = await service.generate('hello', model='tiny', provider='ollama')
    assert result['text'] == 'READY'


@pytest.mark.asyncio
async def test_legacy_ollama_stream_route_rejects_pressure_before_sse_headers(profiles, monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from backend import api as api_module
    service = ModelService()
    service.ollama.base_url = 'http://127.0.0.1:11434'
    calls = []
    async def fake_stream(model, prompt):
        calls.append((model, prompt))
        yield 'READY'
    monkeypatch.setattr(service.ollama, 'stream', fake_stream)
    monkeypatch.setattr(api_module, 'engine', SimpleNamespace(models=service))
    memory_snapshot(monkeypatch, available=750*2**20, swap_used=2**30)
    with pytest.raises(HTTPException) as failure:
        await api_module.stream(api_module.ModelRequest(prompt='hello', model='tiny', provider='ollama'))
    assert failure.value.status_code == 503
    assert calls == []


@pytest.mark.asyncio
async def test_legacy_remote_ollama_stream_route_does_not_measure_controller_memory(profiles, monkeypatch):
    import psutil
    from types import SimpleNamespace
    from backend import api as api_module
    service = ModelService()
    service.ollama.base_url = 'https://192.0.2.10:11434'
    def must_not_measure():
        raise AssertionError('Controller RAM is not remote Ollama host evidence')
    monkeypatch.setattr(psutil, 'virtual_memory', must_not_measure)
    monkeypatch.setattr(api_module, 'engine', SimpleNamespace(models=service))
    response = await api_module.stream(api_module.ModelRequest(prompt='hello', model='tiny', provider='ollama'))
    assert response.media_type == 'text/event-stream'
    if response.background:
        await response.background()



def set_cgroup_v2(monkeypatch, tmp_path, limit, usage=None):
    from backend.models.capacity import CGROUP_V1_MEMORY_ROOT, CGROUP_ROOT
    root = tmp_path / 'cgroup-v2'
    root.mkdir()
    (root / 'memory.max').write_text(str(limit), encoding='ascii')
    if usage is not None:
        (root / 'memory.current').write_text(str(usage), encoding='ascii')
    monkeypatch.setattr('backend.models.capacity.CGROUP_ROOT', root)
    monkeypatch.setattr('backend.models.capacity.CGROUP_V1_MEMORY_ROOT', tmp_path / 'missing-v1')
    monkeypatch.setattr('backend.models.capacity.visible_cgroup_memory', _ORIGINAL_VISIBLE_CGROUP_MEMORY)
    return root


def test_cgroup_v2_caps_host_total_and_available_memory(tmp_path, monkeypatch):
    from backend.models.capacity import memory_snapshot as collect_memory_snapshot
    memory_snapshot(monkeypatch, total=8 * 2**30, available=7 * 2**30)
    set_cgroup_v2(monkeypatch, tmp_path, 1 * 2**30, 768 * 2**20)
    total, available, _, _ = collect_memory_snapshot()
    assert total == 1 * 2**30
    assert available == 256 * 2**20


@pytest.mark.asyncio
async def test_finite_cgroup_v2_pressure_blocks_local_request_before_post(profiles, monkeypatch, tmp_path):
    from backend.runtime.agent_activity import AgentRejection
    memory_snapshot(monkeypatch, total=8 * 2**30, available=7 * 2**30)
    set_cgroup_v2(monkeypatch, tmp_path, 1 * 2**30, 768 * 2**20)
    with model_server() as (endpoint, state):
        save(profiles, 'local', endpoint)
        with pytest.raises(AgentRejection) as failure:
            await ModelService().chat('local', {'messages': [{'role': 'user', 'content': 'Hello'}]})
        assert failure.value.code == 'model_resource_pressure'
        assert state['bodies'] == []


@pytest.mark.asyncio
async def test_finite_cgroup_v2_without_usage_fails_closed(profiles, monkeypatch, tmp_path):
    from backend.runtime.agent_activity import AgentRejection
    memory_snapshot(monkeypatch, total=8 * 2**30, available=7 * 2**30)
    set_cgroup_v2(monkeypatch, tmp_path, 1 * 2**30)
    with model_server() as (endpoint, state):
        save(profiles, 'local', endpoint)
        with pytest.raises(AgentRejection) as failure:
            await ModelService().chat('local', {'messages': [{'role': 'user', 'content': 'Hello'}]})
        assert failure.value.code == 'model_resource_unavailable'
        assert state['bodies'] == []


def test_cgroup_v2_unlimited_falls_back_to_fresh_host_snapshot(tmp_path, monkeypatch):
    from backend.models.capacity import memory_snapshot as collect_memory_snapshot
    memory_snapshot(monkeypatch, total=4 * 2**30, available=2 * 2**30)
    set_cgroup_v2(monkeypatch, tmp_path, 'max')
    total, available, _, _ = collect_memory_snapshot()
    assert total == 4 * 2**30 and available == 2 * 2**30


def test_malformed_finite_cgroup_memory_fails_closed(tmp_path, monkeypatch):
    from backend.models.capacity import memory_snapshot as collect_memory_snapshot
    memory_snapshot(monkeypatch)
    set_cgroup_v2(monkeypatch, tmp_path, 'NaN', 0)
    with pytest.raises(ValueError, match='cgroup'):
        collect_memory_snapshot()


def test_cgroup_v1_finite_limit_caps_host_memory(tmp_path, monkeypatch):
    from backend.models.capacity import memory_snapshot as collect_memory_snapshot
    memory_snapshot(monkeypatch, total=8 * 2**30, available=7 * 2**30)
    root = tmp_path / 'cgroup-v1'
    root.mkdir()
    (root / 'memory.limit_in_bytes').write_text(str(1 * 2**30), encoding='ascii')
    (root / 'memory.usage_in_bytes').write_text(str(768 * 2**20), encoding='ascii')
    monkeypatch.setattr('backend.models.capacity.CGROUP_ROOT', tmp_path / 'missing-v2')
    monkeypatch.setattr('backend.models.capacity.CGROUP_V1_MEMORY_ROOT', root)
    monkeypatch.setattr('backend.models.capacity.visible_cgroup_memory', _ORIGINAL_VISIBLE_CGROUP_MEMORY)
    total, available, _, _ = collect_memory_snapshot()
    assert total == 1 * 2**30 and available == 256 * 2**20

@pytest.mark.parametrize('endpoint', [
    'http://localhost:11434',
    'http://localhost.:11434',
    'http://127.0.0.2:11434',
    'http://[::1]:11434',
    'http://[::ffff:127.0.0.1]:11434',
])
def test_loopback_endpoint_normalization(endpoint):
    from backend.models.planner_routing import is_loopback_endpoint, hosting
    assert is_loopback_endpoint(endpoint)
    assert hosting({'provider': 'ollama', 'endpoint': endpoint}) == 'local'


@pytest.mark.parametrize('endpoint', [
    'http://localhost.example.invalid:11434',
    'http://127.0.0.1.example.invalid:11434',
    'https://model.example.invalid',
])
def test_non_loopback_names_are_not_resolved_as_local(endpoint):
    from backend.models.planner_routing import is_loopback_endpoint
    assert not is_loopback_endpoint(endpoint)


@pytest.mark.parametrize('endpoint', [
    'http://localhost.:11434',
    'http://127.0.0.2:11434',
    'http://[::ffff:127.0.0.1]:11434',
])
def test_local_pressure_guard_covers_normalized_loopback_literals(monkeypatch, endpoint):
    from backend.models.capacity import require_local_headroom
    from backend.runtime.agent_activity import AgentRejection
    memory_snapshot(monkeypatch, available=750*2**20, swap_used=2**30)
    with pytest.raises(AgentRejection) as failure:
        require_local_headroom({'provider': 'ollama', 'endpoint': endpoint, 'hosting': 'local'})
    assert failure.value.code == 'model_resource_pressure'



def test_memory_snapshot_reads_fresh_measurements(monkeypatch):
    import psutil
    from types import SimpleNamespace
    from backend.models import capacity as module
    snapshots = iter([2*2**30, 512*2**20])
    monkeypatch.setattr(module, 'visible_cgroup_memory', lambda: None)
    monkeypatch.setattr(psutil, 'virtual_memory',
                        lambda: SimpleNamespace(total=4*2**30, available=next(snapshots)))
    monkeypatch.setattr(psutil, 'swap_memory',
                        lambda: SimpleNamespace(total=2**30, used=0))
    first = module.memory_snapshot(psutil)
    second = module.memory_snapshot(psutil)
    assert first[1] == 2*2**30 and second[1] == 512*2**20


@pytest.mark.asyncio
async def test_same_endpoint_shares_capacity_across_different_computer_labels():
    slots = ModelCapacity()
    first = {'id': 'a', 'computer_id': 'laptop1', 'endpoint': 'https://model.example:11434', 'max_parallel': 4}
    second = {'id': 'b', 'computer_id': 'laptop2', 'endpoint': 'https://model.example:11434', 'max_parallel': 1}
    configured = [first, second]

    async with slots.acquire([first], server_profiles=configured):
        with pytest.raises(TimeoutError):
            async with slots.acquire([second], wait_seconds=.05, server_profiles=configured):
                pass
        rows = slots.status(configured)
        assert all(row['active'] == 1 for row in rows)
        assert all(row['max_parallel'] == 1 for row in rows)


@pytest.mark.asyncio
async def test_capacity_normalizes_localhost_and_ipv4_loopback_aliases():
    slots = ModelCapacity()
    local_name = {'id': 'local-name', 'endpoint': 'http://localhost:11434', 'max_parallel': 1}
    local_ip = {'id': 'local-ip', 'endpoint': 'http://127.0.0.1:11434', 'max_parallel': 1}
    configured = [local_name, local_ip]

    async with slots.acquire([local_name], server_profiles=configured):
        with pytest.raises(TimeoutError):
            async with slots.acquire([local_ip], wait_seconds=.05, server_profiles=configured):
                pass


@pytest.mark.asyncio
async def test_capacity_normalizes_hostname_case_and_default_port_aliases():
    slots = ModelCapacity()
    first = {'id': 'a', 'computer_id': 'worker-a',
             'endpoint': 'https://MODEL.EXAMPLE:443/v1/', 'max_parallel': 1}
    second = {'id': 'b', 'computer_id': 'worker-b',
              'endpoint': 'https://model.example/v1', 'max_parallel': 1}
    configured = [first, second]

    async with slots.acquire([first], server_profiles=configured):
        with pytest.raises(TimeoutError):
            async with slots.acquire([second], wait_seconds=.05, server_profiles=configured):
                pass


@pytest.mark.asyncio
async def test_capacity_normalizes_idna_and_trailing_dns_dot_aliases():
    slots = ModelCapacity()
    first = {'id': 'a', 'computer_id': 'worker-a',
             'endpoint': 'https://BÜCHER.example.:443/v1', 'max_parallel': 1}
    second = {'id': 'b', 'computer_id': 'worker-b',
              'endpoint': 'https://xn--bcher-kva.example/v1', 'max_parallel': 1}
    configured = [first, second]

    async with slots.acquire([first], server_profiles=configured):
        with pytest.raises(TimeoutError):
            async with slots.acquire([second], wait_seconds=.05, server_profiles=configured):
                pass


@pytest.mark.asyncio
async def test_capacity_normalizes_ipv6_literal_compression():
    slots = ModelCapacity()
    first = {'id': 'a', 'computer_id': 'worker-a',
             'endpoint': 'https://[2001:0db8:0:0:0:0:0:1]:443/v1', 'max_parallel': 1}
    second = {'id': 'b', 'computer_id': 'worker-b',
              'endpoint': 'https://[2001:db8::1]/v1', 'max_parallel': 1}
    configured = [first, second]

    async with slots.acquire([first], server_profiles=configured):
        with pytest.raises(TimeoutError):
            async with slots.acquire([second], wait_seconds=.05, server_profiles=configured):
                pass

@pytest.mark.asyncio
async def test_capacity_keeps_distinct_non_default_ports_separate():
    slots = ModelCapacity()
    first = {'id': 'a', 'computer_id': 'worker-a',
             'endpoint': 'https://model.example:8443/v1', 'max_parallel': 1}
    second = {'id': 'b', 'computer_id': 'worker-b',
              'endpoint': 'https://model.example:9443/v1', 'max_parallel': 1}
    configured = [first, second]

    async with slots.acquire([first], server_profiles=configured):
        async with slots.acquire([second], wait_seconds=.05, server_profiles=configured):
            assert len(slots.status(configured)) == 2

@pytest.mark.asyncio
async def test_legacy_ollama_alias_inherits_saved_computer_capacity_group(profiles, monkeypatch):
    endpoint = 'https://model.example:443/v1'
    save(profiles, 'legacy', 'https://MODEL.EXAMPLE/v1/', computer_id='worker-a',
         max_parallel=1, hosting='cloud')
    save(profiles, 'other', 'https://other.example/v1', computer_id='worker-a',
         max_parallel=1, hosting='cloud')
    legacy_service, profile_service = ModelService(), ModelService()
    legacy_service.ollama.base_url = endpoint
    legacy_started = asyncio.Event()
    release_legacy = asyncio.Event()
    profile_started = asyncio.Event()

    async def held_legacy(model, prompt, stream=False):
        legacy_started.set()
        await release_legacy.wait()
        return {'response': 'READY', 'prompt_eval_count': 1, 'eval_count': 1}

    async def profile_connection(prompt, profile, images):
        profile_started.set()
        return {'text': 'READY', 'usage': {}, 'profile': profile['id']}

    monkeypatch.setattr(legacy_service.ollama, 'generate', held_legacy)
    monkeypatch.setattr(profile_service, '_generate_connection', profile_connection)
    legacy = asyncio.create_task(legacy_service.generate('legacy', model='tiny', provider='ollama'))
    await legacy_started.wait()

    profile_started_signal = asyncio.Event()
    async def run_profile():
        profile_started_signal.set()
        return await profile_service.generate('profile', profile='other')

    profile = asyncio.create_task(run_profile())
    await profile_started_signal.wait()
    assert not profile_started.is_set()

    release_legacy.set()
    assert (await legacy)['text'] == 'READY'
    assert (await profile)['text'] == 'READY'
    assert profile_started.is_set()

@pytest.mark.asyncio
async def test_legacy_generate_and_stream_share_endpoint_capacity_across_service_instances(profiles, monkeypatch):
    endpoint = 'http://127.0.0.1:11434'
    save(profiles, 'worker-a', endpoint, computer_id='worker-a', max_parallel=1)
    save(profiles, 'worker-b', endpoint, computer_id='worker-b', max_parallel=1)
    first_service, second_service = ModelService(), ModelService()
    first_service.ollama.base_url = endpoint
    second_service.ollama.base_url = endpoint

    generate_started = asyncio.Event()
    release_generate = asyncio.Event()
    stream_started = asyncio.Event()
    stream_closed = asyncio.Event()

    async def held_generate(model, prompt, stream=False):
        generate_started.set()
        await release_generate.wait()
        return {'response': 'READY', 'prompt_eval_count': 1, 'eval_count': 1}

    async def held_stream(model, prompt):
        stream_started.set()
        try:
            yield 'READY'
        finally:
            stream_closed.set()

    monkeypatch.setattr(first_service.ollama, 'generate', held_generate)
    monkeypatch.setattr(second_service.ollama, 'stream', held_stream)
    first = asyncio.create_task(first_service.generate('first', model='tiny', provider='ollama'))
    await generate_started.wait()

    second_started = asyncio.Event()

    async def consume_second():
        second_started.set()
        return [token async for token in second_service.stream('second', model='tiny', provider='ollama')]

    second = asyncio.create_task(consume_second())
    await second_started.wait()
    assert not stream_started.is_set()

    release_generate.set()
    assert (await first)['text'] == 'READY'
    assert await second == ['READY']
    assert stream_started.is_set() and stream_closed.is_set()
    assert all(row['active'] == 0 for row in capacity_module.capacity.status(profiles.list()))


@pytest.mark.asyncio
async def test_legacy_generate_shares_capacity_with_configured_profile_generation(profiles, monkeypatch):
    endpoint = 'http://127.0.0.1:11434'
    save(profiles, 'configured', endpoint, computer_id='worker-a', max_parallel=1)
    legacy_service, profile_service = ModelService(), ModelService()
    legacy_service.ollama.base_url = endpoint
    legacy_started = asyncio.Event()
    release_legacy = asyncio.Event()
    profile_started = asyncio.Event()

    async def held_legacy_generate(model, prompt, stream=False):
        legacy_started.set()
        await release_legacy.wait()
        return {'response': 'READY', 'prompt_eval_count': 1, 'eval_count': 1}

    async def profile_connection(prompt, profile, images):
        profile_started.set()
        return {'text': 'READY', 'usage': {}, 'profile': profile['id']}

    monkeypatch.setattr(legacy_service.ollama, 'generate', held_legacy_generate)
    monkeypatch.setattr(profile_service, '_generate_connection', profile_connection)
    legacy = asyncio.create_task(legacy_service.generate('legacy', model='tiny', provider='ollama'))
    await legacy_started.wait()
    configured_started = asyncio.Event()

    async def run_configured():
        configured_started.set()
        return await profile_service.generate('profile', profile='configured')

    configured = asyncio.create_task(run_configured())
    await configured_started.wait()
    assert not profile_started.is_set()

    release_legacy.set()
    assert (await legacy)['text'] == 'READY'
    assert (await configured)['text'] == 'READY'
    assert profile_started.is_set()
    assert all(row['active'] == 0 for row in capacity_module.capacity.status(profiles.list()))


@pytest.mark.asyncio
async def test_legacy_ollama_capacity_rejects_profile_change_while_waiting(profiles, monkeypatch):
    endpoint = 'https://model.example:443/v1'
    profile_endpoint = 'https://MODEL.EXAMPLE/v1/'
    save(profiles, 'configured', profile_endpoint, computer_id='worker-a', max_parallel=1, hosting='cloud')
    first_service, second_service = ModelService(), ModelService()
    first_service.ollama.base_url = endpoint
    second_service.ollama.base_url = endpoint
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    second_calls = []

    async def held_first(model, prompt, stream=False):
        first_started.set()
        await release_first.wait()
        return {'response': 'READY', 'prompt_eval_count': 1, 'eval_count': 1}

    async def forbidden_second(model, prompt, stream=False):
        second_calls.append((model, prompt))
        return {'response': 'SHOULD_NOT_RUN', 'prompt_eval_count': 1, 'eval_count': 1}

    monkeypatch.setattr(first_service.ollama, 'generate', held_first)
    monkeypatch.setattr(second_service.ollama, 'generate', forbidden_second)
    first = asyncio.create_task(first_service.generate('first', model='tiny', provider='ollama'))
    await first_started.wait()
    second_started = asyncio.Event()

    async def run_second():
        second_started.set()
        return await second_service.generate('second', model='tiny', provider='ollama')

    second = asyncio.create_task(run_second())
    await second_started.wait()

    save(profiles, 'configured', profile_endpoint, computer_id='worker-a', max_parallel=2, hosting='cloud')
    release_first.set()
    assert (await first)['text'] == 'READY'
    with pytest.raises(ValueError, match='capacity configuration changed'):
        await second
    assert second_calls == []
    assert all(row['active'] == 0 for row in capacity_module.capacity.status(profiles.list()))


@pytest.mark.asyncio
async def test_legacy_stream_cancellation_closes_provider_and_releases_capacity(profiles, monkeypatch):
    endpoint = 'http://127.0.0.1:11434'
    save(profiles, 'configured', endpoint, computer_id='worker-a', max_parallel=1)
    service = ModelService()
    service.ollama.base_url = endpoint
    stream_started = asyncio.Event()
    stream_closed = asyncio.Event()

    async def held_stream(model, prompt):
        stream_started.set()
        try:
            yield 'READY'
            await asyncio.Event().wait()
        finally:
            stream_closed.set()

    monkeypatch.setattr(service.ollama, 'stream', held_stream)
    provider_stream = service.stream('hello', model='tiny', provider='ollama')
    assert await provider_stream.__anext__() == 'READY'
    assert stream_started.is_set()
    assert capacity_module.capacity.status(profiles.list())[0]['active'] == 1

    await provider_stream.aclose()
    assert stream_closed.is_set()
    assert capacity_module.capacity.status(profiles.list())[0]['active'] == 0


@pytest.mark.asyncio
async def test_direct_model_service_stream_rejects_local_pressure_and_recovers(profiles, monkeypatch):
    from backend.runtime.agent_activity import AgentRejection
    service = ModelService()
    service.ollama.base_url = 'http://127.0.0.1:11434'
    calls = []

    async def fake_stream(model, prompt):
        calls.append((model, prompt))
        yield 'READY'

    monkeypatch.setattr(service.ollama, 'stream', fake_stream)
    monkeypatch.setattr('backend.models.capacity.visible_cgroup_memory', lambda: None)
    memory_snapshot(monkeypatch, available=750 * 2**20, swap_used=2**30)
    with pytest.raises(AgentRejection) as failure:
        _ = [token async for token in service.stream('hello', model='tiny', provider='ollama')]
    assert failure.value.code == 'model_resource_pressure'
    assert calls == []

    memory_snapshot(monkeypatch)
    received = [token async for token in service.stream('hello', model='tiny', provider='ollama')]
    assert received == ['READY']
    assert calls == [('tiny', 'hello')]
    assert all(row['active'] == 0 for row in capacity_module.capacity.status(profiles.list()))


@pytest.mark.asyncio
async def test_direct_remote_model_service_stream_never_measures_controller_memory(profiles, monkeypatch):
    import psutil
    service = ModelService()
    service.ollama.base_url = 'https://192.0.2.10:11434'
    calls = []

    def must_not_measure():
        raise AssertionError('Controller RAM is not remote Ollama host evidence')

    async def fake_stream(model, prompt):
        calls.append((model, prompt))
        yield 'READY'

    monkeypatch.setattr(psutil, 'virtual_memory', must_not_measure)
    monkeypatch.setattr(psutil, 'swap_memory', must_not_measure)
    monkeypatch.setattr(service.ollama, 'stream', fake_stream)
    received = [token async for token in service.stream('hello', model='tiny', provider='ollama')]
    assert received == ['READY']
    assert calls == [('tiny', 'hello')]
    assert all(row['active'] == 0 for row in capacity_module.capacity.status(profiles.list()))


@pytest.mark.asyncio
async def test_legacy_stream_route_reserves_capacity_before_headers_and_releases_after_body(profiles, monkeypatch):
    from types import SimpleNamespace
    from backend import api as api_module

    endpoint = 'http://127.0.0.1:11434'
    save(profiles, 'configured', endpoint, computer_id='worker-a', max_parallel=1)
    service = ModelService()
    service.ollama.base_url = endpoint
    started, closed = asyncio.Event(), asyncio.Event()

    async def fake_stream(model, prompt):
        started.set()
        try:
            yield 'READY'
        finally:
            closed.set()

    monkeypatch.setattr(service.ollama, 'stream', fake_stream)
    monkeypatch.setattr(api_module, 'engine', SimpleNamespace(models=service))
    response = await api_module.stream(
        api_module.ModelRequest(prompt='hello', model='tiny', provider='ollama')
    )
    assert not started.is_set()
    assert capacity_module.capacity.status(profiles.list())[0]['active'] == 1
    chunks = [chunk async for chunk in response.body_iterator]
    body = b''.join(chunk if isinstance(chunk, bytes) else chunk.encode() for chunk in chunks)
    assert b'data: READY\n\n' in body
    assert started.is_set() and closed.is_set()
    assert all(row['active'] == 0 for row in capacity_module.capacity.status(profiles.list()))
    if response.background:
        await response.background()


@pytest.mark.asyncio
async def test_legacy_stream_route_releases_capacity_when_response_body_never_starts(profiles, monkeypatch):
    from types import SimpleNamespace
    from backend import api as api_module

    endpoint = 'http://127.0.0.1:11434'
    save(profiles, 'configured', endpoint, computer_id='worker-a', max_parallel=1)
    service = ModelService()
    service.ollama.base_url = endpoint
    monkeypatch.setattr(api_module, 'engine', SimpleNamespace(models=service))
    response = await api_module.stream(
        api_module.ModelRequest(prompt='hello', model='tiny', provider='ollama')
    )
    assert capacity_module.capacity.status(profiles.list())[0]['active'] == 1
    await response.background()
    assert all(row['active'] == 0 for row in capacity_module.capacity.status(profiles.list()))


@pytest.mark.asyncio
async def test_legacy_stream_route_maps_capacity_timeout_to_503_before_headers(profiles, monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from fastapi import HTTPException
    from backend import api as api_module

    service = ModelService()
    service.ollama.base_url = 'http://127.0.0.1:11434'
    calls = []

    @asynccontextmanager
    async def busy(_model):
        raise TimeoutError('fixture capacity timeout')
        yield

    async def forbidden_stream(model, prompt):
        calls.append((model, prompt))
        yield 'SHOULD_NOT_RUN'

    monkeypatch.setattr(service, '_legacy_ollama_capacity', busy)
    monkeypatch.setattr(service.ollama, 'stream', forbidden_stream)
    monkeypatch.setattr(api_module, 'engine', SimpleNamespace(models=service))
    with pytest.raises(HTTPException) as failure:
        await api_module.stream(
            api_module.ModelRequest(prompt='hello', model='tiny', provider='ollama')
        )
    assert failure.value.status_code == 503
    assert calls == []


@pytest.mark.asyncio
async def test_legacy_endpoint_with_conflicting_hosting_metadata_fails_closed(profiles, monkeypatch):
    endpoint = 'http://127.0.0.1:11434'
    save(profiles, 'automatic', endpoint, hosting='auto')
    save(profiles, 'cloud', endpoint, hosting='cloud')
    service = ModelService()
    service.ollama.base_url = endpoint
    calls = []

    async def forbidden_generate(model, prompt, stream=False):
        calls.append((model, prompt))
        return {'response': 'SHOULD_NOT_RUN', 'prompt_eval_count': 0, 'eval_count': 0}

    monkeypatch.setattr(service.ollama, 'generate', forbidden_generate)
    with pytest.raises(ValueError, match='hosting classification'):
        await service.generate('private prompt', model='tiny', provider='ollama')
    assert calls == []

@pytest.mark.asyncio
async def test_legacy_endpoint_reserves_every_matching_computer_group(profiles, monkeypatch):
    endpoint = 'http://127.0.0.1:11434'
    other_endpoint = 'http://127.0.0.1:11435'
    save(profiles, 'same-a', endpoint, computer_id='worker-a', max_parallel=1)
    save(profiles, 'same-b', endpoint, computer_id='worker-b', max_parallel=1)
    save(profiles, 'other-b', other_endpoint, computer_id='worker-b', max_parallel=1)
    service = ModelService()
    service.ollama.base_url = endpoint
    started, release = asyncio.Event(), asyncio.Event()

    async def held_generate(model, prompt, stream=False):
        started.set()
        await release.wait()
        return {'response': 'READY', 'prompt_eval_count': 1, 'eval_count': 1}

    monkeypatch.setattr(service.ollama, 'generate', held_generate)
    task = asyncio.create_task(service.generate('hello', model='tiny', provider='ollama'))
    await started.wait()
    rows = {row['profile']: row for row in capacity_module.capacity.status(profiles.list())}
    assert rows['same-a']['active'] == 1
    assert rows['same-b']['active'] == 1
    assert rows['other-b']['active'] == 1
    release.set()
    assert (await task)['text'] == 'READY'
    assert all(row['active'] == 0 for row in capacity_module.capacity.status(profiles.list()))

