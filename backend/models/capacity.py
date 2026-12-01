"""Process-wide inference slots, shared by requests and ModelService instances."""
import asyncio
from contextlib import asynccontextmanager
from threading import Lock
from time import monotonic


def require_local_headroom(profile):
    """Reject gross host pressure before configured local inference, not model-fit proof.

    Hosting is read from the saved owner profile, never the model request. A
    loopback relay explicitly hosted in the cloud is not local inference. Remote
    model hosts need their own authenticated measurements, not this host's RAM.
    """
    from urllib.parse import urlsplit
    from backend.models.planner_routing import hosting
    if (urlsplit(profile['endpoint']).hostname not in {'localhost', '127.0.0.1', '::1'}
            or hosting(profile) != 'local'):
        return
    from backend.runtime.agent_activity import AgentRejection
    try:
        import psutil
    except (ImportError, OSError, RuntimeError):
        raise AgentRejection('model_resource_unavailable') from None
    try:
        memory, swap = psutil.virtual_memory(), psutil.swap_memory()
        total, available, swap_total, swap_used = memory.total, memory.available, swap.total, swap.used
        if (any(type(value) is not int for value in (total, available, swap_total, swap_used))
                or total <= 0 or not 0 <= available <= total or not 0 <= swap_used <= swap_total):
            raise ValueError('Invalid resource measurement')
    except (psutil.Error, OSError, RuntimeError, AttributeError, TypeError, ValueError):
        # psutil.AccessDenied is psutil.Error, not OSError; it must fail closed.
        raise AgentRejection('model_resource_unavailable') from None
    if (available < 2**30 or available * 5 < total
            or (swap_total and swap_used * 10 >= swap_total * 9 and available * 4 < total)):
        raise AgentRejection('model_resource_pressure')


class ModelCapacity:
    def __init__(self):
        self._lock = Lock()
        self._active = {}
        self._turn = 0

    @staticmethod
    def _key(profile):
        return 'computer:' + profile['computer_id'] if profile.get('computer_id') else 'endpoint:' + profile['endpoint'].rstrip('/')

    @asynccontextmanager
    async def acquire(self, profiles, wait_seconds=30, server_profiles=None):
        if not profiles:
            raise ValueError('No eligible model connections in this pool')
        deadline = monotonic() + wait_seconds
        selected = None
        while selected is None:
            with self._lock:
                # Profiles sharing a server also share its most conservative limit.
                limits = {}
                for profile in server_profiles or profiles:
                    key = self._key(profile)
                    limits[key] = min(limits.get(key, 4), profile.get('max_parallel', 1))
                choices = []
                for offset in range(len(profiles)):
                    profile = profiles[(self._turn + offset) % len(profiles)]
                    key = self._key(profile)
                    active = self._active.get(key, 0)
                    if active < limits[key]:
                        choices.append((active / limits[key], offset, profile))
                if choices:
                    selected = min(choices, key=lambda item: item[:2])[2]
                    key = self._key(selected)
                    self._active[key] = self._active.get(key, 0) + 1
                    self._turn += 1
            if selected is None:
                if monotonic() >= deadline:
                    raise TimeoutError('Model computers are busy; retry when a chat finishes')
                await asyncio.sleep(0.05)
        try:
            yield selected
        finally:
            with self._lock:
                self._active[key] -= 1
                if self._active[key] == 0:
                    del self._active[key]

    def status(self, profiles):
        with self._lock:
            limits = {}
            for profile in profiles:
                key = self._key(profile)
                limits[key] = min(limits.get(key, 4), profile.get('max_parallel', 1))
            return [{'profile': p['id'], 'pool': p.get('pool_group', ''),
                     'active': self._active.get(self._key(p), 0),
                     'max_parallel': limits[self._key(p)]} for p in profiles]


capacity = ModelCapacity()
