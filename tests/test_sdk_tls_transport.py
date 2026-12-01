import ipaddress
import json
import ssl
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from sdk.kingdom_sdk import KingdomSDK


def _write_loopback_ca(tmp_path: Path):
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Kingdom SDK Test CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=None,
                decipher_only=None,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )

    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    server_cert = (
        x509.CertificateBuilder()
        .subject_name(server_name)
        .issuer_name(ca_name)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    ca_path = tmp_path / "owner-ca.pem"
    cert_path = tmp_path / "server.pem"
    key_path = tmp_path / "server.key"
    ca_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    cert_path.write_bytes(server_cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        server_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return ca_path, cert_path, key_path


def test_sdk_uses_explicit_tls_context_over_real_loopback_https_without_key_logging(
    monkeypatch, tmp_path
):
    ca_path, cert_path, key_path = _write_loopback_ca(tmp_path)
    keylog_path = tmp_path / "ambient-session-keys.log"
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "missing-ambient-ca.pem"))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path / "missing-ambient-ca-dir"))
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")

    class Handler(BaseHTTPRequestHandler):
        received_authorization = None

        def do_GET(self):
            self.server.received_authorization = self.headers.get("Authorization")
            body = json.dumps({"running": False}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            return

    # This fixture server does not authenticate clients. Use the secure default
    # server context, pin TLS 1.2 before listening, and clear ambient key logging.
    server_tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    server_tls.minimum_version = ssl.TLSVersion.TLSv1_2
    server_tls.keylog_filename = None
    assert server_tls.verify_mode == ssl.CERT_NONE
    # Create the local server before exposing SSLKEYLOGFILE; only the SDK client
    # under test should observe this ambient key-log setting.
    monkeypatch.setenv("SSLKEYLOGFILE", str(keylog_path))
    assert not keylog_path.exists()
    server_tls.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.socket = server_tls.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    sdk = None
    try:
        sdk = KingdomSDK(
            f"https://127.0.0.1:{server.server_port}",
            owner_token="loopback-test-owner",
            ca_bundle=ca_path,
        )
        assert sdk.get_status() == {"running": False}
        assert server.received_authorization == "Bearer loopback-test-owner"
        assert sdk._tls_context.minimum_version >= ssl.TLSVersion.TLSv1_2
        assert sdk._tls_context.verify_mode == ssl.CERT_REQUIRED
        assert sdk._tls_context.check_hostname is True
        assert sdk._tls_context.keylog_filename is None
        assert not keylog_path.exists()
    finally:
        if sdk is not None:
            sdk.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
