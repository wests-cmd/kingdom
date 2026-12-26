"""Create untrusted skill drafts; promotion requires a real independent test pipeline."""
import hashlib
import json
import re
from typing import Dict, Any, List, Optional

from backend.skills.models import Skill, SkillTrustLevel, SkillLifecycleState, SkillDependency
from backend.skills.lifecycle import SkillLifecycleManager
from backend.events.event_bus import event_bus


class SkillLearningEngine:
    def __init__(self, lifecycle_manager: Optional[SkillLifecycleManager] = None):
        # No synthetic tools, capabilities, or permissions are granted by default.
        self.lifecycle_manager = lifecycle_manager or SkillLifecycleManager()

    def learn_skill_from_examples(
        self,
        skill_name: str,
        description: str,
        example_texts: List[str],
        department: str = "Workflows"
    ) -> Dict[str, Any]:
        if not isinstance(skill_name, str) or not skill_name.strip():
            raise ValueError("Skill name is required")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("Skill description is required")
        if not isinstance(example_texts, list):
            raise ValueError("Examples must be a list of text")
        examples = [value.strip() for value in example_texts if isinstance(value, str) and value.strip()]
        if not examples:
            raise ValueError("At least one non-empty example is required")

        name = skill_name.strip()
        summary = description.strip()
        group = department.strip() if isinstance(department, str) else ""
        if not group:
            raise ValueError("Skill department is required")

        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64].strip("-")
        if not slug:
            raise ValueError("Skill name must contain letters or numbers")

        examples_digest = hashlib.sha256(
            json.dumps(examples, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        candidate_payload = {
            "name": name,
            "description": summary,
            "department": group,
            "examples_sha256": examples_digest,
        }
        candidate_digest = hashlib.sha256(
            json.dumps(candidate_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        skill_id = f"skill-{slug}-{candidate_digest[:10]}"

        existing = self.lifecycle_manager.skills.get(skill_id)
        if existing:
            return {
                "success": True,
                "skill": existing.model_dump(),
                "status": "DRAFT",
                "message": "The identical draft already exists; no record was overwritten.",
            }

        learned_skill = Skill(
            id=skill_id,
            name=name,
            version="0.1.0",
            description=summary,
            department=group,
            provenance="untrusted_examples",
            capability="skill.proposal",
            trust_level=SkillTrustLevel.UNTRUSTED,
            state=SkillLifecycleState.SAVED,
            security_status="UNVERIFIED",
            permissions=[],
            dependencies=SkillDependency(),
            metadata={
                "candidate_source": "demonstration",
                "example_count": len(examples),
                "source_examples_sha256": examples_digest,
                "candidate_sha256": candidate_digest,
                "execution_enabled": False,
                "promotion_blocked_reason": (
                    "No executable artifact or independently verified test receipt is attached."
                ),
            },
        )

        saved = self.lifecycle_manager.save(learned_skill)
        event_bus.publish(
            "skill.learned_candidate_created",
            {
                "skill_id": skill_id,
                "version": saved.version,
                "trust_level": SkillTrustLevel.UNTRUSTED.value,
                "execution_enabled": False,
                "source_examples_sha256": examples_digest,
            },
            source="learning_engine",
        )

        return {
            "success": True,
            "skill": saved.model_dump(),
            "status": "DRAFT",
            "message": (
                f"Draft descriptor '{name}' v{saved.version} was saved as untrusted metadata. "
                "Examples were not retained, no permissions were granted, and no executable skill was created."
            ),
        }

    def promotion_blocker(self, skill_id: str) -> Optional[str]:
        if skill_id not in self.lifecycle_manager.skills:
            return "Skill not found."
        return (
            "Promotion is blocked: this candidate has no executable artifact, isolated execution result, "
            "or independently verified test receipt."
        )

    def test_and_promote_skill(self, skill_id: str, governance_approved: bool = False) -> Dict[str, Any]:
        """Compatibility entry point that fails closed until real test evidence exists."""
        skill = self.lifecycle_manager.skills.get(skill_id)
        if not skill:
            return {"success": False, "status": "NOT_FOUND", "error": f"Skill {skill_id} not found."}

        blocker = self.promotion_blocker(skill_id)
        return {
            "success": False,
            "skill": skill.model_dump(),
            "status": "DRAFT",
            "error": blocker,
            "message": "No tests were executed and no lifecycle state was changed.",
        }


skill_learning_engine = SkillLearningEngine()
