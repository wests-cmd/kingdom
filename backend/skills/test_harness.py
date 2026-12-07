"""Fail-closed skill manifest inspection; this module does not execute skill code."""
from typing import Dict, Any
from backend.skills.models import Skill


class SkillTestHarness:
    def run_skill_tests(self, skill: Skill) -> Dict[str, Any]:
        manifest_valid = bool(skill.id and skill.version)
        permissions_valid = not any(permission in {"admin:all", "*"} for permission in skill.permissions)

        result = {
            "skill_id": skill.id,
            "version": skill.version,
            "manifest_valid": manifest_valid,
            "permissions_valid": permissions_valid,
            "functional_pass": False,
            "security_pass": False,
            "passed": False,
            "status": "NOT_RUN",
            "tests_executed": 0,
            "reason": (
                "No isolated executable adapter is registered; manifest inspection is not functional "
                "or sandbox-security testing."
            ),
        }
        if not manifest_valid:
            result.update({
                "status": "BLOCKED",
                "reason": "Skill identity and version are required before testing.",
            })
        elif not permissions_valid:
            result.update({
                "status": "BLOCKED",
                "reason": "Skill requests an unrestricted permission.",
            })
        return result
