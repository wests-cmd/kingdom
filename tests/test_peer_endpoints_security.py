import pytest

from backend.cluster.peer_endpoints import endpoint


def test_public_literal_peer_is_allowed_without_ambient_dns_or_proxy():
    assert endpoint('https://8.8.8.8:8443') == 'https://8.8.8.8:8443'


def test_loopback_is_the_only_http_peer_target():
    assert endpoint('http://127.0.0.1:8000') == 'http://127.0.0.1:8000'
    assert endpoint('https://[::1]:8443') == 'https://[::1]:8443'
    with pytest.raises(ValueError):
        endpoint('http://10.0.0.2:8000')


def test_private_network_requires_operator_cidr_allowlist(monkeypatch):
    monkeypatch.delenv('KINGDOM_PEER_ALLOWED_NETWORKS', raising=False)
    with pytest.raises(ValueError, match='KINGDOM_PEER_ALLOWED_NETWORKS'):
        endpoint('https://172.28.77.64:8443')
    monkeypatch.setenv('KINGDOM_PEER_ALLOWED_NETWORKS', '172.28.77.0/24,100.64.0.0/10')
    assert endpoint('https://172.28.77.64:8443') == 'https://172.28.77.64:8443'
    assert endpoint('https://100.85.1.10:443') == 'https://100.85.1.10:443'


def test_peer_dns_name_requires_exact_or_suffix_operator_allowlist(monkeypatch):
    monkeypatch.delenv('KINGDOM_PEER_ALLOWED_HOSTS', raising=False)
    with pytest.raises(ValueError, match='KINGDOM_PEER_ALLOWED_HOSTS'):
        endpoint('https://untrusted.example')
    monkeypatch.setenv('KINGDOM_PEER_ALLOWED_HOSTS', '*.tailnet.example,.corp.example')
    assert endpoint('https://node.tailnet.example:443') == 'https://node.tailnet.example:443'
    assert endpoint('https://kingdom.corp.example') == 'https://kingdom.corp.example'


@pytest.mark.parametrize('url', [
    'https://169.254.169.254/latest/meta-data/',
    'https://169.254.1.1',
    'https://224.0.0.1',
    'https://0.0.0.0',
    'https://user:pass@example.com',
    'https://example.com/path',
    'https://example.com?next=internal',
    'https://example.com#fragment',
    'http://public.example',
    'file:///etc/passwd',
    'https://example.com:0',
    'https://example.com:99999',
])
def test_unsafe_or_non_origin_destinations_are_rejected(url):
    with pytest.raises(ValueError):
        endpoint(url)


def test_link_local_stays_blocked_even_when_operator_allows_that_network(monkeypatch):
    monkeypatch.setenv('KINGDOM_PEER_ALLOWED_NETWORKS', '169.254.0.0/16')
    with pytest.raises(ValueError):
        endpoint('https://169.254.169.254')
