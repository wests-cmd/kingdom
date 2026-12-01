import time
from types import SimpleNamespace

from fastapi import HTTPException

from backend import api as api_module


class FakeCursor:
    def __init__(self):
        self.count = 0

    def execute(self, query):
        self.count = 7 if "tasks" in query else 4
        return self

    def fetchone(self):
        return (self.count,)


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cursor(self):
        return FakeCursor()


class FakeDatabase:
    db_path = "diagnostic-test.sqlite"

    def get_connection(self):
        return FakeConnection()


class FakeApprovals:
    @staticmethod
    def list_requests(status):
        assert status == "pending"
        return []


def configure_scan(monkeypatch, nodes):
    monkeypatch.setattr(api_module, "db", FakeDatabase())
    monkeypatch.setattr(api_module, "zero_trust", SimpleNamespace(approvals=FakeApprovals()))
    monkeypatch.setattr(api_module, "node_registry", SimpleNamespace(list_nodes=lambda: nodes))
    monkeypatch.setattr(api_module, "_system_metrics", lambda: {
        "cpu_cores": 2,
        "memory_total_gb": 4.0,
        "memory_available_gb": 2.0,
        "disk_free_gb": 5.0,
    })
    monkeypatch.setattr(api_module, "health_readiness", lambda: {"status": "ready"})


def check_by_id(result, ident):
    return next(check for check in result["checks"] if check["id"] == ident)


def test_system_check_does_not_invent_measurements_or_runtime_readiness(monkeypatch):
    import psutil
    import shutil

    def unavailable_memory():
        raise psutil.AccessDenied(pid=123)

    def unavailable_disk(_path):
        raise OSError("private diagnostic detail")

    monkeypatch.setattr(psutil, "virtual_memory", unavailable_memory)
    monkeypatch.setattr(shutil, "disk_usage", unavailable_disk)
    monkeypatch.setattr(api_module, "health_readiness", lambda: (_ for _ in ()).throw(HTTPException(503)))

    result = api_module.system_check()

    assert result["runtime_ready"] is False
    assert result["runtime_running"] is False or isinstance(result["runtime_running"], bool)
    assert result["memory_total_gb"] is None
    assert result["memory_available_gb"] is None
    assert result["disk_free_gb"] is None
    assert "private diagnostic detail" not in str(result)


def test_system_metrics_preserve_unknown_when_host_measurement_fails(monkeypatch):
    import psutil
    import shutil

    def unavailable_memory():
        raise psutil.AccessDenied(pid=123)

    def unavailable_disk(_path):
        raise OSError("not for users")

    monkeypatch.setattr(psutil, "virtual_memory", unavailable_memory)
    monkeypatch.setattr(shutil, "disk_usage", unavailable_disk)

    result = api_module._system_metrics()

    assert result["memory_total_gb"] is None
    assert result["memory_available_gb"] is None
    assert result["disk_free_gb"] is None


def test_full_scan_does_not_treat_idle_disconnected_or_stale_nodes_as_connected(monkeypatch):
    now = time.time()
    nodes = [
        SimpleNamespace(status="idle", node_state="DISCONNECTED", last_heartbeat=now),
        SimpleNamespace(status="busy", node_state="CONNECTED", last_heartbeat=now - 120),
        SimpleNamespace(status="idle", node_state="REVOKED", last_heartbeat=now),
    ]
    configure_scan(monkeypatch, nodes)

    result = api_module.run_full_system_diagnostic_scan()
    cluster = check_by_id(result, "cluster.nodes")

    assert cluster["status"] == "WARNING"
    assert cluster["evidence"]["total_nodes"] == 3
    assert cluster["evidence"]["connected_nodes"] == 0
    assert result["status"] == "WARNING"


def test_full_scan_counts_fresh_connected_state_not_idle_status_label(monkeypatch):
    nodes = [SimpleNamespace(status="idle", node_state="CONNECTED", last_heartbeat=time.time())]
    configure_scan(monkeypatch, nodes)

    result = api_module.run_full_system_diagnostic_scan()
    cluster = check_by_id(result, "cluster.nodes")

    assert cluster["status"] == "PASS"
    assert cluster["evidence"]["connected_nodes"] == 1


def test_full_scan_marks_registry_read_failure_as_failure(monkeypatch):
    configure_scan(monkeypatch, [])
    monkeypatch.setattr(
        api_module,
        "node_registry",
        SimpleNamespace(list_nodes=lambda: (_ for _ in ()).throw(OSError("private registry detail"))),
    )

    result = api_module.run_full_system_diagnostic_scan()
    cluster = check_by_id(result, "cluster.nodes")

    assert cluster["status"] == "FAIL"
    assert cluster["evidence"]["registry_ready"] is False
    assert "private registry detail" not in str(result)


def test_full_scan_does_not_substitute_fabricated_memory_when_unknown(monkeypatch):
    configure_scan(monkeypatch, [])
    monkeypatch.setattr(api_module, "_system_metrics", lambda: {
        "cpu_cores": 2,
        "memory_total_gb": None,
        "memory_available_gb": None,
        "disk_free_gb": 5.0,
    })

    result = api_module.run_full_system_diagnostic_scan()
    hardware = check_by_id(result, "sys.hardware")

    assert hardware["status"] == "WARNING"
    assert hardware["evidence"]["measurements_known"] is False
    assert hardware["evidence"]["mem_avail_gb"] is None


def test_full_scan_includes_existing_runtime_readiness_authority(monkeypatch):
    configure_scan(monkeypatch, [])
    monkeypatch.setattr(api_module, "health_readiness", lambda: (_ for _ in ()).throw(HTTPException(503)))

    result = api_module.run_full_system_diagnostic_scan()
    runtime = check_by_id(result, "runtime.readiness")

    assert runtime["status"] == "FAIL"
    assert runtime["evidence"] == {"ready": False, "source": "/health/ready"}
    assert result["status"] == "FAIL"
