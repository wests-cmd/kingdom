import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock

import httpx
import pytest

from sdk.kingdom_sdk import KingdomSDK


def make_sdk(handler):
    return KingdomSDK(owner_token="owner", transport=httpx.MockTransport(handler))


def test_http_localhost_is_pinned_to_ipv4_loopback_before_transport():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"status": "ok"})

    sdk = KingdomSDK(
        "http://localhost:8123",
        owner_token="owner",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert sdk.get_status() == {"status": "ok"}
    finally:
        sdk.close()

    assert len(seen) == 1
    assert seen[0].url.host == "127.0.0.1"
    assert seen[0].url.port == 8123


def test_task_retry_reuses_key_after_response_is_lost_then_clears_after_receipt():
    calls = []
    committed = {}

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        key = body["idempotency_key"]
        committed.setdefault(key, {"id": "task-retained"})
        if len(calls) == 1:
            # Simulate the server committing the task before the response is lost.
            raise httpx.ReadError("response lost after commit", request=request)
        return httpx.Response(201, json=committed[key])

    sdk = make_sdk(handler)
    try:
        with pytest.raises(httpx.ReadError):
            sdk.submit_task("same objective", {"project": "alpha"})
        result = sdk.submit_task("same objective", {"project": "alpha"})
        assert result == {"id": "task-retained"}
        assert calls[0]["idempotency_key"] == calls[1]["idempotency_key"]

        sdk.submit_task("same objective", {"project": "alpha"})
        assert calls[2]["idempotency_key"] != calls[1]["idempotency_key"]
    finally:
        sdk.close()


def test_explicit_key_survives_sdk_reconstruction_for_caller_managed_restart_recovery():
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            raise httpx.ReadError("response lost", request=request)
        return httpx.Response(201, json={"id": "task-recovered"})

    first = make_sdk(handler)
    try:
        with pytest.raises(httpx.ReadError):
            first.submit_task("durable objective", idempotency_key="caller-owned-01")
    finally:
        first.close()

    second = make_sdk(handler)
    try:
        assert second.submit_task("durable objective", idempotency_key="caller-owned-01") == {
            "id": "task-recovered"
        }
    finally:
        second.close()

    assert [call["idempotency_key"] for call in calls] == [
        "caller-owned-01", "caller-owned-01"
    ]


def test_distinct_task_intents_get_distinct_keys_and_failed_intent_keeps_its_key():
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        raise httpx.ReadError("offline", request=request)

    sdk = make_sdk(handler)
    try:
        with pytest.raises(httpx.ReadError):
            sdk.submit_task("first")
        with pytest.raises(httpx.ReadError):
            sdk.submit_task("second")
        with pytest.raises(httpx.ReadError):
            sdk.submit_task("first")
    finally:
        sdk.close()

    assert calls[0]["idempotency_key"] != calls[1]["idempotency_key"]
    assert calls[0]["idempotency_key"] == calls[2]["idempotency_key"]


def test_harness_jobs_use_the_same_direct_admission_key_contract():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(201, json={"id": "harness-task"})

    sdk = make_sdk(handler)
    try:
        result = sdk.submit_harness_job("python", "run approved job", cwd="workspace")
    finally:
        sdk.close()

    assert result == {"id": "harness-task"}
    assert calls[0].url.path == "/harnesses/python/jobs"
    body = json.loads(calls[0].content)
    assert body["idempotency_key"]
    assert body["prompt"] == "run approved job"
    assert body["cwd"] == "workspace"


def test_harness_retry_reuses_key_after_response_loss_then_clears_after_receipt():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            raise httpx.ReadError("harness response lost after commit", request=request)
        return httpx.Response(201, json={"id": "harness-retained"})

    sdk = make_sdk(handler)
    try:
        with pytest.raises(httpx.ReadError):
            sdk.submit_harness_job("python", "same job", cwd="workspace")
        result = sdk.submit_harness_job("python", "same job", cwd="workspace")
        assert result == {"id": "harness-retained"}
        assert calls[0]["idempotency_key"] == calls[1]["idempotency_key"]

        sdk.submit_harness_job("python", "same job", cwd="workspace")
        assert calls[2]["idempotency_key"] != calls[1]["idempotency_key"]
    finally:
        sdk.close()


def test_harness_explicit_key_survives_sdk_reconstruction():
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            raise httpx.ReadError("harness response lost", request=request)
        return httpx.Response(201, json={"id": "harness-recovered"})

    first = make_sdk(handler)
    try:
        with pytest.raises(httpx.ReadError):
            first.submit_harness_job(
                "python", "durable harness job", cwd="workspace",
                idempotency_key="caller-harness-01",
            )
    finally:
        first.close()

    second = make_sdk(handler)
    try:
        assert second.submit_harness_job(
            "python", "durable harness job", cwd="workspace",
            idempotency_key="caller-harness-01",
        ) == {"id": "harness-recovered"}
    finally:
        second.close()

    assert [call["idempotency_key"] for call in calls] == [
        "caller-harness-01", "caller-harness-01"
    ]


def test_success_without_durable_task_id_keeps_key_for_safe_retry():
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            return httpx.Response(202, json={"status": "accepted"})
        return httpx.Response(201, json={"id": "task-confirmed"})

    sdk = make_sdk(handler)
    try:
        assert sdk.submit_task("ambiguous response") == {"status": "accepted"}
        assert sdk.submit_task("ambiguous response") == {"id": "task-confirmed"}
    finally:
        sdk.close()

    assert calls[0]["idempotency_key"] == calls[1]["idempotency_key"]


def test_concurrent_same_intent_calls_share_one_key():
    calls = []
    barrier = Barrier(2)

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        barrier.wait(timeout=3)
        return httpx.Response(201, json={"id": "same-task"})

    sdk = make_sdk(handler)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: sdk.submit_task("same concurrent objective"), range(2)))
    finally:
        sdk.close()

    assert results == [{"id": "same-task"}, {"id": "same-task"}]
    assert len(calls) == 2
    assert calls[0]["idempotency_key"] == calls[1]["idempotency_key"]


def test_invalid_json_or_key_fails_before_network_request():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(201, json={"id": "unexpected"})

    sdk = make_sdk(handler)
    try:
        with pytest.raises(ValueError, match="valid JSON"):
            sdk.submit_task("bad metadata", {"number": float("nan")})
        with pytest.raises(ValueError, match="Idempotency keys"):
            sdk.submit_task("bad key", idempotency_key="not a valid key")
    finally:
        sdk.close()

    assert calls == []


def test_successful_retry_keeps_key_until_identical_inflight_submissions_finish():
    calls = []
    calls_lock = Lock()
    first_started, second_started = Event(), Event()
    release_first, release_second = Event(), Event()

    def handler(request):
        body = json.loads(request.content)
        with calls_lock:
            calls.append(body)
            number = len(calls)
        if number == 1:
            first_started.set()
            assert release_first.wait(timeout=3)
        elif number == 2:
            second_started.set()
            assert release_second.wait(timeout=3)
        return httpx.Response(201, json={"id": "shared-task"})

    sdk = make_sdk(handler)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(sdk.submit_task, "same concurrent objective")
            assert first_started.wait(timeout=3)
            second = pool.submit(sdk.submit_task, "same concurrent objective")
            assert second_started.wait(timeout=3)

            # The first caller receives a receipt while the second identical
            # HTTP request remains in flight. A third caller must still reuse
            # the same key rather than create a duplicate task.
            release_first.set()
            first_result = first.result(timeout=3)
            third_result = sdk.submit_task("same concurrent objective")
            release_second.set()
            second_result = second.result(timeout=3)
    finally:
        release_first.set()
        release_second.set()
        sdk.close()

    assert first_result == second_result == third_result == {"id": "shared-task"}
    assert len(calls) == 3
    assert len({call["idempotency_key"] for call in calls}) == 1
