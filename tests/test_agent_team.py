import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.runtime.agent_team import AgentTeamService
from backend.runtime.harnesses import HarnessConfig, validate_config


class FakeTasks:
    def __init__(self):
        self.rows = {}

    def get(self, ident):
        return self.rows.get(ident)

    def retained_admission(self, admission):
        task = self.rows.get(admission.task_id)
        if task and task.get("idempotency_key") != admission.fingerprint:
            raise ValueError("fake idempotency conflict")
        return task


class FakeHarness:
    def __init__(self, engine):
        self.engine = engine
        self.profiles = {
            "codex-work": {"id": "codex-work", "name": "Codex implementer", "kind": "codex",
                           "execution_mode": "workspace_write", "revision": "codex-rev-1"},
            "claude-review": {"id": "claude-review", "name": "Claude reviewer", "kind": "claude",
                              "execution_mode": "read_only", "revision": "claude-rev-1"},
            "claude-work": {"id": "claude-work", "name": "Claude implementer", "kind": "claude",
                            "execution_mode": "workspace_write", "revision": "claude-rev-2"},
            "codex-review": {"id": "codex-review", "name": "Codex reviewer", "kind": "codex",
                             "execution_mode": "read_only", "revision": "codex-rev-2"},
        }
        self.submissions = []

    def get(self, ident):
        return self.profiles.get(ident)

    def submit(self, ident, prompt, cwd, *, expected_revision=None, admission=None):
        assert self.profiles[ident]["revision"] == expected_revision
        task_id = admission.task_id
        if task_id not in self.engine.tasks.rows:
            task = {"id": task_id, "status": "queued", "metadata": {
                "tool": "harness.run@1.0.0", "harness_id": ident,
                "harness_revision": self.profiles[ident]["revision"],
                "prompt": prompt, "cwd": cwd,
            }}
            self.engine.tasks.rows[task_id] = task
            self.submissions.append((ident, prompt, cwd, task_id))
        return self.engine.tasks.rows[task_id]


class FakeEngine:
    def __init__(self):
        self.tasks = FakeTasks()
        self.events = SimpleNamespace(publish=lambda *args, **kwargs: None)

    def submit_task(self, prompt, metadata, admission=None):
        task_id = admission.task_id
        existing = self.tasks.rows.get(task_id)
        if existing:
            return existing
        task = {
            "id": task_id, "status": "queued", "prompt": prompt,
            "metadata": metadata, "idempotency_key": admission.fingerprint,
        }
        self.tasks.rows[task_id] = task
        return task

    def cancel_task(self, ident):
        self.tasks.rows[ident]["status"] = "cancellation_requested"


def service(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    project = workspace / "projects" / "demo"
    project.mkdir(parents=True)
    tests_dir = project / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_agent_team.py").write_text("def test_placeholder():\n    assert True\n")
    (tests_dir / "test_harness_connections.py").write_text("def test_placeholder():\n    assert True\n")
    subprocess.run(["git", "init"], cwd=project, check=True, capture_output=True, text=True)
    subprocess.run(["git", "add", "-A"], cwd=project, check=True, capture_output=True, text=True)
    subprocess.run(
        ["git", "-c", "user.name=Kingdom Tests", "-c", "user.email=kingdom-tests@example.invalid",
         "commit", "-m", "test baseline"],
        cwd=project, check=True, capture_output=True, text=True,
    )
    monkeypatch.setenv("KINGDOM_WORKSPACE", str(workspace))
    engine = FakeEngine()
    harness = FakeHarness(engine)
    from backend.storage.db import Database
    instance = AgentTeamService(Database(tmp_path / "teams.db"), engine, harness_service=harness)
    return instance, engine, harness


def complete(engine, task_id, output, *, verified=True, exit_code=0):
    engine.tasks.rows[task_id].update({
        "status": "completed",
        "result": {"results": [{
            "verification": {"state": "VERIFIED" if verified else "UNVERIFIED"},
            "outcome": {"kind": "native_tool", "tool": "harness.run@1.0.0",
                        "output": {"exit_code": exit_code, "output": output, "output_truncated": False}},
        }]},
    })


def complete_test(engine, task_id, output="5 passed in 0.2s", *, exit_code=0):
    engine.tasks.rows[task_id].update({
        "status": "completed",
        "result": {"results": [{
            "verification": {"state": "VERIFIED"},
            "outcome": {"kind": "native_tool", "tool": "process.run@1.0.0",
                        "output": {"exit_code": exit_code, "output": output, "output_truncated": False}},
        }]},
    })


def patch_project_report(monkeypatch, *, state="tests_passed", tests_passed=True, tests_run=5):
    def report(task):
        return {
            "task_id": task["id"], "project": "kingdom",
            "source_revision": task["metadata"]["project_test"]["source_revision"],
            "state": state, "tests_passed": tests_passed, "tests_run": tests_run,
            "scope": "Approved command test summary only.",
        }
    monkeypatch.setattr("backend.runtime.project_tests.report", report)


def review(verdict="PASS", findings=None):
    return json.dumps({
        "verdict": verdict, "summary": "Reviewed the current source tree.",
        "findings": findings or [],
        "tests_observed": [{"command": "pytest -q", "status": "not_run", "note": "No test receipt was supplied"}],
    })


def create(service, key="team-1", max_attempts=1):
    return service.create(
        idempotency_key=key, objective="Fix the demonstrated regression and add a focused test.",
        cwd="projects/demo", implementer_id="codex-work", reviewer_id="claude-review",
        max_attempts=max_attempts, usage_confirmed=True, owner_id="test-owner",
    )


def test_codex_and_claude_profiles_require_explicit_safe_modes(tmp_path):
    executable = tmp_path / "fake-cli"
    executable.write_text("test executable")
    codex = HarnessConfig(
        name="Codex reviewer", kind="codex", execution_mode="read_only",
        argv=[str(executable), "exec", "--sandbox", "read-only", "--ask-for-approval", "never", "{prompt}"],
    )
    assert validate_config(codex).execution_mode == "read_only"
    claude = HarnessConfig(
        name="Claude reviewer", kind="claude", execution_mode="read_only",
        argv=[str(executable), "-p", "--permission-mode", "plan", "{prompt}"],
    )
    assert validate_config(claude).execution_mode == "read_only"
    unsafe = HarnessConfig(
        name="Codex reviewer", kind="codex", execution_mode="read_only",
        argv=[str(executable), "exec", "--sandbox", "workspace-write", "--ask-for-approval", "never", "{prompt}"],
    )
    with pytest.raises(ValueError):
        validate_config(unsafe)
    bypass = HarnessConfig(
        name="Claude writer", kind="claude", execution_mode="workspace_write",
        argv=[str(executable), "-p", "--permission-mode", "acceptEdits",
              "--dangerously-bypass-approvals-and-sandbox", "{prompt}"],
    )
    with pytest.raises(ValueError):
        validate_config(bypass)


def test_team_queues_implementer_then_cross_provider_read_only_review(tmp_path, monkeypatch):
    team, engine, harness = service(tmp_path, monkeypatch)
    run = create(team)
    assert run["status"] == "implementation_queued"
    assert len(harness.submissions) == 1
    assert harness.submissions[0][0] == "codex-work"
    assert run["review_task_id"] is None

    complete(engine, run["implementation_task_id"], "Implementation finished.")
    team.tick()
    run = team.get(run["id"])
    assert run["status"] == "review_queued"
    assert len(harness.submissions) == 2
    assert harness.submissions[1][0] == "claude-review"
    assert "read-only" in harness.submissions[1][1].lower()
    assert "Do not edit files" in harness.submissions[1][1]


def test_review_pass_runs_receipt_verified_project_tests_before_owner_review(tmp_path, monkeypatch):
    team, engine, _ = service(tmp_path, monkeypatch)
    run = create(team)
    complete(engine, run["implementation_task_id"], "Implementation finished.")
    team.tick()
    run = team.get(run["id"])
    complete(engine, run["review_task_id"], review("PASS"))
    team.tick()
    run = team.get(run["id"])
    assert run["status"] == "test_queued"
    assert run["test_task_id"]
    test_task = engine.tasks.rows[run["test_task_id"]]
    assert test_task["metadata"]["tool"] == "process.run@1.0.0"
    assert test_task["metadata"]["project_test"]["project"] == "kingdom"
    assert "subtasks" not in test_task["metadata"]
    patch_project_report(monkeypatch)
    complete_test(engine, run["test_task_id"])
    team.tick()
    run = team.get(run["id"])
    assert run["status"] == "needs_owner_review"
    assert run["test_report"]["tests_passed"] is True
    assert run["test_report"]["tests_run"] == 5
    assert run["release_allowed"] is False
    assert run["merge_allowed"] is False
    assert run["review"]["tests_observed"][0]["status"] == "not_run"
    assert [item["stage"] for item in run["task_history"]] == ["implementation", "review", "test"]


def test_review_findings_trigger_bounded_repair_and_second_review(tmp_path, monkeypatch):
    team, engine, harness = service(tmp_path, monkeypatch)
    run = create(team, max_attempts=2)
    first_implementation = run["implementation_task_id"]
    complete(engine, first_implementation, "First implementation.")
    team.tick()
    run = team.get(run["id"])
    complete(engine, run["review_task_id"], review("CHANGES_REQUESTED", [{
        "severity": "high", "file": "backend/example.py", "line": 12,
        "message": "Missing input validation.", "evidence": "The changed handler accepts an unchecked value.",
    }]))
    team.tick()
    run = team.get(run["id"])
    assert run["attempt"] == 2
    assert run["status"] == "implementation_queued"
    assert run["implementation_task_id"] != first_implementation
    assert "Missing input validation" in harness.submissions[-1][1]

    complete(engine, run["implementation_task_id"], "Repaired implementation.")
    team.tick()
    run = team.get(run["id"])
    complete(engine, run["review_task_id"], review("PASS"))
    team.tick()
    run = team.get(run["id"])
    assert run["status"] == "test_queued"
    patch_project_report(monkeypatch)
    complete_test(engine, run["test_task_id"])
    team.tick()
    assert team.get(run["id"])["status"] == "needs_owner_review"


def test_unverified_implementation_never_reaches_reviewer(tmp_path, monkeypatch):
    team, engine, harness = service(tmp_path, monkeypatch)
    run = create(team)
    complete(engine, run["implementation_task_id"], "unverified output", verified=False)
    team.tick()
    run = team.get(run["id"])
    assert run["status"] == "needs_owner_review"
    assert run["review_task_id"] is None
    assert len(harness.submissions) == 1


def test_malformed_review_is_held_and_not_promoted(tmp_path, monkeypatch):
    team, engine, _ = service(tmp_path, monkeypatch)
    run = create(team)
    complete(engine, run["implementation_task_id"], "Implementation finished.")
    team.tick()
    run = team.get(run["id"])
    complete(engine, run["review_task_id"], "PASS: looks good")
    team.tick()
    run = team.get(run["id"])
    assert run["status"] == "needs_owner_review"
    assert run["release_allowed"] is False


def test_team_idempotency_and_provider_separation(tmp_path, monkeypatch):
    team, _, harness = service(tmp_path, monkeypatch)
    first = create(team, key="stable-key")
    second = create(team, key="stable-key")
    assert first["id"] == second["id"]
    assert len(harness.submissions) == 1
    with pytest.raises(ValueError):
        team.create(
            idempotency_key="stable-key", objective="Different objective",
            cwd="projects/demo", implementer_id="codex-work", reviewer_id="claude-review",
            usage_confirmed=True, owner_id="test-owner",
        )
    with pytest.raises(ValueError):
        team.create(
            idempotency_key="same-provider", objective="Review this",
            cwd="projects/demo", implementer_id="codex-work", reviewer_id="codex-review",
            usage_confirmed=True, owner_id="test-owner",
        )


def test_failed_implementation_is_not_replayed_automatically(tmp_path, monkeypatch):
    team, engine, harness = service(tmp_path, monkeypatch)
    run = create(team)
    complete(engine, run["implementation_task_id"], "process failed", exit_code=1)
    team.tick()
    run = team.get(run["id"])
    assert run["status"] == "needs_owner_review"
    assert len(harness.submissions) == 1



def test_agent_team_api_requires_existing_usage_confirmation():
    from pydantic import ValidationError
    from backend.runtime.agent_team_api import CreateTeam

    values = {
        "idempotency_key": "api-team-1",
        "objective": "Implement one bounded repair.",
        "implementer_id": "codex-work",
        "reviewer_id": "claude-review",
    }
    with pytest.raises(ValidationError):
        CreateTeam(**values)
    request = CreateTeam(**values, usage_confirmed=True)
    assert request.usage_confirmed is True



def test_only_one_active_engineering_team_is_allowed(tmp_path, monkeypatch):
    team, engine, _ = service(tmp_path, monkeypatch)
    first = create(team, key="one")
    with pytest.raises(ValueError, match="One engineering team is already active"):
        create(team, key="two")

    complete(engine, first["implementation_task_id"], "Implementation finished.")
    team.tick()
    first = team.get(first["id"])
    complete(engine, first["review_task_id"], review("PASS"))
    team.tick()
    first = team.get(first["id"])
    assert first["status"] == "test_queued"
    with pytest.raises(ValueError, match="One engineering team is already active"):
        create(team, key="two")
    patch_project_report(monkeypatch)
    complete_test(engine, first["test_task_id"])
    team.tick()
    assert team.get(first["id"])["status"] == "needs_owner_review"
    second = create(team, key="two")
    assert second["status"] == "implementation_queued"


def test_cancel_does_not_claim_termination_without_task_confirmation(tmp_path, monkeypatch):
    team, engine, _ = service(tmp_path, monkeypatch)
    run = create(team)
    engine.tasks.rows[run["implementation_task_id"]]["status"] = "running"
    stopped = team.cancel(run["id"])
    assert stopped["status"] == "needs_owner_review"
    assert "termination" in stopped["last_error"].lower()


def test_receipt_must_match_the_admitted_profile_revision(tmp_path, monkeypatch):
    team, engine, _ = service(tmp_path, monkeypatch)
    run = create(team)
    task = engine.tasks.rows[run["implementation_task_id"]]
    task["metadata"]["harness_revision"] = "different-profile-revision"
    complete(engine, run["implementation_task_id"], "Implementation finished.")
    team.tick()
    state = team.get(run["id"])
    assert state["status"] == "needs_owner_review"
    assert state["review_task_id"] is None



def test_failed_task_with_partial_workspace_effects_requires_owner_review_on_stop(tmp_path, monkeypatch):
    team, engine, _ = service(tmp_path, monkeypatch)
    run = create(team)
    engine.tasks.rows[run["implementation_task_id"]]["status"] = "failed"
    stopped = team.cancel(run["id"])
    assert stopped["status"] == "needs_owner_review"
    assert "workspace effects" in stopped["last_error"].lower()



def test_team_requires_an_existing_clean_git_repository_root(tmp_path, monkeypatch):
    team, _, _ = service(tmp_path, monkeypatch)
    dirty_file = tmp_path / "workspace" / "projects" / "demo" / "uncommitted.txt"
    dirty_file.write_text("owner work must not be overwritten")
    with pytest.raises(ValueError, match="clean Git working tree"):
        create(team, key="dirty-workspace")



def test_repair_prompt_stays_within_harness_prompt_budget(tmp_path, monkeypatch):
    team, _, _ = service(tmp_path, monkeypatch)
    run = create(team)
    run["objective"] = "x" * 1800
    run["repair_feedback"] = {
        "verdict": "CHANGES_REQUESTED",
        "summary": "s" * 1600,
        "findings": [{
            "severity": "high", "file": "f" * 300, "line": 42,
            "message": "m" * 1200, "evidence": "e" * 2000,
        } for _ in range(40)],
        "tests_observed": [],
    }
    assert len(team._implementation_prompt(run)) <= 4000



def test_receipt_verified_test_failure_triggers_bounded_repair(tmp_path, monkeypatch):
    team, engine, harness = service(tmp_path, monkeypatch)
    run = create(team, max_attempts=2)
    complete(engine, run["implementation_task_id"], "Implementation finished.")
    team.tick()
    run = team.get(run["id"])
    complete(engine, run["review_task_id"], review("PASS"))
    team.tick()
    run = team.get(run["id"])
    patch_project_report(monkeypatch, state="process_failed", tests_passed=False, tests_run=0)
    complete_test(engine, run["test_task_id"], "1 failed, 4 passed in 0.2s", exit_code=1)
    team.tick()
    run = team.get(run["id"])
    assert run["attempt"] == 2
    assert run["status"] == "implementation_queued"
    assert "1 failed" in run["repair_feedback"]["summary"]
    assert any(item["stage"] == "test" for item in run["task_history"])
    assert "failing focused tests" in harness.submissions[-1][1]



def test_emergency_stop_pauses_team_progress_and_blocks_new_runs(tmp_path, monkeypatch):
    team, engine, harness = service(tmp_path, monkeypatch)
    run = create(team)
    with team.db.get_connection() as conn:
        conn.execute(
            "INSERT INTO runtime_state(key,value_json,updated_at) VALUES('runtime_emergency_stop','{}',0)"
        )
        conn.commit()
    complete(engine, run["implementation_task_id"], "Implementation finished.")
    team.tick()
    paused = team.get(run["id"])
    assert paused["status"] == "implementation_queued"
    assert paused["review_task_id"] is None
    assert len(harness.submissions) == 1
    with pytest.raises(ValueError, match="emergency stop"):
        create(team, key="blocked-by-stop")


def test_cancel_with_unrecorded_dispatch_never_claims_cancellation(tmp_path, monkeypatch):
    team, _, _ = service(tmp_path, monkeypatch)
    run = create(team)
    state = team.get(run["id"])
    state["implementation_task_id"] = None
    state["task_history"] = []
    state["status"] = "implementation_dispatch_pending"
    team._save(state, state["revision"])
    stopped = team.cancel(run["id"])
    assert stopped["status"] == "needs_owner_review"
    assert "termination" in stopped["last_error"].lower()



def test_project_test_runner_is_packaged_as_runtime_dependency():
    root = Path(__file__).resolve().parents[1]
    runtime_requirements = (root / "requirements.txt").read_text().splitlines()
    development_requirements = (root / "requirements-dev.txt").read_text().splitlines()
    assert "pytest==9.1.1" in runtime_requirements
    assert "pytest==9.1.1" not in development_requirements


def test_source_runtime_uses_project_test_runner_module(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    command = AgentTeamService._test_runner_command()
    assert command == [sys.executable, "-m", "backend.runtime.project_test_runner"]


def test_frozen_runtime_uses_sibling_project_test_runner(monkeypatch, tmp_path):
    backend = tmp_path / "kingdom-backend"
    runner = tmp_path / "kingdom-test-runner"
    backend.write_text("backend")
    runner.write_text("runner")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "executable", str(backend))
    assert AgentTeamService._test_runner_command() == [str(runner)]


def test_frozen_windows_runtime_uses_exe_test_runner(monkeypatch, tmp_path):
    backend = tmp_path / "kingdom-backend.exe"
    runner = tmp_path / "kingdom-test-runner.exe"
    backend.write_text("backend")
    runner.write_text("runner")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", str(backend))
    assert AgentTeamService._test_runner_command() == [str(runner)]
