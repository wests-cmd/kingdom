import pytest
from fastapi import HTTPException

from backend import api
from backend.skills.learning_engine import SkillLearningEngine
from backend.skills.lifecycle import SkillLifecycleManager
from backend.skills.models import SkillLifecycleState, SkillTrustLevel


def isolated_skill_catalog(monkeypatch):
    manager = SkillLifecycleManager()
    learner = SkillLearningEngine(manager)
    monkeypatch.setattr(api, "lifecycle_manager", manager)
    monkeypatch.setattr(api, "skill_learning_engine", learner)
    monkeypatch.setattr(api.engine, "skills_manager", manager)
    return manager, learner


def test_teaching_registers_in_runtime_catalog_and_blocked_promotion_keeps_approval(monkeypatch):
    manager, learner = isolated_skill_catalog(monkeypatch)
    consumed = []

    def consume(*args, **kwargs):
        consumed.append((args, kwargs))
        return True

    monkeypatch.setattr(api.engine.security.approvals, "consume", consume)
    result = api.teach_new_skill(api.TeachSkillRequest(
        name="Invoice extraction",
        description="Extract invoice line items",
        examples=["private example text must not be retained"],
    ))
    skill_id = result["skill"]["id"]

    assert manager is api.engine.skills_manager
    assert learner.lifecycle_manager is manager
    assert skill_id in manager.skills
    assert manager.skills[skill_id].trust_level == SkillTrustLevel.UNTRUSTED
    assert manager.skills[skill_id].state == SkillLifecycleState.SAVED
    assert manager.skills[skill_id].metadata["execution_enabled"] is False

    with pytest.raises(HTTPException) as raised:
        api.promote_learned_skill(skill_id, approval_id="single-use-owner-approval")

    assert raised.value.status_code == 409
    assert consumed == []
    assert manager.skills[skill_id].state == SkillLifecycleState.SAVED


def test_unknown_skill_does_not_consume_owner_approval(monkeypatch):
    isolated_skill_catalog(monkeypatch)
    consumed = []
    monkeypatch.setattr(
        api.engine.security.approvals,
        "consume",
        lambda *args, **kwargs: consumed.append((args, kwargs)) or True,
    )

    with pytest.raises(HTTPException) as raised:
        api.promote_learned_skill("missing-skill", approval_id="single-use-owner-approval")

    assert raised.value.status_code == 404
    assert consumed == []
