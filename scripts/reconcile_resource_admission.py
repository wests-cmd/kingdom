#!/usr/bin/env python3
"""Inspect or explicitly reconcile the controller-wide heavy-job reservation.

This local-only command never executes processes. Releasing a recovery hold
requires an owner confirmation flag and a JSON evidence file listing every
active heavy task whose process has been independently checked as stopped.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from backend.storage.resource_admission import (
    owner_reconcile_heavy_slot,
    read_resource_slot,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    status = commands.add_parser("status", help="Show the current slot and recent admission events")
    status.add_argument("--database", type=Path, required=True)

    release = commands.add_parser("release", help="Release a held slot after explicit owner verification")
    release.add_argument("--database", type=Path, required=True)
    release.add_argument("--task-id", required=True)
    release.add_argument("--holder-token", required=True)
    release.add_argument("--evidence-file", type=Path, required=True,
                         help="UTF-8 JSON with stopped_task_ids matching all active heavy tasks")
    release.add_argument("--reason", required=True)
    release.add_argument("--confirm-owner-reconciliation", action="store_true", required=True)

    args = parser.parse_args()
    if args.command == "status":
        slot, events, active = read_resource_slot(args.database)
        print(json.dumps({"slot": slot, "active_heavy_tasks": active, "recent_events": events},
                         sort_keys=True, indent=2))
        return 0

    digest = owner_reconcile_heavy_slot(
        args.database, args.task_id, args.holder_token, args.evidence_file, args.reason
    )
    print(json.dumps({
        "status": "released",
        "resource_class": "heavy",
        "task_id": args.task_id,
        "release_evidence_sha256": digest,
        "note": "Owner-confirmed process-stop reconciliation recorded; retries require a new explicit task admission.",
    }, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
