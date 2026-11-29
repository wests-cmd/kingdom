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
