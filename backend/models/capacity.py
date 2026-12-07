"""Process-wide inference slots, shared by requests and ModelService instances."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock
from time import monotonic


CGROUP_ROOT = Path("/sys/fs/cgroup")
CGROUP_V1_MEMORY_ROOT = Path("/sys/fs/cgroup/memory")
CGROUP_UNLIMITED_V1 = 1 << 60


def _read_cgroup_value(path):
    try:
        return path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return None


def _parse_cgroup_bytes(value):
    if (not isinstance(value, str) or not value or len(value) > 20
            or not value.isascii() or not value.isdigit()):
        raise ValueError("Invalid cgroup memory counter")
    number = int(value)
    if number <= 0 or number > (2**63 - 1):
        raise ValueError("Invalid cgroup memory counter")
    return number


def visible_cgroup_memory():
    """Return the visible finite cgroup memory (total, available), or None.

    This observes the visible v2 root, then the conventional v1 memory mount.
    It does not attest nested cgroup limits or a model server's separate
    container; those require a trusted remote-host measurement.
    """
    v2_limit = _read_cgroup_value(CGROUP_ROOT / "memory.max")
    if v2_limit is not None:
        if v2_limit == "max":
            return None
        limit = _parse_cgroup_bytes(v2_limit)
        usage_text = _read_cgroup_value(CGROUP_ROOT / "memory.current")
        if usage_text is None:
            raise ValueError("Finite cgroup v2 memory usage is unavailable")
        usage = _parse_cgroup_bytes(usage_text) if usage_text != "0" else 0
        return limit, max(0, limit - usage)

    v1_limit = _read_cgroup_value(CGROUP_V1_MEMORY_ROOT / "memory.limit_in_bytes")
    if v1_limit is None:
        return None
    limit = _parse_cgroup_bytes(v1_limit)
    if limit >= CGROUP_UNLIMITED_V1:
        return None
    usage_text = _read_cgroup_value(CGROUP_V1_MEMORY_ROOT / "memory.usage_in_bytes")
    if usage_text is None:
        raise ValueError("Finite cgroup v1 memory usage is unavailable")
    usage = _parse_cgroup_bytes(usage_text) if usage_text != "0" else 0
    return limit, max(0, limit - usage)


def memory_snapshot(psutil_module=None):
    """Read uncached host memory and cap it by any visible finite cgroup budget."""
    if psutil_module is None:
        import psutil as psutil_module
    memory, swap = psutil_module.virtual_memory(), psutil_module.swap_memory()
    total, available, swap_total, swap_used = memory.total, memory.available, swap.total, swap.used
    if (any(type(value) is not int for value in (total, available, swap_total, swap_used))
            or total <= 0 or not 0 <= available <= total or not 0 <= swap_used <= swap_total):
        raise ValueError("Invalid host resource measurement")
    cgroup = visible_cgroup_memory()
    if cgroup is not None:
        cgroup_total, cgroup_available = cgroup
        total = min(total, cgroup_total)
        available = min(available, cgroup_available)
    if total <= 0 or not 0 <= available <= total:
        raise ValueError("Invalid effective resource measurement")
    return total, available, swap_total, swap_used


def require_local_headroom(profile):
    """Reject gross local pressure before inference; this is not model-fit proof.

    Hosting is read from the saved owner profile, never the model request. A
    loopback relay explicitly hosted in the cloud is not local inference. Remote
    model hosts need their own authenticated measurements, not this host's RAM.
    """
    from backend.models.planner_routing import hosting, is_loopback_endpoint
    if not is_loopback_endpoint(profile.get('endpoint')) or hosting(profile) != 'local':
        return
    from backend.runtime.agent_activity import AgentRejection
    try:
        import psutil
    except (ImportError, OSError, RuntimeError):
        raise AgentRejection('model_resource_unavailable') from None
    try:
        total, available, swap_total, swap_used = memory_snapshot(psutil)
    except (psutil.Error, OSError, RuntimeError, AttributeError, TypeError, ValueError):
        # AccessDenied and unreadable finite cgroup usage fail closed without
        # leaking measurement paths or private host details to the caller.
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
                # Include candidates even if the inventory snapshot is incomplete.
                # A missing inventory entry must not crash routing or increase a
                # candidate's declared concurrency allowance.
                for profile in [*profiles, *(server_profiles or [])]:
                    key = self._key(profile)
                    limit = profile.get('max_parallel', 1)
                    if type(limit) is not int or not 1 <= limit <= 4:
                        raise ValueError('Invalid model server concurrency limit')
                    limits[key] = min(limits.get(key, 4), limit)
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
