from tests.auth_support import owner_client
"""
Kingdom Release Installation Contract Suite.
Tests:
- Clean machine startup & readiness health check contracts
- Canonical version reporting and packaged metadata consistency
- Data backup, schema migration, and automatic rollback routines
"""

import pytest
import os
import hashlib
import json
from pathlib import Path
from fastapi.testclient import TestClient
from backend.main import app
from backend.state import STATE
from backend.system.updater import updater_engine
from backend.system.migrator import run_migrations

client = owner_client(app)


def test_clean_machine_startup_contract():
    res = client.get("/health/ready")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ready"
    assert data["database"] == "healthy"
    assert data["security_engine"] == "healthy"


def test_version_consistency_contract():
    res = client.get("/api/system/version")
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == STATE["version"]
    root = Path(__file__).resolve().parents[1]
    for relative in ('frontend/package.json', 'desktop/package.json'):
        assert data['version'] == json.loads((root / relative).read_text(encoding='utf-8'))['version']


def test_updater_release_and_rollback_contract(tmp_path):
    # Check update
    check_res = updater_engine.check_updates()
    assert "update_available" in check_res
    assert check_res["current_version"] == STATE['version']

    # Verify checksum
    sample_data = b"Kingdom release artifact content v1.0.0"
    computed_hash = hashlib.sha256(sample_data).hexdigest()
    assert updater_engine.verify_checksum(sample_data, computed_hash) is True

    # Backup & Rollback
    src = tmp_path / "src"
    src.mkdir()
    (src / "data.db").write_text("v1.0.0 DB State")

    backup_root = tmp_path / "backups"
    backup_path = updater_engine.backup_data(str(src), str(backup_root))
    assert os.path.exists(backup_path)

    dst = tmp_path / "restored"
    rolled_back = updater_engine.rollback(backup_path, str(dst))
    assert rolled_back is True
    assert (dst / "data.db").read_text() == "v1.0.0 DB State"

def test_native_release_workflow_keeps_each_commit_verification_queued():
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "group: native-release-${{ github.ref }}-${{ github.run_id }}" in workflow
    assert "cancel-in-progress: false" in workflow

