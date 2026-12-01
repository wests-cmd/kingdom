import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.models.capacity import ModelCapacity
from backend.models.profiles import ModelProfiles
from backend.models.service import ModelService
from backend.storage.db import Database


@contextmanager
def server():
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_GET(self):
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({'models': [{'name': 'installed'}]}).encode())
        def do_POST(self):
            calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({'response': 'REAL HTTP', 'choices': [{'message': {'content': 'REAL HTTP'}}],
                'message': {'role': 'assistant', 'content': 'REAL HTTP'}, 'done': True, 'done_reason': 'stop'}).encode())
    instance = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=instance.serve_forever, daemon=True); thread.start()
    try: yield f'http://127.0.0.1:{instance.server_port}', calls
    finally: instance.shutdown(); instance.server_close(); thread.join()


@pytest.fixture
def profiles(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = Database(tmp_path/'test.db')
    monkeypatch.setattr('backend.storage.db.db', db)
    monkeypatch.setattr('backend.models.capacity.capacity', ModelCapacity())
    # These tests exercise selection/HTTP contracts, not host memory admission.
    monkeypatch.setattr('backend.models.capacity.require_local_headroom', lambda profile: None)
    return ModelProfiles(db)


def save(profiles, ident, endpoint, **kwargs):
    return profiles.save(ident, {'provider': 'ollama', 'endpoint': endpoint,
        'model': 'installed', 'variant': 'standard', **kwargs})


@pytest.mark.asyncio
async def test_default_selects_live_installed_connection_and_explains(profiles):
    with server() as (endpoint, calls):
        save(profiles, 'missing', endpoint, model='not-installed')
        save(profiles, 'eligible', endpoint)
        result = await ModelService().generate('question')
        assert result['profile'] == 'eligible' and result['text'] == 'REAL HTTP'
        assert result['selection']['mode'] == 'auto'
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_explicit_profile_preserved_without_auto_probe(profiles):
    with server() as (endpoint, calls):
        save(profiles, 'explicit', endpoint, model='explicit-choice')
        result = await ModelService().generate('question', profile='explicit')
        assert result['profile'] == 'explicit'
        assert calls[0]['model'] == 'explicit-choice' and 'selection' not in result


@pytest.mark.asyncio
@pytest.mark.parametrize('kwargs,body_overrides', [({'disabled': True}, {}),
    ({'context_characters': 4}, {}), ({}, {'tools': [{'type': 'function'}]}),
    ({}, {'messages': [{'role': 'user', 'content': [{'type': 'image_url'}]}]})])
async def test_automatic_requirements_fail_closed(profiles, kwargs, body_overrides):
    with server() as (endpoint, calls):
        save(profiles, 'unsuitable', endpoint, **kwargs)
        body = {'messages': [{'role': 'user', 'content': 'question'}], **body_overrides}
        with pytest.raises(ValueError, match='eligible'):
            await ModelService().chat('auto', body)
        assert not calls


@pytest.mark.asyncio
async def test_declared_tools_supported_in_auto_chat(profiles):
    with server() as (endpoint, calls):
        save(profiles, 'tools', endpoint, supports_tools=True)
        result = await ModelService().chat(None, {'messages': [{'role': 'user', 'content': 'question'}], 'tools': [{'type': 'function'}]})
        assert result['kingdom_profile'] == 'tools'
        assert result['kingdom_selection']['mode'] == 'auto'


@pytest.mark.asyncio
async def test_required_pending_is_opt_in_and_does_not_force_completed_work(profiles):
    with server() as (endpoint, calls):
        save(profiles, 'bounded', endpoint, provider='openai_compatible',
             supports_tools=True, tool_choice_mode='required_pending')
        request = {'messages': [{'role': 'user', 'content': 'Use the tool'}],
                   'tools': [{'type': 'function'}], 'tool_choice': 'auto'}
        service = ModelService()
        await service.chat('bounded', {**request, 'tool_evidence_pending': True})
        await service.chat('bounded', {**request, 'tool_evidence_pending': False})
        await service.chat('bounded', {**request, 'tool_choice': 'none', 'tool_evidence_pending': True})
        assert [call['tool_choice'] for call in calls] == ['required', 'auto', 'none']
        assert all('tool_evidence_pending' not in call for call in calls)


def test_native_ollama_cannot_be_mislabeled_as_supporting_required_choice(profiles):
    with pytest.raises(ValueError, match='compatible OpenAI'):
        save(profiles, 'native', 'http://127.0.0.1:1234', tool_choice_mode='required_pending')


@pytest.mark.asyncio
async def test_trial_model_stays_out_of_automatic_selection_but_can_be_explicitly_tested(profiles):
    with server() as (endpoint, calls):
        save(profiles, 'trial', endpoint, auto_select=False)
        with pytest.raises(ValueError, match='eligible'):
            await ModelService().chat('auto', {'messages': [{'role':'user','content':'test'}]})
        assert calls == []
        await ModelService().chat('trial', {'messages': [{'role':'user','content':'test'}]})
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_measured_preference_applies_only_to_eligible_automatic_text_chat(profiles):
    import time
    from backend.models.assistant_benchmark import AssistantBenchmarks, SUITE
    from backend.storage.db import db
    with server() as (endpoint, calls):
        slow=save(profiles,'slow',endpoint)
        fast=save(profiles,'fast',endpoint)
        disabled=save(profiles,'trial',endpoint,auto_select=False)
        AssistantBenchmarks(db)
        with db.get_connection() as conn:
            for profile,latency in [(slow,1000),(fast,20),(disabled,1)]:
                record={'profile':profile['id'],'revision':profile['updated_at'],'suite':SUITE,
                        'passed':3,'total':3,'observed_at':time.time(),'latency_ms':latency}
                conn.execute('INSERT INTO assistant_model_benchmarks VALUES(?,?)',(profile['id'],json.dumps(record)))
            conn.commit()
        service=ModelService()
        request={'messages':[{'role':'user','content':'question'}],'_kingdom_prefer_measured':True}
        result=await service.chat('auto',request)
        assert result['kingdom_profile']=='fast'
        assert 'synthetic text benchmark' in result['kingdom_selection']['reason']
        explicit=await service.chat('slow',request)
        assert explicit['kingdom_profile']=='slow'
        assert (await service.generate('question',profile='slow'))['profile']=='slow'
        assert all('_kingdom_prefer_measured' not in call for call in calls)


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['generate', 'chat'])
async def test_profile_replacement_after_slot_selection_never_receives_prompt(profiles, monkeypatch, mode):
    from contextlib import asynccontextmanager
    from backend.models.capacity import capacity

    with server() as (endpoint, calls):
        save(profiles, 'candidate', endpoint)
        original = capacity.acquire

        @asynccontextmanager
        async def replace_after_acquire(*args, **kwargs):
            async with original(*args, **kwargs) as selected:
                save(profiles, 'candidate', endpoint, model='replaced')
                yield selected

        monkeypatch.setattr(capacity, 'acquire', replace_after_acquire)
        service = ModelService()
        with pytest.raises(ValueError, match='changed'):
            if mode == 'generate':
                await service.generate('private fixture')
            else:
                await service.chat('auto', {'messages': [{'role': 'user', 'content': 'private fixture'}]})
        assert not calls
        assert capacity.status(profiles.list())[0]['active'] == 0


@pytest.mark.asyncio
async def test_model_profile_auto_ignores_ambient_proxy(profiles, monkeypatch):
    for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        monkeypatch.setenv(key, 'http://127.0.0.1:1')
    for key in ('NO_PROXY', 'no_proxy'):
        monkeypatch.setenv(key, '')
    with server() as (endpoint, calls):
        save(profiles, 'candidate', endpoint)
        service = ModelService()
        assert (await service.generate('fixture'))['profile'] == 'candidate'
        assert (await service.chat('auto', {'messages': [{'role': 'user', 'content': 'fixture'}]}))['kingdom_profile'] == 'candidate'
        assert len(calls) == 2



@pytest.mark.asyncio
async def test_remote_auto_hosting_is_excluded_from_automatic_selection_without_probe(profiles, monkeypatch):
    remote = profiles.save('remote_auto', {
        'provider': 'openai_compatible', 'endpoint': 'https://models.example/v1',
        'model': 'remote', 'variant': 'standard', 'hosting': 'auto',
    })
    probes = []
    async def available(profile):
        probes.append(profile['id'])
        return True
    monkeypatch.setattr('backend.models.selection.available', available)
    from backend.models.selection import eligible_profiles
    assert await eligible_profiles([remote]) == []
    assert probes == []


@pytest.mark.asyncio
async def test_owner_selected_cloud_hosting_is_explicit_automatic_selection_consent(profiles, monkeypatch):
    cloud = profiles.save('cloud', {
        'provider': 'openai_compatible', 'endpoint': 'https://models.example/v1',
        'model': 'remote', 'variant': 'standard', 'hosting': 'cloud',
    })
    async def available(profile):
        assert profile['id'] == 'cloud'
        return True
    monkeypatch.setattr('backend.models.selection.available', available)
    from backend.models.selection import eligible_profiles
    assert await eligible_profiles([cloud]) == [cloud]


@pytest.mark.asyncio
@pytest.mark.parametrize('route', ['generate', 'chat'])
async def test_named_pool_excludes_remote_auto_hosting_without_probe(profiles, monkeypatch, route):
    profiles.save('remote_auto', {
        'provider': 'openai_compatible', 'endpoint': 'https://models.example/v1',
        'model': 'remote', 'variant': 'standard', 'hosting': 'auto', 'pool_group': 'shared',
    })
    async def forbidden(_profile):
        pytest.fail('Remote auto hosting must be excluded before availability probing')
    monkeypatch.setattr('backend.models.selection.available', forbidden)
    service = ModelService()
    with pytest.raises(ValueError, match='eligible|reachable'):
        if route == 'generate':
            await service.generate('private fixture', profile='pool:shared')
        else:
            await service.chat('pool:shared', {'messages': [{'role': 'user', 'content': 'private fixture'}]})


@pytest.mark.asyncio
async def test_named_pool_filters_declared_tool_and_context_requirements(profiles, monkeypatch):
    with server() as (endpoint, _calls):
        save(profiles, 'text_only', endpoint, pool_group='tools', supports_tools=False)
        async def forbidden(_profile):
            pytest.fail('A profile without declared tool support must not be probed')
        monkeypatch.setattr('backend.models.selection.available', forbidden)
        with pytest.raises(ValueError, match='eligible|reachable'):
            await ModelService().chat('pool:tools', {
                'messages': [{'role': 'user', 'content': 'question'}],
                'tools': [{'type': 'function'}],
            })

    with server() as (endpoint, _calls):
        save(profiles, 'short_context', endpoint, pool_group='short', context_characters=4000)
        async def forbidden_context(_profile):
            pytest.fail('A profile that cannot fit the request must not be probed')
        monkeypatch.setattr('backend.models.selection.available', forbidden_context)
        with pytest.raises(ValueError, match='eligible|reachable'):
            await ModelService().chat('pool:short', {
                'messages': [{'role': 'user', 'content': 'x' * 5000}],
            })


@pytest.mark.asyncio
async def test_explicit_remote_profile_is_still_an_owner_direct_choice(profiles, monkeypatch):
    remote = profiles.save('remote_direct', {
        'provider': 'openai_compatible', 'endpoint': 'https://models.example/v1',
        'model': 'remote', 'variant': 'standard', 'hosting': 'auto',
    })
    calls = []
    async def generate_connection(self, prompt, profile, images):
        calls.append(profile['id'])
        return {'provider': profile['provider'], 'model': profile['model'],
                'text': 'fixture response', 'usage': {}, 'profile': profile['id']}
    monkeypatch.setattr(ModelService, '_generate_connection', generate_connection)
    result = await ModelService().generate('private fixture', profile=remote['id'])
    assert result['profile'] == 'remote_direct'
    assert calls == ['remote_direct']


@pytest.mark.asyncio
async def test_planner_cloud_mode_does_not_override_profile_cloud_consent(profiles, monkeypatch):
    profiles.save('remote_auto', {
        'provider': 'openai_compatible', 'endpoint': 'https://models.example/v1',
        'model': 'remote', 'variant': 'standard', 'hosting': 'auto',
    })
    async def forbidden(_profile):
        pytest.fail('Planner must exclude remote auto hosting before probing')
    monkeypatch.setattr('backend.models.selection.availability', forbidden)
    from backend.models.planner_routing import routed_stage
    async def record(*_args):
        return None
    with pytest.raises(ValueError, match='No eligible configured planner'):
        await routed_stage(object(), 'private planning prompt', 'cloud', 'plan_a', record)


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['generate', 'chat'])
async def test_named_pool_profile_change_after_slot_selection_is_rejected(profiles, monkeypatch, mode):
    from contextlib import asynccontextmanager
    from backend.models.capacity import capacity

    with server() as (endpoint, calls):
        save(profiles, 'candidate', endpoint, pool_group='shared')
        original = capacity.acquire

        @asynccontextmanager
        async def replace_after_acquire(*args, **kwargs):
            async with original(*args, **kwargs) as selected:
                save(profiles, 'candidate', endpoint, model='replacement', pool_group='shared')
                yield selected

        monkeypatch.setattr(capacity, 'acquire', replace_after_acquire)
        service = ModelService()
        with pytest.raises(ValueError, match='changed'):
            if mode == 'generate':
                await service.generate('private fixture', profile='pool:shared')
            else:
                await service.chat('pool:shared', {'messages': [{'role': 'user', 'content': 'private fixture'}]})
        assert not calls
        assert capacity.status(profiles.list())[0]['active'] == 0


@pytest.mark.asyncio
async def test_remote_local_label_and_computer_id_are_not_device_attestation(profiles, monkeypatch):
    remote = profiles.save('remote_local', {
        'provider': 'openai_compatible', 'endpoint': 'https://models.example/v1',
        'model': 'remote', 'variant': 'standard', 'hosting': 'local',
        'computer_id': 'paired-knight-label',
    })
    probes = []
    async def available(profile):
        probes.append(profile['id'])
        return True
    monkeypatch.setattr('backend.models.selection.available', available)
    from backend.models.selection import eligible_profiles
    assert await eligible_profiles([remote]) == []
    assert probes == []


@pytest.mark.asyncio
async def test_named_pool_excludes_remote_local_label_before_probe(profiles, monkeypatch):
    profiles.save('remote_local', {
        'provider': 'openai_compatible', 'endpoint': 'https://models.example/v1',
        'model': 'remote', 'variant': 'standard', 'hosting': 'local',
        'computer_id': 'paired-knight-label', 'pool_group': 'shared',
    })
    async def forbidden(_profile):
        pytest.fail('A computer label is not an authenticated model endpoint')
    monkeypatch.setattr('backend.models.selection.available', forbidden)
    with pytest.raises(ValueError, match='eligible|reachable'):
        await ModelService().chat('pool:shared', {
            'messages': [{'role': 'user', 'content': 'private fixture'}],
        })


@pytest.mark.asyncio
async def test_explicit_remote_local_profile_remains_a_direct_owner_choice(profiles, monkeypatch):
    remote = profiles.save('remote_local', {
        'provider': 'openai_compatible', 'endpoint': 'https://models.example/v1',
        'model': 'remote', 'variant': 'standard', 'hosting': 'local',
        'computer_id': 'paired-knight-label',
    })
    calls = []
    async def generate_connection(self, prompt, profile, images):
        calls.append(profile['id'])
        return {'provider': profile['provider'], 'model': profile['model'],
                'text': 'fixture response', 'usage': {}, 'profile': profile['id']}
    monkeypatch.setattr(ModelService, '_generate_connection', generate_connection)
    result = await ModelService().generate('private fixture', profile=remote['id'])
    assert result['profile'] == 'remote_local'
    assert calls == ['remote_local']


@pytest.mark.asyncio
async def test_planner_cloud_mode_does_not_trust_remote_local_label(profiles, monkeypatch):
    profiles.save('remote_local', {
        'provider': 'openai_compatible', 'endpoint': 'https://models.example/v1',
        'model': 'remote', 'variant': 'standard', 'hosting': 'local',
        'computer_id': 'paired-knight-label',
    })
    async def forbidden(_profile):
        pytest.fail('A hosting label cannot authorize remote planner inference')
    monkeypatch.setattr('backend.models.planner_routing.availability', forbidden)
    from backend.models.planner_routing import routed_stage
    async def record(*_args):
        return None
    with pytest.raises(ValueError, match='No eligible configured planner'):
        await routed_stage(object(), 'private planning prompt', 'cloud', 'plan_a', record)
