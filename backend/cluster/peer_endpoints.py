"""SSRF-aware peer endpoint validation.

Public HTTPS peers are permitted. Private networks and DNS names require an
explicit operator allowlist because peer enrollment must not become a general
purpose server-side request proxy. HTTP is restricted to loopback.
"""
import ipaddress
import os
from urllib.parse import urlsplit


def _allowed_hosts():
    return {
        item.strip().lower().rstrip('.')
        for item in os.environ.get('KINGDOM_PEER_ALLOWED_HOSTS', '').split(',')
        if item.strip()
    }


def _allowed_networks():
    networks = []
    for item in os.environ.get('KINGDOM_PEER_ALLOWED_NETWORKS', '').split(','):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            raise ValueError('KINGDOM_PEER_ALLOWED_NETWORKS contains an invalid CIDR') from None
    return networks


def _valid_hostname(host):
    if not host or len(host) > 253 or host.startswith('.') or host.endswith('.'):
        return False
    for label in host.split('.'):
        if (not 1 <= len(label) <= 63 or not label[0].isalnum() or not label[-1].isalnum()
                or any(not (char.isalnum() or char == '-') for char in label)):
            return False
    return True


def _host_is_allowed(host):
    allowed = _allowed_hosts()
    if host in allowed:
        return True
    return any(
        item.startswith('*.') and host.endswith(item[1:])
        or item.startswith('.') and host.endswith(item) and host != item[1:]
        for item in allowed
    )


def endpoint(value):
    if (not isinstance(value, str) or not value or len(value) > 500
            or any(char.isspace() or ord(char) < 32 or char == '\\' for char in value)):
        raise ValueError('Use a bounded peer base URL without whitespace or backslashes')
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ValueError('Invalid peer base URL or port') from None
    if (parsed.scheme not in {'https', 'http'} or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in {'', '/'}
            or (port is not None and not 1 <= port <= 65535)):
        raise ValueError('Use the other Kingdom base URL without credentials, query or path')

    host = parsed.hostname.lower().rstrip('.')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            host = host.encode('idna').decode('ascii').lower()
        except UnicodeError:
            raise ValueError('Peer host is invalid') from None
        if not _valid_hostname(host) or not _host_is_allowed(host):
            raise ValueError(
                'Peer DNS names must be explicitly listed in KINGDOM_PEER_ALLOWED_HOSTS'
            )
        loopback = host == 'localhost'
    else:
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        loopback = address.is_loopback
        if (address.is_link_local or address.is_multicast or address.is_unspecified
                or (address.is_reserved and not loopback)):
            raise ValueError('Link-local, multicast, reserved and unspecified peer addresses are blocked')
        allowed_private = any(address.version == network.version and address in network
                              for network in _allowed_networks())
        if not (address.is_global or address.is_loopback or allowed_private):
            raise ValueError(
                'Private peer IPs require an explicit KINGDOM_PEER_ALLOWED_NETWORKS CIDR'
            )
    if parsed.scheme == 'http' and not loopback:
        raise ValueError('Remote Kingdoms require HTTPS')
    return value.rstrip('/')
