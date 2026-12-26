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
async def test_legacy_loopback_ollama_generate_uses_shared_headroom_guard(monkeypatch):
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
    save(profiles, 'remote', service.ollama.base_url, hosting='cloud')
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
    endpoint = 'http://127.0.0.1:11434'
    save(profiles, 'local', endpoint, hosting='local')
    service = ModelService()
    service.ollama.base_url = endpoint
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
    service.ollama.base_url = 'https://worker.example'
    save(profiles, 'remote', service.ollama.base_url, hosting='cloud')
    def must_not_measure():
        raise AssertionError('Controller RAM is not remote Ollama host evidence')
    monkeypatch.setattr(psutil, 'virtual_memory', must_not_measure)
    monkeypatch.setattr(api_module, 'engine', SimpleNamespace(models=service))
    response = await api_module.stream(api_module.ModelRequest(prompt='hello', model='tiny', provider='ollama'))
    assert response.media_type == 'text/event-stream'
    await response.background()
    if hasattr(response.body_iterator, 'aclose'):
        await response.body_iterator.aclose()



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



def _legacy_fake_ollama(endpoint, *, generate=None, stream=None):
    class FakeOllama:
        base_url = endpoint

        async def generate(self, model, prompt):
            if generate is not None:
                return await generate(model, prompt)
            return {"response": "READY", "prompt_eval_count": 1, "eval_count": 1}

        async def stream(self, model, prompt):
            if stream is None:
                yield "READY"
                return
            async for token in stream(model, prompt):
                yield token

    return FakeOllama()


@pytest.mark.asyncio
async def test_legacy_generate_and_stream_share_computer_capacity_across_service_instances(profiles):
    import asyncio
    from backend.models.capacity import capacity

    endpoint = "http://127.0.0.1:11434"
    save(profiles, "local", endpoint, max_parallel=2, computer_id="laptop2")
    save(profiles, "same-computer", "http://127.0.0.1:11435",
         max_parallel=1, computer_id="laptop2")
    generate_started = asyncio.Event()
    release_generate = asyncio.Event()
    stream_started = asyncio.Event()

    async def blocked_generate(model, prompt):
        generate_started.set()
        await release_generate.wait()
        return {"response": "DONE", "prompt_eval_count": 1, "eval_count": 1}

    async def observed_stream(model, prompt):
        stream_started.set()
        yield "READY"

    first = ModelService()
    first.ollama = _legacy_fake_ollama(endpoint, generate=blocked_generate)
    second = ModelService()
    second.ollama = _legacy_fake_ollama(endpoint, stream=observed_stream)

    first_task = asyncio.create_task(first.generate("first", model="tiny", provider="ollama"))
    await asyncio.wait_for(generate_started.wait(), timeout=1)

    async def collect_second():
        return [token async for token in second.stream("second", model="tiny", provider="ollama")]

    second_task = asyncio.create_task(collect_second())
    await asyncio.sleep(0.12)
    assert not stream_started.is_set()
    slots = {slot["profile"]: slot for slot in capacity.status(profiles.list())}
    assert slots["local"]["active"] == 1
    assert slots["same-computer"]["active"] == 1

    release_generate.set()
    await asyncio.wait_for(first_task, timeout=1)
    assert await asyncio.wait_for(second_task, timeout=1) == ["READY"]
    assert all(slot["active"] == 0 for slot in capacity.status(profiles.list()))


@pytest.mark.asyncio
async def test_legacy_stream_cancellation_releases_shared_capacity(profiles):
    import asyncio
    from backend.models.capacity import capacity

    endpoint = "http://127.0.0.1:11434"
    save(profiles, "local", endpoint, computer_id="laptop2")
    stream_started = asyncio.Event()
    hold_stream = asyncio.Event()
    second_inventory_read = asyncio.Event()
    second_generate_started = asyncio.Event()

    async def held_stream(model, prompt):
        stream_started.set()
        yield "FIRST"
        await hold_stream.wait()

    async def second_generate(model, prompt):
        second_generate_started.set()
        return {"response": "SECOND", "prompt_eval_count": 1, "eval_count": 1}

    first = ModelService()
    first.ollama = _legacy_fake_ollama(endpoint, stream=held_stream)
    second = ModelService()
    second.ollama = _legacy_fake_ollama(endpoint, generate=second_generate)
    original_inventory = second._legacy_ollama_capacity_inventory

    def mark_second_inventory():
        result = original_inventory()
        second_inventory_read.set()
        return result

    second._legacy_ollama_capacity_inventory = mark_second_inventory

    async def consume_first():
        return [token async for token in first.stream("first", model="tiny", provider="ollama")]

    stream_task = asyncio.create_task(consume_first())
    await asyncio.wait_for(stream_started.wait(), timeout=1)
    generate_task = asyncio.create_task(second.generate("second", model="tiny", provider="ollama"))
    await asyncio.wait_for(second_inventory_read.wait(), timeout=1)
    await asyncio.sleep(0.12)
    assert not second_generate_started.is_set()

    stream_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stream_task
    await asyncio.wait_for(second_generate_started.wait(), timeout=1)
    await asyncio.wait_for(generate_task, timeout=1)
    assert all(slot["active"] == 0 for slot in capacity.status(profiles.list()))


@pytest.mark.asyncio
async def test_legacy_admission_fences_profile_changes_while_waiting(profiles):
    import asyncio
    from backend.models.capacity import capacity
    from backend.runtime.agent_activity import AgentRejection

    endpoint = "http://127.0.0.1:11434"
    save(profiles, "local", endpoint, hosting="local")
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    second_inventory_read = asyncio.Event()
    second_provider_started = asyncio.Event()

    async def blocked_first(model, prompt):
        first_started.set()
        await release_first.wait()
        return {"response": "FIRST", "prompt_eval_count": 1, "eval_count": 1}

    async def second_provider(model, prompt):
        second_provider_started.set()
        return {"response": "SECOND", "prompt_eval_count": 1, "eval_count": 1}

    first = ModelService()
    first.ollama = _legacy_fake_ollama(endpoint, generate=blocked_first)
    second = ModelService()
    second.ollama = _legacy_fake_ollama(endpoint, generate=second_provider)
    original_inventory = second._legacy_ollama_capacity_inventory

    def mark_second_inventory():
        result = original_inventory()
        second_inventory_read.set()
        return result

    second._legacy_ollama_capacity_inventory = mark_second_inventory
    first_task = asyncio.create_task(first.generate("first", model="tiny", provider="ollama"))
    await asyncio.wait_for(first_started.wait(), timeout=1)
    second_task = asyncio.create_task(second.generate("second", model="tiny", provider="ollama"))
    await asyncio.wait_for(second_inventory_read.wait(), timeout=1)
    await asyncio.sleep(0.12)

    save(profiles, "local", endpoint, hosting="cloud")
    release_first.set()
    await asyncio.wait_for(first_task, timeout=1)
    with pytest.raises(AgentRejection) as failure:
        await asyncio.wait_for(second_task, timeout=1)
    assert failure.value.code == "model_capacity_configuration_conflict"
    assert not second_provider_started.is_set()
    assert all(slot["active"] == 0 for slot in capacity.status(profiles.list()))


@pytest.mark.asyncio
async def test_legacy_generate_rejects_local_pressure_before_provider_and_releases_slot(profiles, monkeypatch):
    from backend.models.capacity import capacity
    from backend.runtime.agent_activity import AgentRejection

    endpoint = "http://127.0.0.1:11434"
    save(profiles, "local", endpoint, hosting="local")
    memory_snapshot(monkeypatch, available=750 * 2**20, swap_used=2**30)
    calls = []

    async def provider(model, prompt):
        calls.append((model, prompt))
        return {"response": "SHOULD NOT RUN"}

    service = ModelService()
    service.ollama = _legacy_fake_ollama(endpoint, generate=provider)
    with pytest.raises(AgentRejection) as failure:
        await service.generate("private prompt", model="tiny", provider="ollama")
    assert failure.value.code == "model_resource_pressure"
    assert calls == []
    assert capacity.status(profiles.list())[0]["active"] == 0


@pytest.mark.asyncio
async def test_legacy_loopback_cloud_profile_does_not_measure_controller_memory(profiles, monkeypatch):
    import psutil

    endpoint = "http://127.0.0.1:11434"
    save(profiles, "relay", endpoint, hosting="cloud")
    calls = []

    async def provider(model, prompt):
        calls.append((model, prompt))
        return {"response": "READY", "prompt_eval_count": 1, "eval_count": 1}

    def must_not_measure():
        raise AssertionError("A loopback relay marked cloud is not local-host RAM evidence")

    monkeypatch.setattr(psutil, "virtual_memory", must_not_measure)
    monkeypatch.setattr(psutil, "swap_memory", must_not_measure)
    service = ModelService()
    service.ollama = _legacy_fake_ollama(endpoint, generate=provider)
    result = await service.generate("hello", model="tiny", provider="ollama")
    assert result["text"] == "READY"
    assert calls == [("tiny", "hello")]


@pytest.mark.asyncio
@pytest.mark.parametrize("second_profile", [
    {"hosting": "cloud", "computer_id": "laptop2"},
    {"hosting": "local", "computer_id": "dt1"},
])
async def test_legacy_conflicting_endpoint_profiles_fail_closed(profiles, second_profile):
    from backend.runtime.agent_activity import AgentRejection

    endpoint = "http://127.0.0.1:11434"
    save(profiles, "local", endpoint, hosting="local", computer_id="laptop2")
    save(profiles, "conflict", endpoint, **second_profile)
    calls = []

    async def provider(model, prompt):
        calls.append((model, prompt))
        return {"response": "SHOULD NOT RUN"}

    service = ModelService()
    service.ollama = _legacy_fake_ollama(endpoint, generate=provider)
    with pytest.raises(AgentRejection) as failure:
        await service.generate("hello", model="tiny", provider="ollama")
    assert failure.value.code == "model_capacity_configuration_conflict"
    assert calls == []


@pytest.mark.asyncio
async def test_legacy_remote_ollama_does_not_measure_controller_memory(profiles, monkeypatch):
    import psutil

    endpoint = "https://worker.example"
    save(profiles, "remote", endpoint, hosting="cloud")
    calls = []

    async def provider(model, prompt):
        calls.append((model, prompt))
        return {"response": "REMOTE", "prompt_eval_count": 1, "eval_count": 1}

    def must_not_measure():
        raise AssertionError("Controller RAM is not remote model-host evidence")

    monkeypatch.setattr(psutil, "virtual_memory", must_not_measure)
    monkeypatch.setattr(psutil, "swap_memory", must_not_measure)
    service = ModelService()
    service.ollama = _legacy_fake_ollama(endpoint, generate=provider)
    result = await service.generate("hello", model="tiny", provider="ollama")
    assert result["text"] == "REMOTE"
    assert calls == [("tiny", "hello")]


@pytest.mark.asyncio
async def test_model_stream_route_reserves_capacity_before_response_and_releases_unstarted_client(profiles, monkeypatch):
    from types import SimpleNamespace
    import backend.api as api
    from backend.models.capacity import capacity

    endpoint = "http://127.0.0.1:11434"
    save(profiles, "local", endpoint)
    stream_started = []

    async def observed_stream(model, prompt):
        stream_started.append((model, prompt))
        yield "READY"

    service = ModelService()
    service.ollama = _legacy_fake_ollama(endpoint, stream=observed_stream)
    monkeypatch.setattr(api, "engine", SimpleNamespace(models=service))

    response = await api.stream(api.ModelRequest(prompt="hello", model="tiny", provider="ollama"))
    assert capacity.status(profiles.list())[0]["active"] == 1
    await response.background()
    if hasattr(response.body_iterator, "aclose"):
        await response.body_iterator.aclose()
    assert capacity.status(profiles.list())[0]["active"] == 0
    assert stream_started == []


@pytest.mark.asyncio
async def test_model_stream_route_returns_503_before_headers_when_capacity_is_busy(monkeypatch):
    from types import SimpleNamespace
    import backend.api as api
    from fastapi import HTTPException

    class BusyAdmission:
        async def __aenter__(self):
            raise TimeoutError("busy")

        async def __aexit__(self, *_args):
            return False

    service = ModelService()
    service.legacy_ollama_admission = lambda: BusyAdmission()
    monkeypatch.setattr(api, "engine", SimpleNamespace(models=service))
    with pytest.raises(HTTPException) as failure:
        await api.stream(api.ModelRequest(prompt="hello", model="tiny", provider="ollama"))
    assert failure.value.status_code == 503


@pytest.mark.asyncio
async def test_model_generate_route_maps_capacity_timeout_to_503(monkeypatch):
    from types import SimpleNamespace
    import backend.api as api
    from fastapi import HTTPException

    class BusyModels:
        async def generate(self, *_args):
            raise TimeoutError("busy")

    monkeypatch.setattr(api, "engine", SimpleNamespace(models=BusyModels()))
    with pytest.raises(HTTPException) as failure:
        await api.generate(api.ModelRequest(prompt="hello", model="tiny", provider="ollama"))
    assert failure.value.status_code == 503


@pytest.mark.asyncio
async def test_legacy_disabled_sibling_contributes_capacity_without_disabling_other_endpoint(profiles):
    endpoint = "http://127.0.0.1:11434"
    save(profiles, "local", endpoint, hosting="local", computer_id="laptop2", max_parallel=2)
    save(profiles, "disabled-sibling", "http://127.0.0.1:11435",
         hosting="local", computer_id="laptop2", max_parallel=1, disabled=True)
    calls = []

    async def provider(model, prompt):
        calls.append((model, prompt))
        return {"response": "READY", "prompt_eval_count": 1, "eval_count": 1}

    service = ModelService()
    service.ollama = _legacy_fake_ollama(endpoint, generate=provider)
    result = await service.generate("hello", model="tiny", provider="ollama")
    assert result["text"] == "READY"
    assert calls == [("tiny", "hello")]


@pytest.mark.asyncio
async def test_legacy_endpoint_does_not_bypass_its_own_disabled_profile(profiles):
    from backend.runtime.agent_activity import AgentRejection

    endpoint = "http://127.0.0.1:11434"
    save(profiles, "local", endpoint, hosting="local", disabled=True)
    calls = []

    async def provider(model, prompt):
        calls.append((model, prompt))
        return {"response": "SHOULD NOT RUN"}

    service = ModelService()
    service.ollama = _legacy_fake_ollama(endpoint, generate=provider)
    with pytest.raises(AgentRejection) as failure:
        await service.generate("hello", model="tiny", provider="ollama")
    assert failure.value.code == "model_capacity_configuration_conflict"
    assert calls == []

@pytest.mark.asyncio
async def test_legacy_remote_plain_http_is_rejected_before_provider_or_controller_probe(monkeypatch):
    import psutil
    from backend.runtime.agent_activity import AgentRejection

    service = ModelService()
    service.ollama.base_url = 'http://192.0.2.10:11434'
    calls = []

    async def forbidden_provider(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError('Remote plaintext HTTP must be rejected before provider use')

    def forbidden_controller_probe():
        raise AssertionError('Remote plaintext HTTP must be rejected before controller RAM is measured')

    monkeypatch.setattr(service.ollama, 'generate', forbidden_provider)
    monkeypatch.setattr(psutil, 'virtual_memory', forbidden_controller_probe)
    with pytest.raises(AgentRejection) as failure:
        await service.generate('hello', model='tiny', provider='ollama')
    assert failure.value.code == 'model_capacity_configuration_conflict'
    assert calls == []

@pytest.mark.parametrize("hosting", ["auto", "local"])
@pytest.mark.asyncio
async def test_legacy_remote_ollama_requires_explicit_cloud_consent(profiles, hosting):
    from backend.runtime.agent_activity import AgentRejection

    endpoint = "https://worker.example"
    save(profiles, "remote", endpoint, hosting=hosting)
    calls = []

    async def provider(model, prompt):
        calls.append((model, prompt))
        return {"response": "SHOULD NOT RUN", "prompt_eval_count": 1, "eval_count": 1}

    service = ModelService()
    service.ollama = _legacy_fake_ollama(endpoint, generate=provider)
    with pytest.raises(AgentRejection) as failure:
        await service.generate("private prompt", model="tiny", provider="ollama")
    assert failure.value.code == "model_remote_requires_cloud_consent"
    assert calls == []


@pytest.mark.asyncio
async def test_legacy_remote_ollama_without_saved_cloud_profile_fails_closed(profiles):
    from backend.runtime.agent_activity import AgentRejection

    endpoint = "https://worker.example"
    assert profiles.list() == []
    calls = []

    async def provider(model, prompt):
        calls.append((model, prompt))
        return {"response": "SHOULD NOT RUN", "prompt_eval_count": 1, "eval_count": 1}

    service = ModelService()
    service.ollama = _legacy_fake_ollama(endpoint, generate=provider)
    with pytest.raises(AgentRejection) as failure:
        await service.generate("private prompt", model="tiny", provider="ollama")
    assert failure.value.code == "model_remote_requires_cloud_consent"
    assert calls == []


@pytest.mark.asyncio
async def test_legacy_remote_profiles_with_mixed_auto_and_cloud_consent_fail_closed(profiles):
    from backend.runtime.agent_activity import AgentRejection

    endpoint = "https://worker.example"
    save(profiles, "remote-auto", endpoint, hosting="auto", computer_id="worker")
    save(profiles, "remote-cloud", endpoint, hosting="cloud", computer_id="worker")
    calls = []

    async def provider(model, prompt):
        calls.append((model, prompt))
        return {"response": "SHOULD NOT RUN", "prompt_eval_count": 1, "eval_count": 1}

    service = ModelService()
    service.ollama = _legacy_fake_ollama(endpoint, generate=provider)
    with pytest.raises(AgentRejection) as failure:
        await service.generate("private prompt", model="tiny", provider="ollama")
    assert failure.value.code == "model_capacity_configuration_conflict"
    assert calls == []


@pytest.mark.asyncio
async def test_direct_model_service_stream_rejects_local_pressure_and_recovers(profiles, monkeypatch):
    from backend.models.capacity import capacity
    from backend.runtime.agent_activity import AgentRejection

    endpoint = "http://127.0.0.1:11434"
    service = ModelService()
    service.ollama.base_url = endpoint
    calls = []

    async def fake_stream(model, prompt):
        calls.append((model, prompt))
        yield "READY"

    monkeypatch.setattr(service.ollama, "stream", fake_stream)
    memory_snapshot(monkeypatch, available=750 * 2**20, swap_used=2**30)
    with pytest.raises(AgentRejection) as failure:
        _ = [token async for token in service.stream("hello", model="tiny", provider="ollama")]
    assert failure.value.code == "model_resource_pressure"
    assert calls == []

    candidate = {"id": "legacy-ollama", "endpoint": endpoint, "max_parallel": 1}
    assert capacity.status([candidate])[0]["active"] == 0

    memory_snapshot(monkeypatch)
    received = [token async for token in service.stream("hello", model="tiny", provider="ollama")]
    assert received == ["READY"]
    assert calls == [("tiny", "hello")]
    assert capacity.status([candidate])[0]["active"] == 0


@pytest.mark.asyncio
async def test_direct_remote_model_service_stream_never_measures_controller_memory(profiles, monkeypatch):
    import psutil
    from backend.models.capacity import capacity

    endpoint = "https://worker.example"
    save(profiles, "remote", endpoint, hosting="cloud")
    service = ModelService()
    service.ollama.base_url = endpoint
    calls = []

    def must_not_measure():
        raise AssertionError("Controller RAM is not remote Ollama host evidence")

    async def fake_stream(model, prompt):
        calls.append((model, prompt))
        yield "READY"

    monkeypatch.setattr(psutil, "virtual_memory", must_not_measure)
    monkeypatch.setattr(psutil, "swap_memory", must_not_measure)
    monkeypatch.setattr(service.ollama, "stream", fake_stream)

    received = [token async for token in service.stream("hello", model="tiny", provider="ollama")]
    assert received == ["READY"]
    assert calls == [("tiny", "hello")]
    candidate = {"id": "legacy-ollama", "endpoint": endpoint, "max_parallel": 1}
    assert capacity.status([candidate])[0]["active"] == 0


@pytest.mark.asyncio
async def test_direct_remote_model_service_stream_rejects_without_saved_cloud_consent(profiles, monkeypatch):
    import psutil
    from backend.runtime.agent_activity import AgentRejection

    endpoint = "https://worker.example"
    save(profiles, "remote-auto", endpoint, hosting="auto")
    service = ModelService()
    service.ollama.base_url = endpoint
    calls = []

    def must_not_measure():
        raise AssertionError("Remote consent rejection must not inspect controller RAM")

    async def fake_stream(model, prompt):
        calls.append((model, prompt))
        yield "SHOULD NOT RUN"

    monkeypatch.setattr(psutil, "virtual_memory", must_not_measure)
    monkeypatch.setattr(psutil, "swap_memory", must_not_measure)
    monkeypatch.setattr(service.ollama, "stream", fake_stream)

    with pytest.raises(AgentRejection) as failure:
        _ = [token async for token in service.stream("hello", model="tiny", provider="ollama")]
    assert failure.value.code == "model_remote_requires_cloud_consent"
    assert calls == []
