#!/usr/bin/env python3
"""Validate the structure and source-path mappings of Kingdom's 100-case acceptance plan.

This validates the plan only. It does not execute tests or claim any acceptance result.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PLAN = ROOT / "docs" / "acceptance" / "acceptance-100.json"
ALLOWED_STATUSES = {"SOURCE_CANDIDATE", "GAP", "EXTERNAL_REQUIRED"}


def validate_plan(plan: Any, root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    if not isinstance(plan, dict):
        return ["plan must be a JSON object"]
    if plan.get("schema_version") != 1:
        errors.append("schema_version must equal 1")
    if plan.get("plan_id") != "KINGDOM-ACCEPTANCE-100":
        errors.append("plan_id must be KINGDOM-ACCEPTANCE-100")
    if plan.get("minimum_distinct_cases") != 100:
        errors.append("minimum_distinct_cases must equal 100")
    if plan.get("tested_claims") != 0:
        errors.append("tested_claims must remain 0 until a separate evidence workflow records results")
    if not isinstance(plan.get("description"), str) or not plan["description"].strip():
        errors.append("description must be nonempty")
    groups = plan.get("groups")
    if not isinstance(groups, list) or len(groups) != 10:
        errors.append("groups must contain exactly 10 entries")
        groups = []
    group_counts: dict[str, int] = {}
    group_names: set[str] = set()
    for index, group in enumerate(groups):
        if not isinstance(group, dict):
            errors.append(f"groups[{index}] must be an object")
            continue
        name = group.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append(f"groups[{index}].name must be nonempty")
            continue
        if name in group_names:
            errors.append(f"duplicate group: {name}")
        group_names.add(name)
        if group.get("required_cases") != 10:
            errors.append(f"{name}: required_cases must equal 10")

    cases = plan.get("cases")
    if not isinstance(cases, list) or len(cases) != 100:
        errors.append("cases must contain exactly 100 distinct entries")
        return errors

    expected_ids = {f"ACC-{number:03d}" for number in range(1, 101)}
    seen_ids: set[str] = set()
    for index, case in enumerate(cases):
        label = f"cases[{index}]"
        if not isinstance(case, dict):
            errors.append(f"{label} must be an object")
            continue
        ident = case.get("id")
        if not isinstance(ident, str) or ident in seen_ids:
            errors.append(f"{label}.id is missing or duplicated")
        else:
            seen_ids.add(ident)
        for field in ("group", "title", "mapping_note"):
            if not isinstance(case.get(field), str) or not case[field].strip():
                errors.append(f"{label}.{field} must be nonempty")
        group_name = case.get("group")
        if isinstance(group_name, str):
            group_counts[group_name] = group_counts.get(group_name, 0) + 1
            if group_name not in group_names:
                errors.append(f"{label} references unknown group {group_name!r}")
        status = case.get("coverage_status")
        if status not in ALLOWED_STATUSES:
            errors.append(f"{label}.coverage_status is invalid: {status!r}")
        refs = case.get("source_test_refs")
        if not isinstance(refs, list) or not all(isinstance(ref, str) and ref.strip() for ref in refs):
            errors.append(f"{label}.source_test_refs must be a list of nonempty strings")
            refs = []
        if status == "SOURCE_CANDIDATE" and not refs:
            errors.append(f"{label}: SOURCE_CANDIDATE requires at least one source reference")
        for ref in refs:
            source_path = ref.split("::", 1)[0]
            if not (root / source_path).is_file():
                errors.append(f"{label}: referenced source path does not exist: {source_path}")
        evidence = case.get("evidence")
        if evidence != []:
            errors.append(f"{label}.evidence must be [] until actual evidence is collected")
        if "result" in case or "passed" in case or "verified" in case:
            errors.append(f"{label} must not embed an unsubstantiated execution result")

    if seen_ids != expected_ids:
        errors.append("case IDs must be exactly ACC-001 through ACC-100")
    for name in group_names:
        if group_counts.get(name, 0) != 10:
            errors.append(f"{name}: expected 10 cases, found {group_counts.get(name, 0)}")
    if set(group_counts) - group_names:
        errors.append("one or more cases reference unregistered groups")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    args = parser.parse_args(argv)
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"ACCEPTANCE PLAN FAIL: {error}", file=sys.stderr)
        return 1
    errors = validate_plan(plan, ROOT)
    if errors:
        for error in errors:
            print(f"ACCEPTANCE PLAN FAIL: {error}", file=sys.stderr)
        return 1
    counts = {status: sum(case["coverage_status"] == status for case in plan["cases"])
              for status in sorted(ALLOWED_STATUSES)}
    print("ACCEPTANCE PLAN VALID: 100 distinct cases across 10 groups of 10")
    print("Coverage mapping only (not test results): " +
          ", ".join(f"{key}={value}" for key, value in counts.items()))
    print("No tests executed or certified by this validator.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
