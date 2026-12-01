"""The publication gate rejects tampered downloads and incomplete platforms."""
import json
from pathlib import Path
import subprocess
import sys
import pytest
from scripts.release_artifacts import INVENTORY, digest, expected_artifact_names, stage, verify


def inventory(tmp_path):
    for platform in INVENTORY:
        artifacts = []
        for name in sorted(expected_artifact_names(platform, "1.0.0")):
            path = tmp_path / name
            if name == f"{platform}-desktop-evidence.json":
                path.write_text(json.dumps({"version": "1.0.0", "platform": {
                    "linux": "linux", "windows": "win32", "macos": "darwin"}[platform]}))
            else:
                path.write_bytes(b"test fixture bytes")
            artifacts.append({"filename": name, "size": path.stat().st_size,
                              "sha256": digest(path), "platform": platform, "arch": "x86_64"})
        (tmp_path / f"{platform}-manifest.json").write_text(json.dumps({
            "version": "1.0.0", "tag": "v1.0.0", "commit": "source-commit",
            "platform": platform, "release_channel": "development", "artifacts": artifacts}))

def test_downloaded_artifact_tampering_blocks_publication(tmp_path):
    inventory(tmp_path)
    (tmp_path / "Kingdom-Setup-1.0.0.exe").write_bytes(b"altered data bytes!")
    with pytest.raises(RuntimeError, match="Artifact hash mismatch"):
        verify(tmp_path, "1.0.0", "source-commit", channel="development")


def test_missing_platform_blocks_publication(tmp_path):
    inventory(tmp_path)
    (tmp_path / "macos-manifest.json").unlink()
    with pytest.raises(FileNotFoundError):
        verify(tmp_path, "1.0.0", "source-commit", channel="development")


def test_foreign_commit_blocks_publication(tmp_path):
    inventory(tmp_path)
    with pytest.raises(RuntimeError, match="version/source mismatch"):
        verify(tmp_path, "1.0.0", "different-commit", channel="development")


def test_release_manifest_exposes_centipede_and_kingdom_contracts(tmp_path):
    inventory(tmp_path)
    verify(tmp_path, "1.0.0", "source-commit", channel="development")
    release = json.loads((tmp_path / "release-manifest.json").read_text())
    assert release["version"] == "v1TAS"
    assert release["release_version"] == "1.0.0"
    assert release["release_channel"] == "development"
    assert release["kingdom_version"] == "1.0.0"
    assert release["contract_version"] == "1.4.0"
    assert release["protocol"] == {"major": 1, "minor": 4}
    assert release["protocol_version"] == "kingdom.cluster.v1"
    assert "process.execute" in release["capabilities"]



def test_manifest_channel_mismatch_blocks_publication(tmp_path):
    inventory(tmp_path)
    with pytest.raises(RuntimeError, match="Release channel mismatch"):
        verify(tmp_path, "1.0.0", "source-commit", channel="preview")



def test_release_verification_stays_fail_closed_under_python_optimization(tmp_path):
    inventory(tmp_path)
    root = Path(__file__).resolve().parents[1]
    code = (
        "from pathlib import Path; "
        "from scripts.release_artifacts import verify; "
        f"verify(Path({str(tmp_path)!r}), '1.0.0', 'source-commit', channel='preview')"
    )
    result = subprocess.run([sys.executable, "-O", "-c", code], cwd=root, capture_output=True, text=True)
    assert result.returncode != 0
    assert "Release channel mismatch" in result.stderr


def test_duplicate_manifest_artifact_is_rejected(tmp_path):
    inventory(tmp_path)
    path = tmp_path / "linux-manifest.json"
    manifest = json.loads(path.read_text())
    manifest["artifacts"].append(manifest["artifacts"][0])
    path.write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match="Duplicate artifact entry"):
        verify(tmp_path, "1.0.0", "source-commit", channel="development")


def test_unexpected_manifest_artifact_is_rejected(tmp_path):
    inventory(tmp_path)
    path = tmp_path / "linux-manifest.json"
    manifest = json.loads(path.read_text())
    extra = tmp_path / "unlisted.bin"
    extra.write_bytes(b"unexpected")
    manifest["artifacts"].append({"filename": extra.name, "size": extra.stat().st_size,
                                  "sha256": digest(extra), "platform": "linux", "arch": "x86_64"})
    path.write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match="Unexpected or missing artifact"):
        verify(tmp_path, "1.0.0", "source-commit", channel="development")


def test_stage_rejects_stale_files_before_copying_artifacts(tmp_path):
    (tmp_path / "stale.bin").write_bytes(b"stale")
    with pytest.raises(RuntimeError, match="must be empty"):
        stage("linux", "1.0.0", "source-commit", directory=tmp_path)
