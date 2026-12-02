"""Process-wide inference slots, shared by requests and ModelService instances."""
import asyncio
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit, urlunsplit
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
    def _endpoint_key(profile):
        """Canonicalize syntactic URL aliases for one configured model endpoint.

        Host case, IDNA spelling, trailing DNS dots, literal IP compression and
        default ports do not create extra capacity buckets. Paths and non-default
        ports remain distinct. This is not DNS resolution or remote-host identity.
        """
        from backend.models.profiles import normalize_model_endpoint
        endpoint = normalize_model_endpoint(profile['endpoint'])
        parts = urlsplit(endpoint)
        hostname = parts.hostname
        if not isinstance(hostname, str) or not hostname:
            raise ValueError('Invalid model endpoint hostname')
        try:
            address = ip_address(hostname)
            hostname = address.compressed
            if address.version == 6:
                hostname = f'[{hostname}]'
        except ValueError:
            if ':' in hostname:
                hostname = f'[{hostname.casefold()}]'
            else:
                try:
                    hostname = hostname.rstrip('.').encode('idna').decode('ascii').casefold()
                except UnicodeError:
                    raise ValueError('Invalid model endpoint hostname') from None
        scheme = parts.scheme.casefold()
        port = parts.port
        default_port = 443 if scheme == 'https' else 80
        authority = hostname if port in (None, default_port) else f'{hostname}:{port}'
        canonical = urlunsplit((scheme, authority, parts.path.rstrip('/'), '', ''))
        return 'endpoint:' + canonical

    @staticmethod
    def _keys(profile):
        """Reserve the canonical endpoint and every owner-defined capacity group.

        Capacity labels coordinate slots only. They are never peer identity,
        attestation, authentication or authority.
        """
        endpoint_key = ModelCapacity._endpoint_key(profile)
        keys = [endpoint_key]
        raw_ids = profile.get('_capacity_computer_ids')
        if raw_ids is None:
            computer_id = profile.get('computer_id')
            raw_ids = [computer_id] if computer_id else []
        if (not isinstance(raw_ids, (list, tuple)) or len(raw_ids) > 64
                or any(not isinstance(value, str) or not value or len(value) > 64
                       for value in raw_ids)):
            raise ValueError('Invalid model computer capacity label')
        for computer_id in sorted(set(raw_ids)):
            keys.append('computer:' + computer_id)
        return tuple(dict.fromkeys(keys))

    @staticmethod
    def _key(profile):
        """Retain the previous primary grouping accessor for internal compatibility."""
        keys = ModelCapacity._keys(profile)
        computer_id = profile.get('computer_id')
        return 'computer:' + computer_id if computer_id else keys[0]

    @asynccontextmanager
    async def acquire(self, profiles, wait_seconds=30, server_profiles=None):
        profiles = list(profiles)
        if not profiles:
            raise ValueError('No eligible model connections in this pool')
        server_profiles = list(server_profiles or [])
        candidate_keys = [self._keys(profile) for profile in profiles]
        limit_profiles = list(zip(profiles, candidate_keys))
        limit_profiles.extend((profile, self._keys(profile)) for profile in server_profiles)
        limits = {}
        for profile, keys in limit_profiles:
            limit = profile.get('max_parallel', 1)
            if type(limit) is not int or not 1 <= limit <= 4:
                raise ValueError('Invalid model server concurrency limit')
            for key in keys:
                limits[key] = min(limits.get(key, 4), limit)

        deadline = monotonic() + wait_seconds
        selected = None
        selected_keys = ()
        while selected is None:
            with self._lock:
                choices = []
                for offset in range(len(profiles)):
                    index = (self._turn + offset) % len(profiles)
                    profile = profiles[index]
                    keys = candidate_keys[index]
                    active = [self._active.get(key, 0) for key in keys]
                    if all(count < limits[key] for key, count in zip(keys, active)):
                        pressure = max(count / limits[key] for key, count in zip(keys, active))
                        choices.append((pressure, offset, profile, keys))
                if choices:
                    _, _, selected, selected_keys = min(choices, key=lambda item: item[:2])
                    for key in selected_keys:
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
                for key in selected_keys:
                    self._active[key] -= 1
                    if self._active[key] == 0:
                        del self._active[key]

    def status(self, profiles):
        keyed_profiles = [(profile, self._keys(profile)) for profile in profiles]
        limits = {}
        for profile, keys in keyed_profiles:
            limit = profile.get('max_parallel', 1)
            if type(limit) is not int or not 1 <= limit <= 4:
                raise ValueError('Invalid model server concurrency limit')
            for key in keys:
                limits[key] = min(limits.get(key, 4), limit)
        with self._lock:
            return [{
                'profile': profile['id'],
                'pool': profile.get('pool_group', ''),
                'active': max(self._active.get(key, 0) for key in keys),
                'max_parallel': min(limits[key] for key in keys),
            } for profile, keys in keyed_profiles]


capacity = ModelCapacity()
