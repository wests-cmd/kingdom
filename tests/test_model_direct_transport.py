import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest

from backend.integrations.ollama.client import OllamaClient


def test_legacy_ollama_ignores_proxies_and_refuses_redirects(monkeypatch, tmp_path):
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
    for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        monkeypatch.setenv(key, 'http://127.0.0.1:1')
    for key in ('NO_PROXY', 'no_proxy'):
        monkeypatch.setenv(key, '')
    keylog = tmp_path / 'legacy-ollama-tls-keys.log'
    monkeypatch.setenv('SSLKEYLOGFILE', str(keylog))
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
        assert not keylog.exists()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


@pytest.mark.parametrize('endpoint', [
    'http://192.0.2.2:11434', 'http://model.example', 'ftp://model.example',
    'https://user:pass@model.example', 'https://@model.example',
    'https://model.example?token=fictional', 'https://model.example#fragment',
    'https://model.example:65536', 'https://model.example:0', 'https://model.example:',
    'http://127.0.0.1:', 'https://model.example\\\\bad',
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


def test_http_localhost_is_normalized_to_numeric_loopback():
    from backend.models.profiles import normalize_model_endpoint
    assert normalize_model_endpoint('http://localhost:11434') == 'http://127.0.0.1:11434'
    assert normalize_model_endpoint('http://localhost:11434/v1/') == 'http://127.0.0.1:11434/v1'
    # HTTPS retains the hostname so TLS SAN verification remains meaningful.
    assert normalize_model_endpoint('https://localhost:11434') == 'https://localhost:11434'


def test_model_profile_save_canonicalizes_localhost(tmp_path):
    from backend.models.profiles import ModelProfiles
    from backend.storage.db import Database
    profiles = ModelProfiles(Database(tmp_path / 'profiles.db'), tmp_path / 'vault')
    saved = profiles.save('local', {
        'endpoint': 'http://localhost:11434', 'provider': 'ollama',
        'model': 'installed-fixture', 'variant': 'standard',
    })
    assert saved['endpoint'] == 'http://127.0.0.1:11434'


def test_stored_profile_policy_is_rechecked_before_generation(monkeypatch):
    from backend.models.service import ModelService
    profile = {
        'id': 'legacy', 'updated_at': 1.0, 'provider': 'ollama',
        'endpoint': 'http://model.example:11434', 'model': 'installed-fixture',
        'api_key': '', 'context_characters': 24000, 'timeout_seconds': 30,
    }

    def forbidden(*args, **kwargs):
        pytest.fail('A retained unsafe profile must fail before opening a network client')

    monkeypatch.setattr(httpx, 'AsyncClient', forbidden)
    with pytest.raises(ValueError, match='Remote model servers require HTTPS'):
        asyncio.run(ModelService()._generate_connection('fixture prompt', profile, []))


def test_availability_rejects_unsafe_retained_profile_before_network(monkeypatch):
    from backend.models.selection import availability
    profile = {
        'id': 'legacy', 'provider': 'ollama',
        'endpoint': 'http://model.example:11434', 'model': 'installed-fixture',
        'api_key': '',
    }

    def forbidden(*args, **kwargs):
        pytest.fail('Unsafe retained profiles must not be probed')

    monkeypatch.setattr(httpx, 'AsyncClient', forbidden)
    assert asyncio.run(availability(profile)) == {'available': False, 'retryable': False}


@pytest.mark.asyncio
async def test_chat_rejects_unsafe_retained_profile_before_network(monkeypatch):
    from contextlib import asynccontextmanager
    from backend.models import profiles as profile_module
    from backend.models.service import ModelService

    profile = {
        'id': 'legacy', 'updated_at': 1.0, 'provider': 'ollama',
        'endpoint': 'http://model.example:11434', 'model': 'installed-fixture',
        'api_key': '', 'context_characters': 24000, 'timeout_seconds': 30,
    }

    class StoredProfiles:
        def __init__(self, database):
            pass
        def list(self):
            return [dict(profile)]
        def get(self, ident, credential=False):
            return dict(profile)

    class Capacity:
        @asynccontextmanager
        async def acquire(self, candidates, server_profiles=None):
            yield candidates[0]

    def forbidden(*args, **kwargs):
        pytest.fail('Unsafe retained profiles must fail before chat network I/O')

    monkeypatch.setattr(profile_module, 'ModelProfiles', StoredProfiles)
    monkeypatch.setattr('backend.models.capacity.capacity', Capacity())
    monkeypatch.setattr(httpx, 'AsyncClient', forbidden)

    with pytest.raises(ValueError, match='Remote model servers require HTTPS'):
        await ModelService().chat('legacy', {'messages': [{'role': 'user', 'content': 'fixture'}]})


def test_private_ca_is_revalidated_before_model_transport():
    from backend.models.profiles import validate_model_profile_transport
    with pytest.raises(ValueError, match='requires an HTTPS endpoint'):
        validate_model_profile_transport({
            'endpoint': 'http://127.0.0.1:11434', 'ca_certificate': 'fixture-ca',
        })
    with pytest.raises(ValueError, match='Invalid model server CA certificate'):
        validate_model_profile_transport({
            'endpoint': 'https://model.example', 'ca_certificate': 'not a certificate',
        })


def test_default_model_tls_does_not_load_ambient_openssl_ca_paths(monkeypatch, tmp_path):
    import ssl
    from backend.models.profiles import model_tls_context

    keylog = tmp_path / 'ambient-tls-keys.log'
    monkeypatch.setenv('SSL_CERT_FILE', '/untrusted/ambient-roots.pem')
    monkeypatch.setenv('SSL_CERT_DIR', '/untrusted/ambient-roots')
    monkeypatch.setenv('SSLKEYLOGFILE', str(keylog))

    def forbidden(*_args, **_kwargs):
        pytest.fail('Model TLS must not call create_default_context or inherit SSL environment')

    monkeypatch.setattr(ssl, 'create_default_context', forbidden)
    context = model_tls_context({})
    assert isinstance(context, ssl.SSLContext)
    assert context.check_hostname is True
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert context.keylog_filename is None
    assert context.get_ca_certs()
    assert not keylog.exists()


def test_private_model_ca_uses_explicit_certifi_bundle_not_ambient_paths(monkeypatch):
    import certifi
    import ssl
    from backend.models.profiles import model_tls_context

    monkeypatch.setenv('SSL_CERT_FILE', '/untrusted/ambient-roots.pem')
    monkeypatch.setenv('SSL_CERT_DIR', '/untrusted/ambient-roots')
    monkeypatch.setenv('SSLKEYLOGFILE', '/untrusted/ambient-tls-keys.log')
    monkeypatch.setattr(certifi, 'where', lambda: '/explicit/certifi-ca.pem')
    calls = []

    class FakeContext:
        def __init__(self, protocol):
            self.protocol = protocol

        def load_verify_locations(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(ssl, 'SSLContext', FakeContext)
    context = model_tls_context({'ca_certificate': 'owner-configured-ca'})
    assert context.protocol == ssl.PROTOCOL_TLS_CLIENT
    assert context.check_hostname is True
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2
    assert context.keylog_filename is None
    assert calls == [{'cafile': '/explicit/certifi-ca.pem', 'cadata': 'owner-configured-ca'}]


def test_model_tls_ignores_ambient_ca_but_accepts_owner_configured_private_ca(tmp_path, monkeypatch):
    import ipaddress
    import ssl
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    import certifi
    from backend.models.service import ModelService

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'fixture-model')])
    now = datetime.now(timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([
            x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256()))
    certificate_pem = certificate.public_bytes(serialization.Encoding.PEM).decode()
    key_pem = key.private_bytes(serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption())
    cert_path, key_path = tmp_path / 'ambient-ca.pem', tmp_path / 'server-key.pem'
    cert_path.write_text(certificate_pem, encoding='ascii')
    key_path.write_bytes(key_pem)
    (tmp_path / 'empty-ca-dir').mkdir()
    monkeypatch.setenv('SSL_CERT_FILE', str(cert_path))
    monkeypatch.setenv('SSL_CERT_DIR', str(tmp_path / 'empty-ca-dir'))
    keylog = tmp_path / 'ambient-tls-keys.log'

    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            calls.append(self.path)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"response":"fixture answer","done":true,"prompt_eval_count":1,"eval_count":1}')

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    # This fixture server does not authenticate clients. Use the secure default
    # server context and pin its protocol floor before accepting a socket.
    # The test deliberately sets SSLKEYLOGFILE, so clear context key logging:
    # only the model client's behavior is under test.
    tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.keylog_filename = None
    assert tls.verify_mode == ssl.CERT_NONE
    # create_default_context snapshots SSLKEYLOGFILE at construction time.
    # Expose the ambient variable only after creating the fixture server context;
    # the model client under test must still see it.
    monkeypatch.setenv('SSLKEYLOGFILE', str(keylog))
    assert not keylog.exists()
    tls.load_cert_chain(str(cert_path), str(key_path))
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    profile = {'id': 'fixture', 'provider': 'ollama',
        'endpoint': f'https://127.0.0.1:{server.server_port}',
        'model': 'tiny', 'api_key': '', 'context_characters': 24000,
        'timeout_seconds': 30}

    async def run():
        # A process environment variable alone must not make this certificate trusted.
        with pytest.raises(httpx.ConnectError):
            await ModelService()._generate_connection('fixture prompt', profile, [])
        assert calls == []
        # The same certificate is accepted only after the owner pins it in the profile.
        result = await ModelService()._generate_connection(
            'fixture prompt', {**profile, 'ca_certificate': certificate_pem}, [])
        assert result['text'] == 'fixture answer'
        assert calls == ['/api/generate']
        assert not keylog.exists()

    try:
        asyncio.run(run())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


def test_legacy_openai_compatible_uses_explicit_tls_and_no_environment_proxy(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            calls.append(self.path)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"choices":[{"message":{"content":"fixture answer"}}],"usage":{"prompt_tokens":1,"completion_tokens":1}}')

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    keylog = tmp_path / 'legacy-openai-tls-keys.log'
    monkeypatch.setenv('SSLKEYLOGFILE', str(keylog))
    monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:1')
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:1')
    monkeypatch.setenv('ALL_PROXY', 'http://127.0.0.1:1')
    monkeypatch.setenv('NO_PROXY', '')
    real_client = httpx.AsyncClient
    captured = []

    def client_factory(*args, **kwargs):
        captured.append(kwargs)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, 'AsyncClient', client_factory)
    monkeypatch.setenv('KINGDOM_OPENAI_COMPATIBLE_URL', f'http://127.0.0.1:{server.server_port}')
    monkeypatch.setenv('KINGDOM_OPENAI_COMPATIBLE_API_KEY', 'fictional-key')

    async def run():
        from backend.models.service import ModelService
        result = await ModelService()._generate_openai_compatible('fixture-model', 'fixture prompt')
        assert result.text == 'fixture answer'

    try:
        asyncio.run(run())
        assert calls == ['/chat/completions']
        assert len(captured) == 1
        assert captured[0]['trust_env'] is False
        assert captured[0]['follow_redirects'] is False
        assert isinstance(captured[0]['verify'], __import__('ssl').SSLContext)
        assert captured[0]['verify'].keylog_filename is None
        assert not keylog.exists()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)
