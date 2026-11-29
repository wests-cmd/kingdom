import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from backend.integrations.ollama.client import OllamaClient


def test_legacy_ollama_ignores_proxies_and_refuses_redirects(monkeypatch):
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            calls.append(('GET', self.path))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"models":[{"name":"tiny"}]}')
        def do_POST(self):
            calls.append(('POST', self.path))
            # Drain the request before closing; unread bytes can cause TCP resets on macOS.
            body = self.rfile.read(int(self.headers['Content-Length']))
            assert b'fictional fixture' in body
            self.send_response(307)
            self.send_header('Content-Length', '0')
            self.send_header('Location', 'http://127.0.0.1:1/forbidden')
            self.end_headers()
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    for key in ('HTTP_PROXY', 'ALL_PROXY', 'http_proxy', 'all_proxy'):
        monkeypatch.setenv(key, 'http://127.0.0.1:1')
    for key in ('NO_PROXY', 'no_proxy'):
        monkeypatch.setenv(key, '')
    async def run():
        client = OllamaClient(f'http://127.0.0.1:{server.server_port}')
        assert await client.health() == {'available': True, 'models': ['tiny']}
        with pytest.raises(httpx.HTTPStatusError) as error:
            await client.generate('tiny', 'fictional fixture')
        assert error.value.response.status_code == 307
        with pytest.raises(httpx.HTTPStatusError):
            async for _ in client.stream('tiny', 'fictional fixture'):
                pytest.fail('redirect must not stream')
    try:
        asyncio.run(run())
        assert calls == [('GET', '/api/tags'), ('POST', '/api/generate'), ('POST', '/api/generate')]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


@pytest.mark.parametrize('endpoint', [
    'http://192.0.2.2:11434', 'http://model.example', 'ftp://model.example',
    'https://user:pass@model.example', 'https://@model.example',
    'https://model.example?token=fictional', 'https://model.example#fragment',
    'https://model.example:65536', 'https://model.example\\\\bad',
])
def test_legacy_endpoints_reject_before_network(endpoint, monkeypatch):
    from backend.models.service import ModelService

    def forbidden(*args, **kwargs):
        pytest.fail('Unsafe endpoint must not open a network client')

    monkeypatch.setattr(httpx, 'AsyncClient', forbidden)
    monkeypatch.setenv('KINGDOM_OPENAI_COMPATIBLE_URL', endpoint)
    monkeypatch.setenv('KINGDOM_OPENAI_COMPATIBLE_API_KEY', 'fictional-key')

    async def run():
        client = OllamaClient(endpoint)
        assert await client.health() == {'available': False, 'models': []}
        with pytest.raises(ValueError):
            await client.generate('tiny', 'fixture')
        with pytest.raises(ValueError):
            async for _ in client.stream('tiny', 'fixture'):
                pytest.fail('Unsafe endpoint must not stream')
        with pytest.raises(ValueError):
            await ModelService()._generate_openai_compatible('tiny', 'fixture')

    asyncio.run(run())


@pytest.mark.parametrize('endpoint', [
    'http://127.0.0.1:11434', 'http://[::1]:11434', 'http://localhost:11434',
    'https://model.example/v1',
])
def test_owner_model_endpoint_transport_compatibility(endpoint):
    from backend.models.profiles import validate_model_endpoint
    assert validate_model_endpoint(endpoint).hostname
