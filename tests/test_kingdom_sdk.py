import json

import httpx
import pytest

from sdk.kingdom_sdk import KingdomSDK


def make_sdk(handler):
    sdk = KingdomSDK("http://localhost:8000")
    sdk.client.close()
    sdk.client = httpx.Client(
        base_url=sdk.base_url,
        timeout=10.0,
        headers={"X-Kingdom-Request": "1"},
        follow_redirects=False,
        transport=httpx.MockTransport(handler),
    )
    return sdk


def test_submit_task_forwards_same_retry_key_and_preserves_legacy_calls():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(201, json={"id": "task_1", "status": "queued"}, request=request)

    sdk = make_sdk(handler)
    try:
        sdk.submit_task("run tests", {"tool": "process.run@1.0.0"}, idempotency_key="retry-123")
        sdk.submit_task("run tests", {"tool": "process.run@1.0.0"}, idempotency_key="retry-123")
        sdk.submit_task("legacy call")
    finally:
        sdk.close()

    assert [call[1] for call in calls] == ["/tasks", "/tasks", "/tasks"]
    assert calls[0][2] == calls[1][2]
    assert calls[0][2]["idempotency_key"] == "retry-123"
    assert "idempotency_key" not in calls[2][2]


def test_sdk_rejects_malformed_retry_keys_before_network_io():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(201, json={"id": "task_1", "status": "queued"}, request=request)

    sdk = make_sdk(handler)
    try:
        with pytest.raises(ValueError, match="Idempotency keys"):
            sdk.submit_task("run tests", idempotency_key="bad key")
        assert calls == []
    finally:
        sdk.close()


def test_harness_job_requires_and_forwards_scoped_retry_key():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(201, json={"id": "job_1", "status": "queued"}, request=request)

    sdk = make_sdk(handler)
    try:
        result = sdk.submit_harness_job(
            "codex-work", "run tests", "workspace/project", idempotency_key="harness-retry-1"
        )
    finally:
        sdk.close()

    assert result == {"id": "job_1", "status": "queued"}
    assert calls == [(
        "POST",
        "/harnesses/codex-work/jobs",
        {"prompt": "run tests", "cwd": "workspace/project", "idempotency_key": "harness-retry-1"},
    )]


def test_harness_job_rejects_path_aliases_and_malformed_keys():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(201, json={"id": "job_1", "status": "queued"}, request=request)

    sdk = make_sdk(handler)
    try:
        with pytest.raises(ValueError, match="harness ID"):
            sdk.submit_harness_job("../tasks", "run tests", idempotency_key="valid-key")
        with pytest.raises(ValueError, match="Idempotency keys"):
            sdk.submit_harness_job("codex-work", "run tests", idempotency_key="bad key")
        assert calls == []
    finally:
        sdk.close()
