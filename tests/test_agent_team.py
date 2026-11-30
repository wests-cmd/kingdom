import json
import subprocess
from types import SimpleNamespace

import pytest

from backend.runtime.agent_team import AgentTeamService
from backend.runtime.harnesses import HarnessConfig, validate_config


class FakeTasks:
    def __init__(self):
        self.rows = {}

    def get(self, ident):
        return self.rows.get(ident)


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

    def cancel_task(self, ident):
        self.tasks.rows[ident]["status"] = "cancellation_requested"


def service(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    project = workspace / "projects" / "demo"
    project.mkdir(parents=True)
    subprocess.run(["git", "init"], cwd=project, check=True, capture_output=True, text=True)
    subprocess.run(
        ["git", "-c", "user.name=Kingdom Tests", "-c", "user.email=kingdom-tests@example.invalid",
         "commit", "--allow-empty", "-m", "test baseline"],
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


def test_review_pass_never_counts_as_test_acceptance_or_merge(tmp_path, monkeypatch):
    team, engine, _ = service(tmp_path, monkeypatch)
    run = create(team)
    complete(engine, run["implementation_task_id"], "Implementation finished.")
    team.tick()
    run = team.get(run["id"])
    complete(engine, run["review_task_id"], review("PASS"))
    team.tick()
    run = team.get(run["id"])
    assert run["status"] == "needs_independent_tests"
    assert run["release_allowed"] is False
    assert run["merge_allowed"] is False
    assert run["review"]["tests_observed"][0]["status"] == "not_run"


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
    assert team.get(run["id"])["status"] == "needs_independent_tests"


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
    assert team.get(first["id"])["status"] == "needs_independent_tests"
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
    run["review"] = {
        "verdict": "CHANGES_REQUESTED",
        "summary": "s" * 1600,
        "findings": [{
            "severity": "high", "file": "f" * 300, "line": 42,
            "message": "m" * 1200, "evidence": "e" * 2000,
        } for _ in range(40)],
        "tests_observed": [],
    }
    assert len(team._implementation_prompt(run)) <= 4000
