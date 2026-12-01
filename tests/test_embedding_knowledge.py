import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from threading import Thread
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.memory.embedding_service import EmbeddingKnowledge, ProfileEmbeddingProvider, validate_vector
from backend.memory import knowledge_api
from backend.models.capacity import ModelCapacity
from backend.models.profiles import ModelProfiles
from backend.storage.db import Database


class Embeddings:
    version = 'v1'
    def fingerprint(self, profile):
        return self.version
    async def embed(self, profile, texts):
        return [[1, 0] if 'cat' in text.lower() else [0, 1] for text in texts]

@pytest.mark.asyncio
async def test_unchanged_ingest_reuses_vectors(tmp_path):
    provider=Embeddings();calls=[]
    original=provider.embed
    async def counted(profile,texts):calls.append(texts);return await original(profile,texts)
    provider.embed=counted
    knowledge=service(tmp_path,provider)
    first=await knowledge.ingest('project','embed','cats.md','Cats purr',provenance={'publisher_verified':False})
    second=await knowledge.ingest('project','embed','cats.md','Cats purr')
    assert first['document_id']==second['document_id'] and second['state']=='already_embedded' and len(calls)==1
    hits=await knowledge.search('project','embed','cat')
    assert hits[0]['provenance']=={'publisher_verified':False}

def test_discord_preview_binds_import_scope_and_channels(tmp_path):
    import json
    from backend.security.http_auth import require_owner
    knowledge_api.initialize(Database(tmp_path/'discord-api.db'),Embeddings())
    app=FastAPI();app.include_router(knowledge_api.router);app.dependency_overrides[require_owner]=lambda:'owner'
    payload={'profile':'embed','allowed_channel_ids':['2'],'export_json':json.dumps({'messages':[{'id':'1','channel_id':'2','author_id':'3','timestamp':'now','content':'Cats purr'}]})}
    with TestClient(app) as client:
        preview=client.post('/knowledge/project/discord/preview',json=payload).json()
        approved={**payload,'checksum':preview['checksum']}
        assert client.post('/knowledge/other/discord/import',json=approved).status_code==409
        assert client.post('/knowledge/project/discord/import',json=approved).status_code==200
        hits=client.post('/knowledge/project/search',json={'profile':'embed','query':'cat'}).json()
        assert hits[0]['provenance']['channel_id']=='2' and hits[0]['provenance']['publisher_verified'] is False


def service(tmp_path, provider=None):
    return EmbeddingKnowledge(Database(tmp_path / 'knowledge.db'), provider or Embeddings(),
        SimpleNamespace(publish=lambda *args: None))


@contextmanager
def embedding_server(after_request=None):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append((self.path, body['model'], body['input']))
            if after_request is not None:
                after_request()
            vectors = [[1, 0] for _ in body['input']]
            payload = {'embeddings': vectors}
            if self.path == '/embeddings':
                payload = {'data': [{'index': index, 'embedding': vector} for index, vector in enumerate(vectors)]}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.asyncio
@pytest.mark.parametrize('provider, path', [('ollama', '/api/embed'), ('openai_compatible', '/embeddings')])
async def test_knowledge_ingest_and_search_use_direct_model_transport(tmp_path, monkeypatch, provider, path):
    monkeypatch.setattr('backend.models.capacity.require_local_headroom', lambda profile: None)
    for key in ('HTTP_PROXY', 'ALL_PROXY', 'http_proxy', 'all_proxy'):
        monkeypatch.setenv(key, 'http://127.0.0.1:1')
    for key in ('NO_PROXY', 'no_proxy'):
        monkeypatch.setenv(key, '')
    profiles = ModelProfiles(Database(tmp_path / 'profiles.db'), tmp_path / 'vault')
    knowledge = service(tmp_path, ProfileEmbeddingProvider(profiles))
    with embedding_server() as (endpoint, calls):
        profiles.save('embed', {'endpoint': endpoint, 'provider': provider, 'model': 'fixture', 'variant': 'standard'})
        document = await knowledge.ingest('project', 'embed', 'source', 'Example document')
        hits = await knowledge.search('project', 'embed', 'Example query')
    assert hits[0]['document_id'] == document['document_id']
    assert calls == [(path, 'fixture', ['Example document']), (path, 'fixture', ['Example query'])]


@pytest.mark.asyncio
async def test_knowledge_rechecks_transport_policy_for_a_retained_profile(tmp_path):
    profiles = ModelProfiles(Database(tmp_path / 'profiles.db'), tmp_path / 'vault')
    knowledge = service(tmp_path, ProfileEmbeddingProvider(profiles))

    with embedding_server() as (endpoint, calls):
        profiles.save('embed', {'endpoint': endpoint, 'provider': 'ollama', 'model': 'fixture', 'variant': 'standard'})
        with profiles.db.get_connection() as conn:
            stored = json.loads(conn.execute('SELECT config_json FROM model_profiles WHERE id=?', ('embed',)).fetchone()[0])
            stored['endpoint'] = endpoint + '?'
            conn.execute('UPDATE model_profiles SET config_json=? WHERE id=?', (json.dumps(stored), 'embed'))

        with pytest.raises(ValueError, match='model server URL'):
            await knowledge.ingest('project', 'embed', 'source', 'Example document')

    assert calls == []
    assert knowledge.list_documents('project') == []


@pytest.mark.asyncio
@pytest.mark.parametrize('update', [{'model': 'replacement'}, {'disabled': True}])
async def test_knowledge_rejects_profile_changes_while_waiting_for_model_capacity(tmp_path, monkeypatch, update):
    profiles = ModelProfiles(Database(tmp_path / 'profiles.db'), tmp_path / 'vault')
    knowledge = service(tmp_path, ProfileEmbeddingProvider(profiles))
    capacity = ModelCapacity()
    monkeypatch.setattr('backend.models.capacity.capacity', capacity)
    with embedding_server() as (endpoint, calls):
        config = {'endpoint': endpoint, 'provider': 'ollama', 'model': 'fixture', 'variant': 'standard'}
        candidate = profiles.save('embed', config)
        async with capacity.acquire([candidate]):
            pending = asyncio.create_task(knowledge.ingest('project', 'embed', 'source', 'Example document'))
            await asyncio.sleep(0)
            profiles.save('embed', {**config, **update})
        with pytest.raises(ValueError, match='changed or was disabled'):
            await asyncio.wait_for(pending, timeout=5)
    assert calls == []
    assert knowledge.list_documents('project') == []
    assert capacity.status(profiles.list())[0]['active'] == 0


@pytest.mark.asyncio
async def test_knowledge_stops_multibatch_ingest_when_the_profile_destination_changes(tmp_path, monkeypatch):
    monkeypatch.setattr('backend.models.capacity.require_local_headroom', lambda profile: None)
    profiles = ModelProfiles(Database(tmp_path / 'profiles.db'), tmp_path / 'vault')
    knowledge = service(tmp_path, ProfileEmbeddingProvider(profiles))
    config = {'provider': 'ollama', 'model': 'fixture', 'variant': 'standard'}

    with embedding_server() as (replacement, replacement_calls):
        def replace_profile():
            profiles.save('embed', {**config, 'endpoint': replacement})

        with embedding_server(after_request=replace_profile) as (endpoint, original_calls):
            profiles.save('embed', {**config, 'endpoint': endpoint})
            with pytest.raises(ValueError, match='changed'):
                await knowledge.ingest('project', 'embed', 'source', 'Example document. ' * 700)

    assert len(original_calls) == 1
    assert len(original_calls[0][2]) == 16
    assert replacement_calls == []
    assert knowledge.list_documents('project') == []
    with knowledge.db.get_connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM knowledge_chunks').fetchone()[0] == 0


def test_discord_import_stops_before_next_document_when_profile_changes(tmp_path, monkeypatch):
    monkeypatch.setattr('backend.models.capacity.require_local_headroom', lambda profile: None)
    from backend.security.http_auth import require_owner

    profiles = ModelProfiles(Database(tmp_path / 'profiles.db'), tmp_path / 'vault')
    knowledge = service(tmp_path, ProfileEmbeddingProvider(profiles))
    config = {'provider': 'ollama', 'model': 'fixture', 'variant': 'standard'}
    monkeypatch.setattr(knowledge_api, 'service', knowledge)
    app = FastAPI()
    app.include_router(knowledge_api.router)
    app.dependency_overrides[require_owner] = lambda: 'owner'
    payload = {'profile': 'embed', 'allowed_channel_ids': ['2'], 'export_json': json.dumps({
        'messages': [
            {'id': str(index), 'channel_id': '2', 'author_id': '3', 'timestamp': 'now', 'content': text}
            for index, text in enumerate(['First example', 'Second example'], start=1)
        ],
    })}

    with embedding_server() as (replacement, replacement_calls), embedding_server() as (endpoint, original_calls):
        profiles.save('embed', {**config, 'endpoint': endpoint})
        knowledge.events = SimpleNamespace(publish=lambda *_: profiles.save('embed', {**config, 'endpoint': replacement}))
        with TestClient(app) as client:
            preview = client.post('/knowledge/project/discord/preview', json=payload)
            assert preview.status_code == 200
            reviewed = {**payload, 'checksum': preview.json()['checksum']}
            assert client.post('/knowledge/project/discord/import', json=reviewed).status_code == 400

    assert original_calls == [('/api/embed', 'fixture', ['First example'])]
    assert replacement_calls == []
    assert [doc['source'] for doc in knowledge.list_documents('project')] == ['discord:channel:2:message:1']


@pytest.mark.asyncio
async def test_vectors_persist_rank_and_never_cross_scope(tmp_path):
    knowledge = service(tmp_path)
    cats = await knowledge.ingest('project-a', 'embed', 'cats.md', 'Cats like warm places.')
    await knowledge.ingest('project-a', 'embed', 'ocean.md', 'Waves are water.')
    await knowledge.ingest('private', 'embed', 'secret.md', 'Cats are secret.')
    restored = service(tmp_path)
    hits = await restored.search('project-a', 'embed', 'cat', 2)
    assert hits[0]['source'] == 'cats.md'
    assert hits[0]['score'] == 1.0
    assert hits[0]['citation'] == f"knowledge:{cats['document_id']}:0"
    assert len(hits) == 2
    assert not await restored.search('empty', 'embed', 'cat')
    with pytest.raises(KeyError):
        restored.delete('private', cats['document_id'])
    restored.delete('project-a', cats['document_id'])
    assert len(restored.list_documents('project-a')) == 1
    with restored.db.get_connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM knowledge_chunks WHERE document_id=?', (cats['document_id'],)).fetchone()[0] == 0


@pytest.mark.parametrize('vector', [[], [0, 0], [float('nan')], [float('inf')], [True], ['1']])
def test_invalid_vectors(vector):
    with pytest.raises(ValueError):
        validate_vector(vector)


@pytest.mark.asyncio
async def test_failed_or_changed_embedding_never_partially_persists(tmp_path):
    provider = Embeddings()
    knowledge = service(tmp_path, provider)
    async def bad(profile, texts):
        return [[1, 0], [1, 0, 0]][:len(texts)]
    provider.embed = bad
    with pytest.raises(ValueError):
        await knowledge.ingest('project', 'embed', 'bad', 'x' * 1500)
    assert knowledge.list_documents('project') == []
    provider = Embeddings()
    knowledge = service(tmp_path, provider)
    await knowledge.ingest('project', 'embed', 'good', 'cats')
    provider.version = 'v2'
    assert await knowledge.search('project', 'embed', 'cats') == []


@pytest.mark.asyncio
async def test_bounds_and_search_dimension_validation(tmp_path):
    provider = Embeddings()
    knowledge = service(tmp_path, provider)
    with pytest.raises(ValueError):
        await knowledge.ingest('../scope', 'embed', 'source', 'text')
    with pytest.raises(ValueError):
        await knowledge.ingest('scope', 'embed', 'source', 'x' * 262145)
    await knowledge.ingest('scope', 'embed', 'source', 'cat')
    async def changed(profile, texts):
        return [[1, 0, 0]]
    provider.embed = changed
    with pytest.raises(ValueError):
        await knowledge.search('scope', 'embed', 'cat')


def test_knowledge_api_requires_owner(tmp_path):
    knowledge_api.initialize(Database(tmp_path / 'api.db'), Embeddings())
    app = FastAPI()
    app.include_router(knowledge_api.router)
    with TestClient(app) as client:
        assert client.get('/knowledge/project/documents').status_code in (401, 403)
    from backend.security.http_auth import require_owner
    app.dependency_overrides[require_owner] = lambda: 'owner'
    with TestClient(app) as client:
        response = client.post('/knowledge/project/documents', json={'profile':'embed', 'source':'cats.md', 'text':'Cats are nice'})
        assert response.status_code == 200
        result = client.post('/knowledge/project/search', json={'profile':'embed', 'query':'cat'})
        assert result.status_code == 200 and result.json()[0]['source'] == 'cats.md'


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv('KINGDOM_LIVE_EMBEDDING_TEST') != '1', reason='Opt-in installed local all-minilm integration')
async def test_real_local_embedding_ranking_and_scoped_delete(tmp_path):
    db = Database(tmp_path / 'live.db')
    profiles = ModelProfiles(db, tmp_path / 'vault')
    profiles.save('embedding-test', {'endpoint':'http://127.0.0.1:11434', 'model':'all-minilm',
        'provider':'ollama', 'variant':'standard', 'computer_id':'this-pc', 'max_parallel':1})
    knowledge = EmbeddingKnowledge(db, ProfileEmbeddingProvider(profiles))
    cats = await knowledge.ingest('garden', 'embedding-test', 'cats.md', 'Cats are domestic animals that purr and chase mice.')
    await knowledge.ingest('garden', 'embedding-test', 'ocean.md', 'Ocean waves move across salty seawater.')
    await knowledge.ingest('other', 'embedding-test', 'private.md', 'Cats are private in this other scope.')
    hits = await knowledge.search('garden', 'embedding-test', 'What animals purr?', 2)
    assert cats['dimension'] == 384
    assert hits[0]['source'] == 'cats.md'
    assert len(hits) == 2 and all(hit['source'] != 'private.md' for hit in hits)
    knowledge.delete('garden', cats['document_id'])
    assert len(knowledge.list_documents('garden')) == 1

 
@pytest.mark.asyncio
async def test_embedding_refuses_local_memory_pressure_before_network_and_releases_capacity(tmp_path, monkeypatch):
    from backend.models.capacity import ModelCapacity
    from backend.runtime.agent_activity import AgentRejection

    profiles = ModelProfiles(Database(tmp_path / 'profiles.db'), tmp_path / 'vault')
    knowledge = service(tmp_path, ProfileEmbeddingProvider(profiles))
    slots = ModelCapacity()
    monkeypatch.setattr('backend.models.capacity.capacity', slots)

    def reject_pressure(profile):
        raise AgentRejection('model_resource_pressure')

    monkeypatch.setattr('backend.models.capacity.require_local_headroom', reject_pressure)
    with embedding_server() as (endpoint, calls):
        profiles.save('embed', {
            'endpoint': endpoint, 'provider': 'ollama',
            'model': 'fixture', 'variant': 'standard',
        })
        with pytest.raises(AgentRejection) as error:
            await knowledge.ingest('project', 'embed', 'source', 'Example document')
        assert error.value.code == 'model_resource_pressure'
        assert calls == []
        assert slots.status(profiles.list())[0]['active'] == 0
