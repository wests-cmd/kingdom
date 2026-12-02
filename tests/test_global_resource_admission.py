"""Cross-path tests for the single controller-wide heavy execution slot."""
import multiprocessing
import os
from pathlib import Path

import pytest


def _manager(tmp_path):
    from backend.storage.db import Database
    from backend.storage.repository import TaskRepository
    from backend.runtime.tasks import TaskManager
    from backend.cluster.task_leasing import TaskLeaseManager

    database = Database(tmp_path / "kingdom.db")
    tasks = TaskManager(TaskRepository(database))
    leases = TaskLeaseManager(database=database)
    return database, tasks, leases


def _heavy_metadata(**extra):
    return {
        "tool": "process.run@1.0.0",
        "capability": "process.execute",
        "max_attempts": 2,
        **extra,
    }


def _claim_in_process(db_path, task_id, barrier, results, node_id):
    # Avoid opening the repository's default data/kingdom.db in child processes.
    os.chdir(Path(db_path).parent)
    from backend.storage.db import Database
    from backend.storage.repository import TaskRepository

    database = Database.__new__(Database)
    database.db_path = Path(db_path)
    barrier.wait(timeout=15)
    claimed = TaskRepository(database).claim(
        task_id, 1, resource_node_id=node_id
    )
    results.put(claimed is not None)


def test_local_and_remote_claims_share_one_heavy_slot_but_probe_is_not_heavy(tmp_path):
    database, tasks, leases = _manager(tmp_path)
    local = tasks.create("local process", _heavy_metadata())
    remote = tasks.create("remote build", _heavy_metadata(tool="build.run@1.0.0"))
    probe = tasks.create("provider status", {
        "tool": "provider.metadata@1.0.0", "capability": "compute",
    })

    claimed = tasks.claim_next()
    assert claimed["id"] == local["id"]
    assert tasks.repo.db.db_path.resolve() == leases.db.db_path.resolve()

    assert leases.issue_and_claim(
        remote["id"], "dt1", "process.execute", remote["version"]
    ) is None

    # Read-only/status work remains schedulable while the heavy slot is held.
    probe_lease = leases.issue_and_claim(
        probe["id"], "dt1", "compute", probe["version"]
    )
    assert probe_lease is not None
    with database.get_connection() as conn:
        slot = conn.execute(
            "SELECT state, task_id, node_id FROM execution_resource_slots WHERE resource_class='heavy'"
        ).fetchone()
    assert slot["state"] == "RUNNING"
    assert slot["task_id"] == local["id"]
    assert slot["node_id"] == "controller"


def test_remote_claim_blocks_local_heavy_claim(tmp_path):
    _, tasks, leases = _manager(tmp_path)
    remote = tasks.create("remote process", _heavy_metadata())
    local = tasks.create("local harness", _heavy_metadata(tool="harness.run@1.0.0"))

    claimed = tasks.claim_remote_atomically(
        remote["id"], "dt1", "process.execute", leases,
        expected_version=remote["version"],
    )
    assert claimed["status"] == "leased"
    assert tasks.claim_next() is None


def test_verified_local_completion_releases_slot_and_unverified_completion_does_not(tmp_path):
    database, tasks, _ = _manager(tmp_path)
    task = tasks.create("local process", _heavy_metadata())
    claimed = tasks.claim_next()

    with pytest.raises(ValueError, match="independent verified execution receipts"):
        tasks.complete(task["id"], {"results": [{"verification": {"state": "UNVERIFIED"}}]},
                       execution_id=claimed["execution_id"])
    assert tasks.repo.db.db_path.resolve() == database.db_path.resolve()
    assert tasks.status() if hasattr(tasks, "status") else True
    with database.get_connection() as conn:
        state = conn.execute(
            "SELECT state FROM execution_resource_slots WHERE resource_class='heavy'"
        ).fetchone()["state"]
    assert state == "RUNNING"

    completed = tasks.complete(
        task["id"], {"results": [{"verification": {"state": "VERIFIED"}}]},
        execution_id=claimed["execution_id"],
    )
    assert completed["status"] == "completed"
    with database.get_connection() as conn:
        state = conn.execute(
            "SELECT state FROM execution_resource_slots WHERE resource_class='heavy'"
        ).fetchone()["state"]
    assert state == "FREE"


def test_ambiguous_heavy_failure_holds_slot_for_recovery(tmp_path):
    database, tasks, _ = _manager(tmp_path)
    task = tasks.create("ambiguous process", _heavy_metadata())
    claimed = tasks.claim_next()

    failed = tasks.retry_or_fail(
        task["id"], "worker stopped but effect is ambiguous",
        execution_id=claimed["execution_id"], safe_to_retry=False,
    )
    assert failed["status"] == "RECOVERY_REQUIRED"
    with database.get_connection() as conn:
        slot = conn.execute(
            "SELECT state, task_id FROM execution_resource_slots WHERE resource_class='heavy'"
        ).fetchone()
    assert slot["state"] == "RECOVERY_REQUIRED"
    assert slot["task_id"] == task["id"]

    other = tasks.create("second heavy process", _heavy_metadata())
    assert tasks.claim_next() is None
    assert other["status"] == "queued"


def test_no_effect_failure_can_release_and_retry_same_heavy_task(tmp_path):
    database, tasks, _ = _manager(tmp_path)
    task = tasks.create("preflight failure", _heavy_metadata())
    claimed = tasks.claim_next()

    retried = tasks.retry_or_fail(
        task["id"], "event publication failed before execution",
        execution_id=claimed["execution_id"], safe_to_retry=True,
    )
    assert retried["status"] == "queued"
    with database.get_connection() as conn:
        state = conn.execute(
            "SELECT state FROM execution_resource_slots WHERE resource_class='heavy'"
        ).fetchone()["state"]
    assert state == "FREE"

    next_attempt = tasks.claim_next()
    assert next_attempt["id"] == task["id"]
    assert next_attempt["execution_id"] != claimed["execution_id"]


def test_signed_remote_result_releases_slot_only_after_verified_acceptance(tmp_path):
    from backend.storage.repository import KnightRepository

    database, tasks, leases = _manager(tmp_path)
    KnightRepository(database).save({
        "id": "dt1", "role": "knight", "status": "CONNECTED",
        "node_state": "CONNECTED", "capabilities": ["process.execute"],
        "granted_capabilities": ["process.execute"], "health": "healthy",
        "last_heartbeat": 1.0,
    })
    task = tasks.create("remote process", _heavy_metadata())
    claimed = tasks.claim_remote_atomically(
        task["id"], "dt1", "process.execute", leases,
        expected_version=task["version"],
    )

    with pytest.raises(PermissionError, match="independent verified evidence"):
        tasks.accept_leased_result(
            leases, task["id"], "dt1", claimed["lease_id"],
            claimed["fencing_token"], claimed["version"],
            result={"output": "unverified", "verification": {"state": "UNVERIFIED"}},
        )
    with database.get_connection() as conn:
        state = conn.execute(
            "SELECT state FROM execution_resource_slots WHERE resource_class='heavy'"
        ).fetchone()["state"]
    assert state == "RUNNING"

    accepted = tasks.accept_leased_result(
        leases, task["id"], "dt1", claimed["lease_id"],
        claimed["fencing_token"], claimed["version"],
        result={"output": "done", "executed_by": "dt1",
                "verification": {"state": "VERIFIED"}},
    )
    assert accepted["status"] == "completed"
    with database.get_connection() as conn:
        state = conn.execute(
            "SELECT state FROM execution_resource_slots WHERE resource_class='heavy'"
        ).fetchone()["state"]
    assert state == "FREE"


def test_emergency_stop_and_legacy_active_tasks_hold_slot(tmp_path):
    database, tasks, leases = _manager(tmp_path)
    task = tasks.create("running process", _heavy_metadata())
    claimed = tasks.claim_next()
    leases.emergency_stop("owner", "test stop")
    with database.get_connection() as conn:
        state = conn.execute(
            "SELECT state FROM execution_resource_slots WHERE resource_class='heavy'"
        ).fetchone()["state"]
    assert state == "RECOVERY_REQUIRED"
    assert tasks.repo.get(task["id"])["status"] == "RECOVERY_REQUIRED"

    # A separate legacy database has an active heavy task but no slot receipt.
    legacy_path = tmp_path / "legacy.db"
    legacy = type(database)(legacy_path)
    from backend.storage.repository import TaskRepository
    from backend.runtime.tasks import TaskManager
    legacy_tasks = TaskManager(TaskRepository(legacy))
    old = legacy_tasks.create("legacy process", _heavy_metadata())
    with legacy.get_connection() as conn:
        conn.execute(
            "UPDATE tasks SET status='running', execution_id='legacy-attempt' WHERE id=?",
            (old["id"],),
        )
        conn.commit()
    reopened = type(database)(legacy_path)
    with reopened.get_connection() as conn:
        slot = conn.execute(
            "SELECT state, task_id FROM execution_resource_slots WHERE resource_class='heavy'"
        ).fetchone()
    assert slot["state"] == "RECOVERY_REQUIRED"
    assert slot["task_id"] == old["id"]


def test_two_independent_processes_cannot_claim_two_heavy_tasks(tmp_path):
    database, tasks, _ = _manager(tmp_path)
    first = tasks.create("heavy one", _heavy_metadata())
    second = tasks.create("heavy two", _heavy_metadata(tool="build.run@1.0.0"))
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    results = ctx.Queue()
    processes = [
        ctx.Process(target=_claim_in_process,
                    args=(str(database.db_path), first["id"], barrier, results, "laptop2")),
        ctx.Process(target=_claim_in_process,
                    args=(str(database.db_path), second["id"], barrier, results, "dt1")),
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(20)
        if process.is_alive():
            process.terminate()
            process.join()
            pytest.fail("heavy admission process did not exit")
        assert process.exitcode == 0
    outcomes = [results.get(timeout=5), results.get(timeout=5)]
    assert sum(outcomes) == 1
