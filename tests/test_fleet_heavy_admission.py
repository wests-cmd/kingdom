"""Fleet-wide heavy admission across local, remote and direct model-matrix work."""
import json
from concurrent.futures import ThreadPoolExecutor
import multiprocessing
from threading import RLock
import time
from types import SimpleNamespace

import pytest

from backend.cluster.task_leasing import TaskLeaseManager
from backend.runtime.tasks import TaskManager
from backend.storage.db import Database
from backend.storage.repository import KnightRepository, TaskRepository
from backend.storage.resource_admission import (
    mark_external_heavy_job_recovery,
    owner_reconcile_heavy_slot,
    read_resource_slot,
    release_external_heavy_job,
    reserve_external_heavy_job,
    task_requires_heavy,
    verified_process_stop_evidence,
)


def heavy_metadata(tool="process.run@1.0.0", **extra):
    return {
        "tool": tool,
        "capability": "process.execute",
        "required_capabilities": ["process.execute"],
        "tool_parameters": {"argv": ["/bin/true"]},
        **extra,
    }


def make_environment(path):
    database = Database(path)
    tasks = TaskManager(TaskRepository(database))
    leases = TaskLeaseManager(database=database)
    return database, tasks, leases


def _claim_in_process(kind, database_path, task_id, version, results):
    if kind == "local":
        claimed = TaskRepository(Database(database_path)).claim(task_id, version)
    else:
        claimed = TaskLeaseManager(database=Database(database_path)).issue_and_claim(
            task_id, "worker-process", "process.execute", version,
        )
    results.put((kind, claimed is not None))


def register_worker(database, node_id):
    KnightRepository(database).save({
        "id": node_id,
        "role": "knight",
        "status": "CONNECTED",
        "node_state": "CONNECTED",
        "capabilities": ["process.execute"],
        "granted_capabilities": ["process.execute"],
        "health": "healthy",
        "last_heartbeat": time.time(),
    })


def verified_local_result(tool="process.run@1.0.0", exit_code=0):
    return {
        "results": [{
            "outcome": {
                "kind": "native_tool",
                "tool": tool,
                "output": {"exit_code": exit_code, "output_truncated": False},
            },
            "verification": {"state": "VERIFIED", "method": "independent_receipt"},
        }]
    }


def verified_remote_result(tool="process.run@1.0.0", exit_code=0):
    return {
        "output": {
            "kind": "native_tool",
            "tool": tool,
            "output": {"exit_code": exit_code, "output_truncated": False},
        },
        "executed_by": "worker-1",
        "verification": {"state": "VERIFIED", "method": "signed_worker_receipt"},
    }


def test_heavy_classification_covers_process_build_harness_and_model_lab():
    assert task_requires_heavy(heavy_metadata("process.run@1.0.0"))
    assert task_requires_heavy(heavy_metadata("build.run@1.0.0"))
    assert task_requires_heavy(heavy_metadata("harness.run@1.0.0"))
    assert task_requires_heavy({"model_lab_job_id": "lab-1"})
    assert task_requires_heavy({"required_capabilities": ["process.execute"]})
    assert not task_requires_heavy({"tool": "text.analyze@1.0.0", "capability": "compute"})
    assert not task_requires_heavy({"tool": "queue.status@1.0.0"})


def test_heavy_classification_fails_closed_on_malformed_capabilities():
    assert task_requires_heavy({"required_capabilities": "process.execute"})
    assert task_requires_heavy({"required_capabilities": ["compute", None]})
    assert task_requires_heavy({"tool": 7})
    assert task_requires_heavy({"capability": ["process.execute"]})


def test_process_stop_requires_complete_receipt_and_verifier_method():
    missing_truncation = verified_local_result()
    del missing_truncation["results"][0]["outcome"]["output"]["output_truncated"]
    assert verified_process_stop_evidence(missing_truncation) is None

    truncated = verified_local_result()
    truncated["results"][0]["outcome"]["output"]["output_truncated"] = True
    assert verified_process_stop_evidence(truncated) is None

    missing_method = verified_local_result()
    del missing_method["results"][0]["verification"]["method"]
    assert verified_process_stop_evidence(missing_method) is None

    # build.run uses a different verifier: its signed lease-bound artifact
    # receipt is complete even though it has no output_truncated field.
    build = verified_remote_result(tool="build.run@1.0.0")
    build["output"]["output"].pop("output_truncated")
    assert verified_process_stop_evidence(build) is not None


def test_local_and_remote_claims_share_one_atomic_slot(tmp_path):
    database, tasks, leases = make_environment(tmp_path / "shared.db")
    local_task = tasks.create("local heavy", heavy_metadata())
    remote_task = tasks.create("remote heavy", heavy_metadata())

    local_repo = TaskRepository(Database(database.db_path))
    remote_leases = TaskLeaseManager(database=Database(database.db_path))
    with ThreadPoolExecutor(max_workers=2) as pool:
        local_future = pool.submit(local_repo.claim, local_task["id"], local_task["version"])
        remote_future = pool.submit(
            remote_leases.issue_and_claim,
            remote_task["id"], "worker-1", "process.execute", remote_task["version"],
        )
        local_claim = local_future.result()
        remote_lease = remote_future.result()

    assert (local_claim is not None) != (remote_lease is not None)
    slot, _events, _active = read_resource_slot(database.db_path)
    assert slot["state"] == "HELD"
    assert slot["task_id"] in {local_task["id"], remote_task["id"]}


def test_local_and_remote_claims_share_one_atomic_slot_across_processes(tmp_path):
    database, tasks, _leases = make_environment(tmp_path / "shared-process.db")
    local_task = tasks.create("local process heavy", heavy_metadata())
    remote_task = tasks.create("remote process heavy", heavy_metadata())
    context = multiprocessing.get_context("spawn")
    results = context.Queue()
    workers = [
        context.Process(target=_claim_in_process, args=(
            "local", str(database.db_path), local_task["id"], local_task["version"], results,
        )),
        context.Process(target=_claim_in_process, args=(
            "remote", str(database.db_path), remote_task["id"], remote_task["version"], results,
        )),
    ]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(15)
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(5)
        assert [worker.exitcode for worker in workers] == [0, 0]
        outcomes = [results.get(timeout=3) for _ in workers]
    finally:
        results.close()
        results.join_thread()

    assert sum(1 for _kind, won in outcomes if won) == 1
    slot, _events, _active = read_resource_slot(database.db_path)
    assert slot["state"] == "HELD"
    assert slot["task_id"] in {local_task["id"], remote_task["id"]}


def test_verified_local_process_exit_releases_exact_holder(tmp_path):
    _database, tasks, _leases = make_environment(tmp_path / "local-release.db")
    task = tasks.create("local process", heavy_metadata())
    claimed = tasks.claim_next()
    assert claimed and claimed["id"] == task["id"]

    completed = tasks.complete(
        task["id"], verified_local_result(), execution_id=claimed["execution_id"]
    )

    slot, events, _active = read_resource_slot(tasks.repo.db.db_path)
    assert completed["status"] == "completed"
    assert slot["state"] == "FREE"
    assert events[0]["event_type"] == "RELEASED"


def test_missing_local_process_stop_evidence_moves_to_recovery_and_blocks_next_job(tmp_path):
    _database, tasks, _leases = make_environment(tmp_path / "local-recovery.db")
    first = tasks.create("first process", heavy_metadata())
    second = tasks.create("second process", heavy_metadata())
    claimed = tasks.claim_next()
    assert claimed and claimed["id"] == first["id"]

    with pytest.raises(ValueError, match="process-exit evidence"):
        tasks.complete(first["id"], {"results": []}, execution_id=claimed["execution_id"])

    recovered = tasks.retry_or_fail(
        first["id"], "execution result was ambiguous", execution_id=claimed["execution_id"]
    )
    slot, _events, _active = read_resource_slot(tasks.repo.db.db_path)
    assert recovered["status"] == "RECOVERY_REQUIRED"
    assert slot["state"] == "RECOVERY_REQUIRED"
    assert tasks.claim_next() is None
    assert tasks.repo.get(second["id"])["status"] == "queued"


def test_remote_verified_process_exit_releases_and_remote_failure_retains(tmp_path):
    database, tasks, leases = make_environment(tmp_path / "remote-release.db")
    task = tasks.create("remote process", heavy_metadata())
    register_worker(database, "worker-1")
    lease = leases.issue_and_claim(task["id"], "worker-1", "process.execute", task["version"])
    assert lease is not None
    claimed = tasks.repo.get(task["id"])
    accepted = leases.accept_result(
        task["id"], "worker-1", lease.lease_id, lease.fencing_token, claimed["version"],
        result=verified_remote_result(),
    )
    slot, _events, _active = read_resource_slot(database.db_path)
    assert accepted["status"] == "completed"
    assert slot["state"] == "FREE"

    failed_task = tasks.create("remote failure", heavy_metadata())
    register_worker(database, "worker-2")
    failed_lease = leases.issue_and_claim(
        failed_task["id"], "worker-2", "process.execute", failed_task["version"]
    )
    assert failed_lease is not None
    failed_claim = tasks.repo.get(failed_task["id"])
    failed = leases.accept_result(
        failed_task["id"], "worker-2", failed_lease.lease_id, failed_lease.fencing_token,
        failed_claim["version"], error="worker disconnected after dispatch",
    )
    slot, _events, _active = read_resource_slot(database.db_path)
    assert failed["status"] == "RECOVERY_REQUIRED"
    assert slot["state"] == "RECOVERY_REQUIRED"
    assert tasks.claim_next() is None


def test_approval_wait_retains_only_same_task_and_reissues_fencing_generation(tmp_path):
    database, tasks, _leases = make_environment(tmp_path / "approval.db")
    task = tasks.create("approval-gated process", heavy_metadata())
    claimed = tasks.claim_next()
    assert claimed is not None

    waiting = tasks.transition_task(
        task["id"], "WAITING_APPROVAL",
        {"metadata": {**task["metadata"], "approval_id": "approval-123"}},
    )
    slot_before, _events, _active = read_resource_slot(database.db_path)
    assert waiting["status"] == "WAITING_APPROVAL"
    assert slot_before["state"] == "WAITING_APPROVAL"
    old_token = slot_before["fencing_token"]

    queued = tasks.transition_task(task["id"], "QUEUED")
    resumed = tasks.repo.claim(task["id"], queued["version"])
    slot_after, _events, _active = read_resource_slot(database.db_path)
    assert resumed is not None
    assert slot_after["state"] == "HELD"
    assert slot_after["fencing_token"] == old_token + 1
    assert slot_after["holder_token"] == resumed["execution_id"]
    assert slot_after["holder_token"] != claimed["execution_id"]


def test_expired_remote_lease_moves_task_and_slot_to_recovery(tmp_path, monkeypatch):
    database, tasks, leases = make_environment(tmp_path / "lease-expiry.db")
    task = tasks.create("remote process", heavy_metadata())
    lease = leases.issue_and_claim(task["id"], "worker-1", "process.execute", task["version"])
    assert lease is not None
    with database.get_connection() as conn:
        conn.execute("UPDATE leases SET expires_at=0 WHERE lease_id=?", (lease.lease_id,))
        conn.commit()
    tasks.load_persisted_tasks()

    import backend.cluster.node_registry as node_registry_module
    import backend.cluster.heartbeat as heartbeat_module
    monkeypatch.setattr(node_registry_module.node_registry, "get_node", lambda _node: None)
    monkeypatch.setattr(heartbeat_module.heartbeat_manager, "evaluate_cluster_health", lambda: None)
    events = []
    runtime = SimpleNamespace(
        tasks=tasks,
        lease_manager=leases,
        dispatch_lock=RLock(),
        events=SimpleNamespace(publish=lambda *args, **kwargs: events.append((args, kwargs))),
    )

    from backend.runtime.engine import RuntimeEngine
    RuntimeEngine.recover_remote_tasks(runtime)

    slot, _events, _active = read_resource_slot(database.db_path)
    assert tasks.repo.get(task["id"])["status"] == "RECOVERY_REQUIRED"
    assert slot["state"] == "RECOVERY_REQUIRED"
    assert any(args[0] == "task.recovery_required" for args, _kwargs in events)


def test_emergency_stop_keeps_heavy_slot_held(tmp_path):
    database, tasks, leases = make_environment(tmp_path / "stop.db")
    task = tasks.create("remote process", heavy_metadata())
    lease = leases.issue_and_claim(task["id"], "worker-1", "process.execute", task["version"])
    assert lease is not None

    leases.emergency_stop("owner", "fleet recovery test")

    slot, _events, _active = read_resource_slot(database.db_path)
    assert slot["state"] == "RECOVERY_REQUIRED"
    assert tasks.repo.get(task["id"])["status"] == "RECOVERY_REQUIRED"
    second = tasks.create("blocked process", heavy_metadata())
    assert leases.issue_and_claim(second["id"], "worker-2", "process.execute", second["version"]) is None


def test_model_matrix_external_reservation_blocks_task_claim_and_releases_on_completion(tmp_path):
    database, tasks, _leases = make_environment(tmp_path / "model-matrix.db")
    job_id = "model-matrix:fixture-1"
    token = reserve_external_heavy_job(database.db_path, job_id)
    task = tasks.create("task blocked by model matrix", heavy_metadata())

    assert tasks.claim_next() is None
    evidence = {
        "kind": "model_matrix_requests_returned",
        "job_id": job_id,
        "fencing_token": token,
        "all_requests_returned": True,
        "case_ids": ["case-a", "case-b"],
    }
    digest = release_external_heavy_job(
        database.db_path, job_id, evidence, "model_matrix_all_requests_returned"
    )
    assert len(digest) == 64
    assert tasks.claim_next()["id"] == task["id"]


def test_external_slot_persists_across_database_restart_and_rejects_duplicate(tmp_path):
    path = tmp_path / "restart.db"
    Database(path)
    job_id = "model-matrix:restart-fixture"
    reserve_external_heavy_job(path, job_id)
    Database(path)

    slot, _events, _active = read_resource_slot(path)
    assert slot["state"] == "HELD"
    assert slot["task_id"] == job_id
    with pytest.raises(RuntimeError, match="already holds"):
        reserve_external_heavy_job(path, "model-matrix:duplicate")


def test_owner_reconciliation_requires_exact_active_task_list_and_records_release(tmp_path):
    database, tasks, _leases = make_environment(tmp_path / "owner-reconcile.db")
    task = tasks.create("recovery process", heavy_metadata())
    claimed = tasks.claim_next()
    tasks.retry_or_fail(task["id"], "lost execution receipt", execution_id=claimed["execution_id"])
    slot, _events, _active = read_resource_slot(database.db_path)
    evidence_path = tmp_path / "stopped.json"
    evidence_path.write_text(json.dumps({
        "stopped_task_ids": [task["id"]],
        "checked_at": "2026-12-02T16:00:00Z",
        "process_check": "Owner independently verified no process remains",
    }), encoding="utf-8")

    digest = owner_reconcile_heavy_slot(
        database.db_path, slot["task_id"], slot["holder_token"],
        evidence_path, "Owner confirmed the process is stopped",
    )

    released, events, active = read_resource_slot(database.db_path)
    assert len(digest) == 64
    assert released["state"] == "FREE"
    assert active == []
    assert tasks.repo.get(task["id"])["status"] == "failed"
    assert any(event["event_type"] == "RELEASED" for event in events)


def test_legacy_multiple_heavy_tasks_are_quarantined_until_owner_lists_all(tmp_path):
    path = tmp_path / "legacy-conflict.db"
    database = Database(path)
    tasks = TaskManager(TaskRepository(database))
    first = tasks.create("legacy first", heavy_metadata())
    second = tasks.create("legacy second", heavy_metadata())
    with database.get_connection() as conn:
        for task, execution_id in ((first, "legacy-exec-1"), (second, "legacy-exec-2")):
            conn.execute(
                "UPDATE tasks SET status='running',execution_id=?,assigned_knight='legacy-node' WHERE id=?",
                (execution_id, task["id"]),
            )
        conn.commit()

    Database(path)
    slot, _events, active = read_resource_slot(path)
    assert slot["state"] == "RECOVERY_REQUIRED"
    assert slot["task_id"] == "legacy-active-heavy-set"
    assert {item["task_id"] for item in active} == {first["id"], second["id"]}

    evidence_path = tmp_path / "legacy-stopped.json"
    evidence_path.write_text(json.dumps({
        "stopped_task_ids": sorted([first["id"], second["id"]]),
        "checked_at": "2026-12-02T16:00:00Z",
        "process_check": "Owner independently verified both legacy processes stopped",
    }), encoding="utf-8")
    owner_reconcile_heavy_slot(
        path, slot["task_id"], slot["holder_token"], evidence_path,
        "Owner reconciled all legacy heavy processes",
    )
    released, _events, active_after = read_resource_slot(path)
    assert released["state"] == "FREE"
    assert active_after == []
    assert tasks.repo.get(first["id"])["status"] == "failed"
    assert tasks.repo.get(second["id"])["status"] == "failed"


def test_network_paths_and_missing_controller_database_fail_closed(tmp_path):
    with pytest.raises(ValueError, match="existing local file"):
        reserve_external_heavy_job(tmp_path / "missing.db", "model-matrix:missing")
    with pytest.raises(ValueError, match="Shared-network SQLite"):
        reserve_external_heavy_job("//server/share/kingdom.db", "model-matrix:network")



def test_legacy_nonatomic_remote_lease_refuses_heavy_task(tmp_path):
    database, tasks, leases = make_environment(tmp_path / "legacy-lease.db")
    task = tasks.create("heavy task", heavy_metadata())
    with pytest.raises(ValueError, match="atomic issue_and_claim"):
        leases.issue_lease(task["id"], "worker-1", "process.execute")


def test_remote_unverified_success_result_is_recovery_not_completion(tmp_path):
    database, tasks, leases = make_environment(tmp_path / "remote-unverified.db")
    task = tasks.create("remote process", heavy_metadata())
    register_worker(database, "worker-1")
    lease = leases.issue_and_claim(task["id"], "worker-1", "process.execute", task["version"])
    claimed = tasks.repo.get(task["id"])
    accepted = leases.accept_result(
        task["id"], "worker-1", lease.lease_id, lease.fencing_token, claimed["version"],
        result={
            "output": {"kind": "native_tool", "tool": "process.run@1.0.0", "output": {}},
            "verification": {"state": "UNVERIFIED", "method": "none"},
        },
    )
    slot, _events, _active = read_resource_slot(database.db_path)
    assert accepted["status"] == "RECOVERY_REQUIRED"
    assert slot["state"] == "RECOVERY_REQUIRED"


def test_external_failure_is_retained_until_owner_reconciliation(tmp_path):
    path = tmp_path / "external-recovery.db"
    Database(path)
    job_id = "model-matrix:interrupted"
    reserve_external_heavy_job(path, job_id)
    mark_external_heavy_job_recovery(path, job_id, "CLI interrupted during inference")
    slot, _events, _active = read_resource_slot(path)
    assert slot["state"] == "RECOVERY_REQUIRED"
    with pytest.raises(RuntimeError, match="already holds"):
        reserve_external_heavy_job(path, "model-matrix:retry")


def test_owner_reconciliation_rejects_incomplete_active_task_evidence(tmp_path):
    database, tasks, _leases = make_environment(tmp_path / "owner-incomplete.db")
    first = tasks.create("first recovery process", heavy_metadata())
    second = tasks.create("second recovery process", heavy_metadata())
    first_claim = tasks.claim_next()
    tasks.retry_or_fail(first["id"], "ambiguous", execution_id=first_claim["execution_id"])
    # Simulate a second legacy heavy process discovered during recovery.
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE tasks SET status='RECOVERY_REQUIRED',execution_id='legacy-second' WHERE id=?",
            (second["id"],),
        )
        conn.commit()
    Database(database.db_path)
    slot, _events, _active = read_resource_slot(database.db_path)
    evidence_path = tmp_path / "incomplete.json"
    evidence_path.write_text(json.dumps({"stopped_task_ids": [first["id"]]}), encoding="utf-8")
    with pytest.raises(ValueError, match="exactly match every active heavy task"):
        owner_reconcile_heavy_slot(
            database.db_path, slot["task_id"], slot["holder_token"],
            evidence_path, "incomplete evidence",
        )
    retained, _events, _active = read_resource_slot(database.db_path)
    assert retained["state"] == "RECOVERY_REQUIRED"


def test_owner_cancellation_releases_only_preexecution_approval_hold(tmp_path):
    database, tasks, _leases = make_environment(tmp_path / "approval-cancel.db")
    task = tasks.create("approval process", heavy_metadata())
    claimed = tasks.claim_next()
    waiting = tasks.transition_task(
        task["id"], "WAITING_APPROVAL",
        {"metadata": {**task["metadata"], "approval_id": "approval-cancel"}},
    )
    slot, _events, _active = read_resource_slot(database.db_path)
    assert waiting["status"] == "WAITING_APPROVAL"
    assert slot["state"] == "WAITING_APPROVAL"

    cancelled = tasks.cancel(task["id"])

    released, events, _active = read_resource_slot(database.db_path)
    assert cancelled["status"] == "cancelled"
    assert released["state"] == "FREE"
    assert any(event["event_type"] == "RELEASED" for event in events)



def test_heavy_task_cannot_bypass_verified_completion_via_transition_task(tmp_path):
    database, tasks, _leases = make_environment(tmp_path / "transition-bypass.db")
    task = tasks.create("heavy process", heavy_metadata())
    claimed = tasks.claim_next()
    assert claimed and claimed["id"] == task["id"]
    with pytest.raises(ValueError, match="TaskManager.complete"):
        tasks.transition_task(task["id"], "completed", {"result": {"status": "unverified"}})
    assert tasks.get(task["id"])["status"].lower() == "running"
    held = tasks.retry_or_fail(task["id"], "simulated ambiguous result",
                               execution_id=claimed["execution_id"])
    assert held["status"] == "RECOVERY_REQUIRED"
    slot, _events, _active = read_resource_slot(database.db_path)
    assert slot["state"] == "RECOVERY_REQUIRED"


@pytest.mark.parametrize("authority_change", ["revoke", "remove_capability"])
def test_remote_claim_rechecks_live_worker_authority_inside_admission_transaction(tmp_path, authority_change):
    database, tasks, leases = make_environment(tmp_path / f"authority-{authority_change}.db")
    register_worker(database, "worker-authority")
    task = tasks.create("remote heavy task", heavy_metadata())

    # Model the normal dispatch path's successful pre-claim authorization read.
    from backend.cluster.capabilities import CapabilityAuthorizer
    with database.get_connection() as conn:
        assert CapabilityAuthorizer.is_capability_granted_in_transaction(
            conn, "worker-authority", "process.execute"
        )
        if authority_change == "revoke":
            conn.execute(
                "UPDATE knights SET node_state='REVOKED',status='REVOKED',granted_capabilities_json='[]' WHERE id=?",
                ("worker-authority",),
            )
        else:
            conn.execute(
                "UPDATE knights SET granted_capabilities_json='[]' WHERE id=?",
                ("worker-authority",),
            )
        conn.commit()

    # A revocation/capability change between the preliminary read and lease
    # admission must win; no task claim, lease or heavy-slot reservation occurs.
    lease = leases.issue_and_claim(
        task["id"], "worker-authority", "process.execute", task["version"]
    )
    assert lease is None
    assert tasks.repo.get(task["id"])["status"] == "queued"
    with database.get_connection() as conn:
        assert conn.execute("SELECT 1 FROM leases WHERE task_id=?", (task["id"],)).fetchone() is None
        slot = conn.execute(
            "SELECT state FROM resource_admissions WHERE resource_class='heavy'"
        ).fetchone()
    assert slot["state"] == "FREE"


def test_remote_claim_rejects_lease_scope_different_from_task_requirement(tmp_path):
    database, tasks, leases = make_environment(tmp_path / "scope-mismatch.db")
    register_worker(database, "worker-scope")
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE knights SET granted_capabilities_json=? WHERE id=?",
            (json.dumps(["compute", "process.execute"]), "worker-scope"),
        )
        conn.commit()
    task = tasks.create("remote heavy task", heavy_metadata())
    lease = leases.issue_and_claim(
        task["id"], "worker-scope", "compute", task["version"]
    )
    assert lease is None
    assert tasks.repo.get(task["id"])["status"] == "queued"


def test_legacy_light_lease_rejects_revoked_or_ungranted_worker(tmp_path):
    database, tasks, leases = make_environment(tmp_path / "legacy-light-lease.db")
    register_worker(database, "worker-light")
    task = tasks.create("light analysis", {"tool": "text.analyze@1.0.0", "capability": "compute"})
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE knights SET node_state='REVOKED',status='REVOKED',granted_capabilities_json='[]' WHERE id=?",
            ("worker-light",),
        )
        conn.commit()
    with pytest.raises(PermissionError, match="requested capability"):
        leases.issue_lease(task["id"], "worker-light", "compute")


def test_remote_claim_requires_every_additional_declared_capability(tmp_path):
    database, tasks, leases = make_environment(tmp_path / "additional-claim-capability.db")
    register_worker(database, "worker-additional")
    with database.get_connection() as conn:
        # Primary compute is granted; only the additional process capability is absent.
        conn.execute(
            "UPDATE knights SET granted_capabilities_json=? WHERE id=?",
            (json.dumps(["compute"]), "worker-additional"),
        )
        conn.commit()
    task = tasks.create("remote process task", {
        "tool": "process.run@1.0.0",
        "capability": "compute",
        "required_capabilities": ["process.execute"],
        "tool_parameters": {"argv": ["/bin/true"]},
    })
    # The primary compute grant alone is insufficient for a process tool.
    lease = leases.issue_and_claim(
        task["id"], "worker-additional", "compute", task["version"]
    )
    assert lease is None
    assert tasks.repo.get(task["id"])["status"] == "queued"
    with database.get_connection() as conn:
        assert conn.execute("SELECT 1 FROM leases WHERE task_id=?", (task["id"],)).fetchone() is None
        slot = conn.execute(
            "SELECT state FROM resource_admissions WHERE resource_class='heavy'"
        ).fetchone()
    assert slot["state"] == "FREE"


def test_remote_result_cannot_commit_after_additional_required_capability_is_removed(tmp_path):
    database, tasks, leases = make_environment(tmp_path / "additional-result-capability.db")
    register_worker(database, "worker-additional-result")
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE knights SET granted_capabilities_json=? WHERE id=?",
            (json.dumps(["compute", "process.execute"]), "worker-additional-result"),
        )
        conn.commit()
    task = tasks.create("remote process task", {
        "tool": "process.run@1.0.0",
        "capability": "compute",
        "required_capabilities": ["process.execute"],
        "tool_parameters": {"argv": ["/bin/true"]},
    })
    lease = leases.issue_and_claim(
        task["id"], "worker-additional-result", "compute", task["version"]
    )
    assert lease is not None
    claimed = tasks.repo.get(task["id"])

    # Simulate owner removal after the signed worker lease was issued.
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE knights SET granted_capabilities_json=? WHERE id=?",
            (json.dumps(["compute"]), "worker-additional-result"),
        )
        conn.commit()

    with pytest.raises(PermissionError, match="every required task capability"):
        leases.accept_result(
            task["id"], "worker-additional-result", lease.lease_id,
            lease.fencing_token, claimed["version"], result=verified_remote_result(),
        )
    assert tasks.repo.get(task["id"])["status"] == "leased"
    slot, _events, _active = read_resource_slot(database.db_path)
    assert slot["state"] == "HELD"
