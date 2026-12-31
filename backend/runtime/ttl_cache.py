"""Thread-safe TTL cache with per-key singleflight loading and generation-based invalidation."""
from __future__ import annotations

import threading
import time
from typing import Callable, Generic, TypeVar

T = TypeVar("T")


class _InFlight:
    __slots__ = ("event", "error", "value", "has_value")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.error: BaseException | None = None
        self.value: object = None
        self.has_value = False


class TTLCache(Generic[T]):
    def __init__(self, ttl_seconds: float = 30.0) -> None:
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, T]] = {}
        self._inflight: dict[str, _InFlight] = {}
        self._key_gen: dict[str, int] = {}
        self._global_gen = 0

    def _current_gen(self, key: str) -> tuple[int, int]:
        return (self._global_gen, self._key_gen.get(key, 0))

    def get_or_load(self, key: str, loader: Callable[[], T]) -> T:
        while True:
            now = time.monotonic()
            with self._lock:
                entry = self._entries.get(key)
                if entry is not None and entry[0] > now:
                    return entry[1]
                flight = self._inflight.get(key)
                if flight is None:
                    flight = _InFlight()
                    self._inflight[key] = flight
                    start_gen = self._current_gen(key)
                    is_leader = True
                else:
                    is_leader = False

            if not is_leader:
                flight.event.wait()
                if flight.error is not None:
                    raise flight.error
                if flight.has_value:
                    return flight.value  # type: ignore[return-value]
                # Leader was invalidated mid-flight; retry cleanly.
                continue

            try:
                value = loader()
            except BaseException as exc:
                with self._lock:
                    flight.error = exc
                    if self._inflight.get(key) is flight:
                        self._inflight.pop(key, None)
                    flight.event.set()
                raise

            completed_at = time.monotonic()
            with self._lock:
                if self._inflight.get(key) is flight:
                    self._inflight.pop(key, None)
                if self._current_gen(key) == start_gen:
                    self._entries[key] = (completed_at + self.ttl_seconds, value)
                    flight.value = value
                    flight.has_value = True
                    flight.event.set()
                    return value
                # Invalidation raced this load. Do not expose the stale
                # value to the initiating caller; retry against the new
                # generation. Waiters follow the same retry path.
                flight.event.set()
                continue

    def invalidate(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._global_gen += 1
                self._entries.clear()
                self._inflight.clear()
            else:
                self._key_gen[key] = self._key_gen.get(key, 0) + 1
                self._entries.pop(key, None)
                self._inflight.pop(key, None)
