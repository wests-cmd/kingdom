import httpx
import pytest
from sdk.kingdom_sdk import KingdomSDK


def test_sdk_uses_explicit_owner_auth_and_csrf_header():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"running": False})

    sdk = KingdomSDK(
        owner_token="controlled-test-credential-not-a-real-owner",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert sdk.get_status() == {"running": False}
        assert requests[0].headers["Authorization"] == "Bearer controlled-test-credential-not-a-real-owner"
        assert requests[0].headers["X-Kingdom-Request"] == "1"
    finally:
        sdk.close()


@pytest.mark.parametrize("address", [
    "http://example.com",
    "https://user:password@example.com",
    "https://@example.com",
    "https://example.com/?token=secret",
    "https://example.com?",
    "https://example.com#",
    "https://example.com:0",
    "https://example.com:",
    "https://example.com:65536",
    "https://example.com/a b",
    "https://example.com/a\\\\b",
    "ftp://example.com",
])
@pytest.mark.parametrize("owner_token", [None, "controlled-test-credential-not-a-real-owner"])
def test_sdk_refuses_unsafe_owner_credential_destinations(address, owner_token):
    with pytest.raises(ValueError):
        KingdomSDK(address, owner_token=owner_token)


def test_sdk_pins_http_localhost_and_preserves_https_hostname():
    local = KingdomSDK("http://localhost:8000/api/")
    try:
        assert local.base_url == "http://127.0.0.1:8000/api"
    finally:
        local.close()

    secure = KingdomSDK("https://localhost:8443")
    try:
        assert secure.base_url == "https://localhost:8443"
    finally:
        secure.close()


@pytest.mark.parametrize("address", ["http://example.com", "http://192.0.2.10:8000", "http://localhost.attacker.invalid:8000"])
def test_sdk_refuses_remote_plain_http_without_owner_credentials(address):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"running": False}))
    with pytest.raises(ValueError, match="Remote Kingdom endpoints require HTTPS"):
        KingdomSDK(address, transport=transport)


def test_sdk_allows_remote_https_without_owner_credentials():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"running": False}))
    sdk = KingdomSDK("https://kingdom.example.invalid", transport=transport)
    try:
        assert sdk.get_status() == {"running": False}
    finally:
        sdk.close()


def test_sdk_does_not_inherit_ambient_proxy_or_tls_environment(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/kingdom-sdk-ca.pem")
    monkeypatch.setenv("SSL_CERT_DIR", "/nonexistent/kingdom-sdk-ca-dir")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"running": False}))
    sdk = KingdomSDK("https://kingdom.example.invalid", transport=transport)
    try:
        assert sdk.client._trust_env is False
        assert sdk.get_status() == {"running": False}
    finally:
        sdk.close()
