"""Regression tests for the TTL cache's singleflight and invalidation contract."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time

import pytest

from backend.runtime.ttl_cache import TTLCache


def test_concurrent_misses_share_one_loader():
    cache = TTLCache[str](ttl_seconds=5)
    loader_started = threading.Event()
    release_loader = threading.Event()
    calls = 0
    calls_lock = threading.Lock()

    def loader():
        nonlocal calls
        with calls_lock:
            calls += 1
        loader_started.set()
        assert release_loader.wait(2)
        return "shared-value"

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(cache.get_or_load, "same-key", loader) for _ in range(6)]
        assert loader_started.wait(1)
        time.sleep(0.05)  # Give the other callers time to join the in-flight load.
        release_loader.set()
        assert [future.result(timeout=2) for future in futures] == ["shared-value"] * 6

    assert calls == 1


def test_invalidation_during_load_retries_instead_of_returning_stale_value():
    cache = TTLCache[str](ttl_seconds=5)
    first_started = threading.Event()
    release_first = threading.Event()
    calls = 0
    calls_lock = threading.Lock()

    def loader():
        nonlocal calls
        with calls_lock:
            calls += 1
            call_number = calls
        if call_number == 1:
            first_started.set()
            assert release_first.wait(2)
            return "stale-value"
        return "fresh-value"

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(cache.get_or_load, "key", loader)
        assert first_started.wait(1)
        cache.invalidate("key")
        release_first.set()
        assert future.result(timeout=2) == "fresh-value"

    assert calls == 2
    assert cache.get_or_load("key", lambda: "unexpected") == "fresh-value"


def test_expired_entry_is_reloaded():
    cache = TTLCache[str](ttl_seconds=0.01)
    assert cache.get_or_load("key", lambda: "first") == "first"
    time.sleep(0.03)
    assert cache.get_or_load("key", lambda: "second") == "second"


def test_loader_exception_is_shared_and_later_call_recovers():
    cache = TTLCache[str](ttl_seconds=5)
    failure = RuntimeError("controlled loader failure")
    calls = 0

    def loader():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise failure
        return "recovered"

    with pytest.raises(RuntimeError, match="controlled loader failure"):
        cache.get_or_load("key", loader)

    assert cache.get_or_load("key", loader) == "recovered"
    assert calls == 2


def test_key_and_global_invalidation_respect_generation_boundaries():
    cache = TTLCache[str](ttl_seconds=5)
    values = {"a": "a1", "b": "b1"}
    assert cache.get_or_load("a", lambda: values["a"]) == "a1"
    assert cache.get_or_load("b", lambda: values["b"]) == "b1"

    values["a"] = "a2"
    cache.invalidate("a")
    assert cache.get_or_load("a", lambda: values["a"]) == "a2"
    assert cache.get_or_load("b", lambda: values["b"]) == "b1"

    values["b"] = "b2"
    cache.invalidate()
    assert cache.get_or_load("b", lambda: values["b"]) == "b2"
