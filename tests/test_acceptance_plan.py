"""Structural checks for the release acceptance matrix; not release evidence."""
from copy import deepcopy
import json

from scripts.check_acceptance_matrix import DEFAULT_PLAN, validate_plan


def load_plan():
    return json.loads(DEFAULT_PLAN.read_text(encoding="utf-8"))


def test_repository_acceptance_plan_has_100_distinct_cases_and_no_claimed_passes():
    plan = load_plan()
    assert validate_plan(plan) == []
    assert len({case["id"] for case in plan["cases"]}) == 100
    assert all(case["evidence"] == [] for case in plan["cases"])
    assert all(case["coverage_status"] != "VERIFIED" for case in plan["cases"])


def test_duplicate_acceptance_id_is_rejected():
    plan = load_plan()
    plan["cases"][1]["id"] = plan["cases"][0]["id"]
    assert any("missing or duplicated" in error for error in validate_plan(plan))


def test_unknown_coverage_status_is_rejected():
    plan = load_plan()
    plan["cases"][0]["coverage_status"] = "PASS"
    assert any("coverage_status is invalid" in error for error in validate_plan(plan))


def test_missing_source_reference_is_rejected(tmp_path):
    plan = load_plan()
    plan["cases"][0]["source_test_refs"] = ["tests/does_not_exist.py"]
    errors = validate_plan(plan, tmp_path)
    assert any("referenced source path does not exist" in error for error in errors)


def test_case_count_is_not_satisfied_by_duplicate_rows():
    plan = load_plan()
    plan["cases"][-1] = deepcopy(plan["cases"][0])
    errors = validate_plan(plan)
    assert any("missing or duplicated" in error for error in errors)
    assert any("case IDs must be exactly" in error for error in errors)
