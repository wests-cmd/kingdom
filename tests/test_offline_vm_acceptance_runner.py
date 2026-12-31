"""Unit tests for the offline VM preflight; these do not themselves prove a VM is offline."""
from scripts.run_offline_vm_acceptance import validate_offline_preconditions


def test_loopback_only_guest_without_default_routes_is_accepted():
    links = [
        {"ifname": "lo", "flags": ["LOOPBACK", "UP", "LOWER_UP"], "operstate": "UNKNOWN"},
        {"ifname": "enp0s3", "flags": ["BROADCAST", "MULTICAST"], "operstate": "DOWN"},
    ]
    assert validate_offline_preconditions(links, "", "", {}) == []


def test_active_non_loopback_interface_blocks_offline_run():
    links = [
        {"ifname": "lo", "flags": ["LOOPBACK", "UP"], "operstate": "UNKNOWN"},
        {"ifname": "enp0s3", "flags": ["BROADCAST", "MULTICAST", "UP", "LOWER_UP"], "operstate": "UP"},
    ]
    errors = validate_offline_preconditions(links, "", "", {})
    assert any("non-loopback interface is active" in error for error in errors)


def test_ipv4_and_ipv6_default_routes_both_block_offline_run():
    links = [{"ifname": "lo", "flags": ["LOOPBACK", "UP"], "operstate": "UNKNOWN"}]
    errors = validate_offline_preconditions(
        links, "default via 192.0.2.1 dev eth0", "default via fe80::1 dev eth0", {}
    )
    assert "IPv4 default route exists" in errors
    assert "IPv6 default route exists" in errors


def test_proxy_environment_blocks_offline_run():
    links = [{"ifname": "lo", "flags": ["LOOPBACK", "UP"], "operstate": "UNKNOWN"}]
    errors = validate_offline_preconditions(links, "", "", {"https_proxy": "http://proxy.invalid"})
    assert any("proxy environment variable is set" in error for error in errors)


def test_missing_loopback_blocks_offline_run():
    errors = validate_offline_preconditions([], "", "", {})
    assert "loopback interface 'lo' was not found" in errors
