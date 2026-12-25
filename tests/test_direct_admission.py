"""Exercise authenticated direct submissions against real SQLite and task execution."""

import asyncio
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
import sys
from pathlib import Path
from threading import Barrier

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from backend import api
from backend.events.event_bus import EventBus
from backend.runtime import harness_api
from backend.runtime.direct_admission import AdmissionConflict, DirectAdmission
from backend.runtime.engine import RuntimeEngine
from backend.runtime.harnesses import HarnessService
from backend.runtime.missions import MissionService
from backend.runtime.policy import ExecutionPolicy
from backend.runtime.tasks import TaskManager
from backend.security.approval_engine import ApprovalEngine
from backend.storage.db import Database
from backend.storage.repository import EventRepository, TaskRepository
from tests.auth_support import owner_client


@pytest.fixture
def installation(tmp_path, monkeypatch):
    path = tmp_path / "direct-admission.db"
    workspace = tmp_path / "workspace"
    monkeypatch.setenv("KINGDOM_WORKSPACE", str(workspace))

    def reopen():
        database = Database(path)
        runtime = RuntimeEngine()
        runtime.tasks = TaskManager(TaskRepository(database))
        runtime.events = EventBus(repository=EventRepository(database))
        runtime.execution_policy = ExecutionPolicy(database)
        runtime.security.approvals = ApprovalEngine(database=database)
        runtime.missions = MissionService(runtime, database)
        runtime.grant_computer_tools("coder", ["process.execute"], persist=False)
        monkeypatch.setattr(api, "engine", runtime)
        monkeypatch.setattr(harness_api, "service", lambda: HarnessService(runtime, database))
        return runtime

    app = FastAPI()
    app.include_router(api.router)
    app.include_router(harness_api.router)
    return app, workspace, reopen


def test_direct_task_http_retry_retains_completed_receipt(installation):
    app, _, reopen = installation
    engine = reopen()
    engine.set_autonomy(1)
    client = owner_client(app)
    body = {"prompt": "Count the words in this harmless text.",
            "metadata": {"tool": "text.analyze@1.0.0"}, "idempotency_key": "task-retry"}
    first = client.post("/tasks", json=body)
    assert first.status_code == 201, first.text
    created = first.json()
    assert client.post("/tasks", json=body).json() == created
    assert TestClient(app).post("/tasks", json=body).status_code in {401, 403}
    changed = client.post("/tasks", json={**body, "metadata": {"tool": "code.python.analyze@1.0.0"}})
    assert changed.status_code == 409
    assert client.post("/tasks", json={**body, "idempotency_key": " "}).status_code == 422

    asyncio.run(engine._process_next_task())
    completed = engine.tasks.repo.get(created["id"])
    assert completed["status"] == "completed"
    assert completed["result"]["results"][0]["verification"]["state"] == "VERIFIED"
    restarted = reopen()
    assert client.post("/tasks", json=body).json() == completed
    assert restarted.tasks.claim_next() is None
    assert len(restarted.tasks.repo.list_all()) == 1
    assert len(EventRepository(restarted.tasks.repo.db).query(event_type="task.queued")) == 1


def test_harness_retry_keeps_approval_and_runs_the_original_child_once(installation):
    app, workspace, reopen = installation
    engine = reopen()
    engine.set_autonomy(2)
    client = owner_client(app)
    program = ("from pathlib import Path; "
               "p = Path('receipt.txt'); p.write_text((p.read_text() if p.exists() else '') + 'once'); "
               "print('original')")
    profile = {"name": "Fixture", "argv": [sys.executable, "-c", program, "{prompt}"]}
    assert client.put("/harnesses/python", json=profile).status_code == 200
    path = "/harnesses/python/jobs"
    body = {"prompt": "Run the local receipt fixture", "cwd": "projects/receipt",
            "idempotency_key": "harness-retry"}
    first = client.post(path, json=body)
    assert first.status_code == 201, first.text
    task_id = first.json()["id"]
    assert not workspace.exists()
    asyncio.run(engine._process_next_task())
    waiting = engine.tasks.repo.get(task_id)
    assert waiting["status"] == "WAITING_APPROVAL"
    approval_id = waiting["metadata"]["approval_id"]
    assert not workspace.exists()

    changed_profile = {**profile, "argv": [sys.executable, "-c", "print('edited')", "{prompt}"]}
    assert client.put("/harnesses/python", json=changed_profile).status_code == 200
    restarted = reopen()
    assert TestClient(app).post(path, json=body).status_code in {401, 403}
    assert client.post(path, json=body).json() == waiting
    assert client.post(path, json={**body, "cwd": "projects/other"}).status_code == 409
    assert client.post("/harnesses/other/jobs", json=body).status_code == 409
    assert [row["id"] for row in restarted.security.approvals.list_requests()] == [approval_id]
    assert client.post(f"/security/approvals/{approval_id}/approve").status_code == 200
    asyncio.run(restarted._process_next_task())
    completed = restarted.tasks.repo.get(task_id)
    assert completed["status"] == "completed", completed
    assert completed["metadata"]["approval_id"] == approval_id
    assert restarted.security.approvals.get_request(approval_id)["status"] == "consumed"
    assert client.post(path, json=body).json() == completed
    asyncio.run(restarted._process_next_task())
    assert (workspace / "projects" / "receipt" / "receipt.txt").read_text() == "once"
    assert len(restarted.tasks.repo.list_all()) == 1


def test_parallel_controllers_commit_one_binding_and_keep_route_and_owner_scopes(tmp_path):
    path = tmp_path / "parallel.db"
    managers = [TaskManager(TaskRepository(Database(path))) for _ in range(2)]
    binding = DirectAdmission.bind("owner", "task", "same", prompt="One operation")
    barrier = Barrier(2)

    def submit(manager):
        barrier.wait(timeout=5)
        return manager.admit_direct("One operation", {"actor": "owner"}, binding)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, managers))
    assert results[0][0] == results[1][0]
    assert sorted(created for _, created in results) == [False, True]
    assert len(managers[0].repo.list_all()) == 1
    assert managers[0].claim_next()["id"] == binding.task_id
    assert managers[1].claim_next() is None
    other_owner = DirectAdmission.bind("other", "task", "same", prompt="One operation")
    other_route = DirectAdmission.bind("owner", "harness", "same", prompt="One operation")
    assert managers[0].retained_admission(other_owner) is None
    assert managers[0].retained_admission(other_route) is None


def test_competing_different_operations_cannot_share_a_retry_key(tmp_path):
    path = tmp_path / "racing-intents.db"
    managers = [TaskManager(TaskRepository(Database(path))) for _ in range(2)]
    barrier = Barrier(2)

    def submit(entry):
        manager, prompt = entry
        admission = DirectAdmission.bind("owner", "task", "shared-key", prompt=prompt)
        barrier.wait(timeout=5)
        try:
            return manager.admit_direct(prompt, {"actor": "owner"}, admission)[0]
        except AdmissionConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, zip(managers, ("First intent", "Second intent"))))
    retained = [result for result in results if result is not None]
    assert len(retained) == 1
    assert managers[0].repo.list_all() == retained

def test_direct_admission_identity_survives_real_process_restart_and_rejects_changed_intent(
    tmp_path,
):
    path = tmp_path / "process-restart.db"
    Database(path)

    script = """
import json
import sys
from backend.runtime.direct_admission import AdmissionConflict, DirectAdmission
from backend.runtime.tasks import TaskManager
from backend.storage.db import Database
from backend.storage.repository import TaskRepository

database = Database(sys.argv[1])
manager = TaskManager(TaskRepository(database))
prompt = sys.argv[2]
metadata = {"actor": "owner", "actor_id": "owner"}
admission = DirectAdmission.bind(
    "owner", "task", "process-restart-key",
    prompt=prompt, metadata=metadata,
)
try:
    task, created = manager.admit_direct(prompt, metadata, admission)
    print(json.dumps({"status": "ok", "id": task["id"], "created": created}))
except AdmissionConflict:
    print(json.dumps({"status": "conflict"}))
"""

    def run_process(prompt):
        completed = subprocess.run(
            [sys.executable, "-c", script, str(path), prompt],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        try:
            return json.loads(completed.stdout)
        except ValueError as error:
            raise AssertionError(
                f"Child process returned invalid admission evidence: {completed.stdout!r}"
            ) from error

    first = run_process("same approved objective")
    restarted = run_process("same approved objective")
    conflicting = run_process("different objective")

    assert first["status"] == "ok" and first["created"] is True
    assert restarted == {"status": "ok", "id": first["id"], "created": False}
    assert conflicting == {"status": "conflict"}
    retained = TaskRepository(Database(path)).list_all()
    assert len(retained) == 1
    assert retained[0]["id"] == first["id"]
    assert retained[0]["idempotency_key"].startswith("direct-v1:")

