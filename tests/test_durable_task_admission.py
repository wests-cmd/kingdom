"""Real SQLite admission races: no stale dispatcher can overwrite retained work."""
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from backend.runtime.tasks import TaskManager
from backend.storage.db import Database
from backend.storage.repository import TaskRepository


def managers(tmp_path):
    db = Database(tmp_path / "admission.db")
    return TaskManager(TaskRepository(db)), TaskManager(TaskRepository(db))


def metadata():
    return {"_mission_step_key": "mission:1:step", "mission_id": "mission",
            "mission_version": 1, "step_id": "step", "actor": "owner",
            "tool": "text.analyze@1.0.0", "tool_parameters": {"text": "approved"}}


def test_competing_dispatchers_admit_only_one_execution(tmp_path):
    first, second = managers(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(lambda manager: manager.create("approved", metadata()),
                             [first, second]))
    assert rows[0]["id"] == rows[1]["id"]
    assert rows[0]["execution_id"] == rows[1]["execution_id"]
    assert len(first.repo.list_all()) == 1
    assert first.claim_next()["id"] == rows[0]["id"]
    assert second.claim_next() is None


@pytest.mark.parametrize("terminal", ["completed", "cancelled"])
def test_stale_dispatcher_cannot_rewind_retained_task(tmp_path, terminal):
    first, second = managers(tmp_path)
    created = first.create("approved", metadata())
    if terminal == "completed":
        claimed = first.claim_next()
        assert claimed is not None
        first.complete(
            created["id"], {"receipt": "retained"},
            execution_id=claimed["execution_id"],
        )
    else:
        first.cancel(created["id"])
    before = first.repo.get(created["id"])
    repeated = second.create("approved", metadata())
    assert repeated == before == first.repo.get(created["id"])
    assert second.claim_next() is None


def test_changed_operation_cannot_reuse_step_identity(tmp_path):
    first, second = managers(tmp_path)
    created = first.create("approved", metadata())
    before = first.repo.get(created["id"])
    with pytest.raises(ValueError, match="conflicts"):
        second.create("changed", metadata())
    with pytest.raises(ValueError, match="conflicts"):
        second.create("approved", {**metadata(), "tool_parameters": {"text": "changed"}})
    assert first.repo.get(created["id"]) == before


def test_insert_only_does_not_replace_existing_task(tmp_path):
    first, _ = managers(tmp_path)
    created = first.create("original")
    before = first.repo.get(created["id"])
    assert first.repo.save({**created, "prompt": "replacement"}, create_only=True) is False
    assert first.repo.get(created["id"]) == before

def test_local_execution_identity_is_per_attempt_and_rejects_stale_results(tmp_path):
    tasks = TaskManager(TaskRepository(Database(tmp_path / "execution-identity.db")))
    created = tasks.create("retryable objective", {"max_attempts": 2})

    first = tasks.claim_next()
    assert first is not None
    first_execution = first["execution_id"]
    assert isinstance(first_execution, str) and first_execution

    requeued = tasks.retry_or_fail(
        created["id"], "transient first-attempt failure",
        execution_id=first_execution,
    )
    assert requeued["status"] == "queued"
    assert requeued["execution_id"] is None

    second = tasks.claim_next()
    assert second is not None
    second_execution = second["execution_id"]
    assert isinstance(second_execution, str) and second_execution
    assert second_execution != first_execution

    restarted = TaskManager(TaskRepository(Database(tasks.repo.db.db_path)))
    with pytest.raises(ValueError, match="execution identity"):
        restarted.complete(
            created["id"], {"receipt": "stale first attempt"},
            execution_id=first_execution,
        )
    assert restarted.repo.get(created["id"])["execution_id"] == second_execution
    assert restarted.repo.get(created["id"])["status"] == "running"

    with pytest.raises(ValueError, match="execution identity"):
        restarted.retry_or_fail(
            created["id"], "late first-attempt failure",
            execution_id=first_execution,
        )
    completed = restarted.complete(
        created["id"], {"receipt": "current second attempt"},
        execution_id=second_execution,
    )
    assert completed["status"] == "completed"
    assert completed["result"]["receipt"] == "current second attempt"

def test_scheduler_sees_tasks_admitted_by_another_controller_process(tmp_path):
    database_path = tmp_path / "cross-process-admission.db"
    repository_root = Path(__file__).resolve().parents[1]
    script = """
import json
import sys
import time
from pathlib import Path
from backend.runtime.tasks import TaskManager
from backend.storage.db import Database
from backend.storage.repository import TaskRepository

database = Database(sys.argv[1])
manager = TaskManager(TaskRepository(database))
if sys.argv[2] == "create":
    task = manager.create("visible across controller processes", {
        "actor": "owner",
        "tool": "text.analyze@1.0.0",
        "tool_parameters": {"text": "approved"},
    })
    print(json.dumps({"task": task}))
    raise SystemExit(0)

ready = Path(sys.argv[3])
gate = Path(sys.argv[4])
ready.write_text("ready", encoding="utf-8")
deadline = time.monotonic() + 15
while not gate.exists():
    if time.monotonic() >= deadline:
        raise TimeoutError("claim barrier was not released")
    time.sleep(0.01)
print(json.dumps({"task": manager.claim_next()}))
"""

    def run_create():
        completed = subprocess.run(
            [sys.executable, "-c", script, str(database_path), "create"],
            cwd=repository_root,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        return json.loads(completed.stdout.splitlines()[-1])["task"]

    created = run_create()
    gate = tmp_path / "release-claims"
    processes = []
    outcomes = []
    try:
        for index in range(2):
            ready = tmp_path / f"claim-ready-{index}"
            process = subprocess.Popen(
                [sys.executable, "-c", script, str(database_path), "claim",
                 str(ready), str(gate)],
                cwd=repository_root,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            processes.append(process)
            deadline = time.monotonic() + 20
            while not ready.exists():
                if process.poll() is not None:
                    stdout, stderr = process.communicate()
                    raise AssertionError(
                        f"Claim process exited before readiness: {stdout!r} {stderr!r}"
                    )
                if time.monotonic() >= deadline:
                    raise AssertionError("Claim process did not become ready")
                time.sleep(0.01)

        # Both independent processes have opened the same WAL database and
        # initialized their scheduler before either is allowed to claim.
        gate.write_text("go", encoding="utf-8")
        for process in processes:
            stdout, stderr = process.communicate(timeout=20)
            assert process.returncode == 0, stderr
            outcomes.append(json.loads(stdout.splitlines()[-1])["task"])
    finally:
        if not gate.exists():
            gate.write_text("abort", encoding="utf-8")
        for process in processes:
            if process.poll() is None:
                process.kill()
            if process.stdout is not None and process.stderr is not None:
                process.communicate()

    claims = [task for task in outcomes if task is not None]
    assert len(claims) == 1
    claimed = claims[0]
    assert claimed["id"] == created["id"]
    assert claimed["status"] == "running"
    assert claimed["execution_id"]

    retained = TaskRepository(Database(database_path)).get(created["id"])
    assert retained["status"] == "running"
    assert retained["execution_id"] == claimed["execution_id"]

