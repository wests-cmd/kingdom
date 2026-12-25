import hashlib
import httpx
import json
import re
import ssl
import threading
from pathlib import Path
import certifi
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlsplit, urlunsplit


MAX_PENDING_DIRECT_SUBMISSIONS = 64
ADMISSION_KEY = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")


def _build_tls_context(ca_bundle: str | Path | None = None) -> ssl.SSLContext:
    """Build a verified TLS context without ambient CA or key-log environment."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=certifi.where())
    if ca_bundle is not None:
        bundle = Path(ca_bundle).expanduser()
        if not bundle.is_file():
            raise ValueError("Owner CA bundle must be an existing PEM file")
        context.load_verify_locations(cafile=str(bundle))
    # ssl.create_default_context() implicitly honours SSLKEYLOGFILE on Python
    # versions that support it. Constructing the context directly and explicitly
    # clearing this field prevents TLS session secrets from being written.
    context.keylog_filename = None
    return context


class KingdomSDK:

    def __init__(self, base_url: str = "http://localhost:8000", *, owner_token: str | None = None,
                 ca_bundle: str | Path | None = None,
                 transport: httpx.BaseTransport | None = None):
        if not isinstance(base_url, str) or any(ord(char) <= 32 or ord(char) == 127 or char == "\\" for char in base_url):
            raise ValueError("Use a valid Kingdom server URL without embedded credentials")
        self.base_url = base_url.rstrip('/')
        try:
            parts = urlsplit(self.base_url)
            port = parts.port
        except ValueError:
            raise ValueError("Use a valid Kingdom server URL without embedded credentials") from None
        if (parts.scheme not in {"http", "https"} or not parts.hostname
                or parts.username is not None or parts.password is not None
                or "?" in self.base_url or "#" in self.base_url
                or port == 0 or parts.netloc.endswith(":")):
            raise ValueError("Use a valid Kingdom server URL without embedded credentials")
        if parts.scheme == "http" and parts.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Remote Kingdom endpoints require HTTPS")
        if parts.scheme == "http" and parts.hostname == "localhost":
            # Do not let a hosts-file or resolver override turn an HTTP loopback
            # endpoint into a remote destination. Pin the socket target to IPv4
            # loopback while preserving the configured port and path.
            authority = "127.0.0.1"
            if port is not None:
                authority += f":{port}"
            self.base_url = urlunsplit((parts.scheme, authority, parts.path, "", ""))
        headers = {"X-Kingdom-Request": "1"}
        if owner_token:
            headers["Authorization"] = "Bearer " + owner_token
        self._tls_context = _build_tls_context(ca_bundle)
        self.client = httpx.Client(base_url=self.base_url, timeout=10.0, headers=headers,
                                   verify=self._tls_context, follow_redirects=False,
                                   trust_env=False, transport=transport)
        # Only opaque hashes and keys are retained. Prompts and metadata are never
        # written to disk; callers that need retry across SDK restarts supply a
        # caller-persisted idempotency_key explicitly.
        self._pending_direct: Dict[str, str] = {}
        self._pending_direct_inflight: Dict[str, int] = {}
        self._pending_direct_receipts = set()
        self._pending_direct_lock = threading.Lock()

    def close(self):
        self.client.close()

    def preview_skillmap(self, filename: str, content: str):
        response = self.client.post("/skillmaps/preview", json={"filename": filename, "content": content})
        response.raise_for_status()
        return response.json()

    def confirm_skillmap(self, preview_id: str, checksum: str):
        response = self.client.post("/skillmaps/confirm", json={"preview_id": preview_id, "checksum": checksum})
        response.raise_for_status()
        return response.json()

    def export_skillmap(self, map_id: str):
        response = self.client.get(f"/skillmaps/{quote(map_id, safe='')}/export")
        response.raise_for_status()
        return response.json()

    def test_skillmap(self, map_id: str):
        response = self.client.post(f"/skillmaps/{quote(map_id, safe='')}/test")
        response.raise_for_status()
        return response.json()

    def get_status(self) -> Dict[str, Any]:
        res = self.client.get("/status")
        res.raise_for_status()
        return res.json()

    def _submit_direct(self, path: str, payload: Dict[str, Any],
                       idempotency_key: Optional[str] = None) -> Dict[str, Any]:
        """Submit one direct operation with a stable retry key until a task receipt arrives."""
        try:
            serialized = json.dumps([path, payload], sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False, allow_nan=False)
            snapshot_path, snapshot_payload = json.loads(serialized)
        except (TypeError, ValueError) as error:
            raise ValueError("Task submission must contain valid JSON values") from error
        if not isinstance(snapshot_path, str) or not isinstance(snapshot_payload, dict):
            raise ValueError("Task submission must contain a JSON object")

        fingerprint = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        tracked = idempotency_key is None
        if tracked:
            with self._pending_direct_lock:
                key = self._pending_direct.get(fingerprint)
                if key is None:
                    if len(self._pending_direct) >= MAX_PENDING_DIRECT_SUBMISSIONS:
                        raise RuntimeError(
                            "Too many unresolved direct submissions; resolve existing tasks "
                            "or supply a caller-persisted idempotency_key."
                        )
                    key = uuid.uuid4().hex
                    self._pending_direct[fingerprint] = key
                # Keep the key stable while any identical submission is in flight.
                # A fast receipt must not let a third concurrent caller create a new
                # task while another retry with this same intent is still unresolved.
                self._pending_direct_inflight[fingerprint] = self._pending_direct_inflight.get(fingerprint, 0) + 1
        else:
            if not isinstance(idempotency_key, str) or not ADMISSION_KEY.fullmatch(idempotency_key):
                raise ValueError("Idempotency keys must be 1–100 letters, digits, underscores, dots, colons or hyphens")
            key = idempotency_key

        snapshot_payload["idempotency_key"] = key
        receipt = False
        try:
            response = self.client.post(snapshot_path, json=snapshot_payload)
            response.raise_for_status()
            result = response.json()
            # An HTTP success without a durable task identity is still ambiguous.
            # Keep the key so the caller can safely retry the exact same operation.
            receipt = isinstance(result, dict) and isinstance(result.get("id"), str) and bool(result["id"].strip())
            return result
        finally:
            if tracked:
                with self._pending_direct_lock:
                    if receipt:
                        self._pending_direct_receipts.add(fingerprint)
                    remaining = self._pending_direct_inflight.get(fingerprint, 1) - 1
                    if remaining > 0:
                        self._pending_direct_inflight[fingerprint] = remaining
                    else:
                        self._pending_direct_inflight.pop(fingerprint, None)
                        if fingerprint in self._pending_direct_receipts:
                            self._pending_direct.pop(fingerprint, None)
                            self._pending_direct_receipts.discard(fingerprint)

    def submit_task(self, prompt: str, metadata: Optional[Dict[str, Any]] = None, *,
                    idempotency_key: Optional[str] = None) -> Dict[str, Any]:
        """Submit a task.

        The SDK reuses an opaque key after ambiguous failures for this client
        instance. Persist and pass idempotency_key to recover across SDK/process
        restarts. A successful durable task receipt clears the automatic key.
        """
        payload = {"prompt": prompt, "metadata": metadata or {}}
        return self._submit_direct("/tasks", payload, idempotency_key=idempotency_key)

    def submit_harness_job(self, harness_id: str, prompt: str, cwd: str = ".", *,
                           idempotency_key: Optional[str] = None) -> Dict[str, Any]:
        """Submit an approved harness job through the same durable task admission."""
        if not isinstance(harness_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", harness_id):
            raise ValueError("Invalid harness ID")
        payload = {"prompt": prompt, "cwd": cwd}
        path = f"/harnesses/{quote(harness_id, safe='')}/jobs"
        return self._submit_direct(path, payload, idempotency_key=idempotency_key)

    def get_task(self, task_id: str) -> Dict[str, Any]:
        res = self.client.get(f"/tasks/{task_id}")
        res.raise_for_status()
        return res.json()

    def list_skills(self) -> List[Dict[str, Any]]:
        res = self.client.get("/skills")
        res.raise_for_status()
        return res.json()

    def check_skill_readiness(self, skill_id: str) -> Dict[str, Any]:
        res = self.client.get(f"/skills/{skill_id}/readiness")
        res.raise_for_status()
        return res.json()

    def record_memory(self, content: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = {"content": content, "metadata": metadata or {}}
        res = self.client.post("/memory", json=payload)
        res.raise_for_status()
        return res.json()

    def get_learning_activity(self) -> Dict[str, Any]:
        res = self.client.get("/learning/activity")
        res.raise_for_status()
        return res.json()
