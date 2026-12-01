import pytest
import subprocess
from pathlib import Path

from scripts.release_artifacts import validate_channel


@pytest.mark.parametrize("channel", ["development", "preview", "stable"])
def test_release_artifact_channel_accepts_only_the_three_product_channels(channel):
    assert validate_channel(channel) == channel


@pytest.mark.parametrize("channel", ["unknown", "prerelease", "", None, "stable;publish"])
def test_release_artifact_channel_rejects_unrecognized_values(channel):
    with pytest.raises(ValueError, match="Release channel"):
        validate_channel(channel)



def test_stable_publication_is_limited_to_a_main_push_and_other_builds_are_verified():
    from pathlib import Path
    workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "if: ${{ github.event_name == 'push' && github.ref == 'refs/heads/main' }}" in workflow
    assert "verify-build:" in workflow
    assert "python scripts/release_artifacts.py verify" in workflow


def test_desktop_update_channel_contract_runs_under_backend_ci():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["node", "--test", "desktop/updates.test.js"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr

def _desktop_lock_fixture(tmp_path):
    import json

    desktop = tmp_path / "desktop"
    desktop.mkdir()
    package = {"name": "kingdom-desktop", "version": "1.3.0"}
    lock = {
        "name": package["name"],
        "version": package["version"],
        "packages": {
            "": {"name": package["name"], "version": package["version"]},
            "node_modules/app-builder-lib/node_modules/tar": {"version": "7.5.21"},
            "node_modules/node-gyp/node_modules/tar": {"version": "7.5.21"},
            "node_modules/app-builder-lib/node_modules/yallist": {"version": "5.0.0"},
            "node_modules/node-gyp/node_modules/yallist": {"version": "5.0.0"},
        },
    }
    (desktop / "package.json").write_text(json.dumps(package), encoding="utf-8")
    (desktop / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    return desktop, lock


def test_desktop_lock_refresh_writes_audited_hash_and_nested_dependency_inventory(monkeypatch, tmp_path):
    import hashlib
    import json
    from types import SimpleNamespace
    from scripts.desktop_lock import refresh

    desktop, _ = _desktop_lock_fixture(tmp_path)
    artifact = tmp_path / "desktop-lock-refresh"
    calls = []

    def fake_run(command, *, cwd, text, capture_output, check):
        calls.append(command)
        if command[1:3] == ["audit", "fix"]:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if command[1] == "audit":
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps({"metadata": {"vulnerabilities": {"total": 0}}}),
                stderr="",
            )
        return SimpleNamespace(returncode=0, stdout="up to date\n", stderr="")

    monkeypatch.setattr("scripts.desktop_lock.subprocess.run", fake_run)
    digest = refresh(desktop, artifact)

    lock_bytes = (desktop / "package-lock.json").read_bytes()
    assert digest == hashlib.sha256(lock_bytes).hexdigest()
    assert (artifact / "package-lock.json").read_bytes() == lock_bytes
    assert (artifact / "desktop-audit.json").is_file()
    report = (artifact / "desktop-lock-refresh.txt").read_text(encoding="utf-8").splitlines()
    assert report == ["npm_audit_fix_exit=0", f"{digest}  package-lock.json"]
    tree = (artifact / "desktop-dependency-tree.txt").read_text(encoding="utf-8")
    assert "node_modules/app-builder-lib/node_modules/tar: 7.5.21" in tree
    assert "node_modules/node-gyp/node_modules/yallist: 5.0.0" in tree
    assert not (desktop / "desktop-audit.json").exists()
    assert calls[0][1:] == [
        "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"
    ]
    assert calls[1][1:] == [
        "audit", "fix", "--package-lock-only", "--ignore-scripts", "--no-fund"
    ]
    assert calls[2][1:] == ["audit", "--audit-level=moderate", "--json"]


def test_desktop_lock_refresh_fails_closed_when_moderate_audit_findings_remain(monkeypatch, tmp_path):
    import json
    from types import SimpleNamespace
    from scripts.desktop_lock import refresh

    desktop, _ = _desktop_lock_fixture(tmp_path)
    artifact = tmp_path / "desktop-lock-refresh"

    def fake_run(command, *, cwd, text, capture_output, check):
        if command[1:3] == ["audit", "fix"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="no safe fix")
        if command[1] == "audit":
            return SimpleNamespace(
                returncode=1,
                stdout=json.dumps({"metadata": {"vulnerabilities": {"moderate": 1, "total": 1}}}),
                stderr="",
            )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("scripts.desktop_lock.subprocess.run", fake_run)
    with pytest.raises(RuntimeError, match="moderate threshold"):
        refresh(desktop, artifact)
    assert (artifact / "desktop-audit.json").is_file()
    assert (artifact / "desktop-lock-refresh.txt").is_file()


def test_desktop_lock_apply_verifies_digest_and_copies_only_lockfile(tmp_path):
    import hashlib
    import json
    from scripts.desktop_lock import apply

    desktop, _ = _desktop_lock_fixture(tmp_path)
    artifact = tmp_path / "desktop-lock-refresh"
    artifact.mkdir()
    new_lock = {
        "name": "kingdom-desktop",
        "version": "1.3.0",
        "packages": {"": {"name": "kingdom-desktop", "version": "1.3.0"}},
    }
    lock_bytes = json.dumps(new_lock).encode("utf-8")
    (artifact / "package-lock.json").write_bytes(lock_bytes)
    digest = hashlib.sha256(lock_bytes).hexdigest()
    (artifact / "desktop-lock-refresh.txt").write_text(
        f"npm_audit_fix_exit=0\n{digest}  package-lock.json\n", encoding="utf-8"
    )
    (artifact / "desktop-audit.json").write_text("{}", encoding="utf-8")
    (artifact / "desktop-dependency-tree.txt").write_text("tar: absent\n", encoding="utf-8")

    assert apply(desktop, artifact) == digest
    assert (desktop / "package-lock.json").read_bytes() == lock_bytes
    assert not (desktop / "desktop-audit.json").exists()
    (artifact / "package-lock.json").write_bytes(lock_bytes + b" ")
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        apply(desktop, artifact)


def test_release_and_ci_packaging_share_the_audited_desktop_lock_contract():
    import yaml

    root = Path(__file__).resolve().parents[1]
    release = yaml.safe_load((root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
    ci = yaml.safe_load((root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))

    refresh_steps = release["jobs"]["refresh-desktop-lockfile"]["steps"]
    assert any("python scripts/desktop_lock.py refresh" in step.get("run", "") for step in refresh_steps)
    upload = next(step for step in refresh_steps if step.get("uses") == "actions/upload-artifact@v4")
    assert upload.get("with", {}).get("path") == "desktop-lock-refresh/"

    identity_steps = release["jobs"]["identity"]["steps"]
    identity_download = next(i for i, step in enumerate(identity_steps)
                             if step.get("uses") == "actions/download-artifact@v4")
    identity_apply = next(i for i, step in enumerate(identity_steps)
                          if "python scripts/desktop_lock.py apply" in step.get("run", ""))
    identity_validate = next(i for i, step in enumerate(identity_steps)
                             if "validate_version.py --release-identity" in step.get("run", ""))
    assert identity_download < identity_apply < identity_validate

    native_steps = release["jobs"]["native-build"]["steps"]
    native_download = next(i for i, step in enumerate(native_steps)
                           if step.get("uses") == "actions/download-artifact@v4"
                           and step.get("with", {}).get("name") == "kingdom-desktop-lock-refresh")
    native_apply = next(i for i, step in enumerate(native_steps)
                        if "python scripts/desktop_lock.py apply" in step.get("run", ""))
    native_install = next(i for i, step in enumerate(native_steps)
                          if "npm --prefix desktop ci" in step.get("run", ""))
    assert native_download < native_apply < native_install

    ci_steps = ci["jobs"]["build-desktop-release"]["steps"]
    ci_pre_audit = next(i for i, step in enumerate(ci_steps)
                        if "python scripts/audit_known_compromises.py" in step.get("run", ""))
    ci_python_install = next(i for i, step in enumerate(ci_steps)
                             if step.get("name") == "Install Python PyInstaller & Requirements")
    assert ci_pre_audit < ci_python_install
    assert "python scripts/audit_known_compromises.py --installed" in ci_steps[ci_python_install]["run"]
    ci_refresh = next(i for i, step in enumerate(ci_steps)
                      if "python scripts/desktop_lock.py refresh" in step.get("run", ""))
    ci_package = next(i for i, step in enumerate(ci_steps)
                      if step.get("name") == "Package Desktop Artifacts (AppImage & DEB)")
    assert ci_refresh < ci_package
    assert "npm audit --audit-level=moderate" in ci_steps[ci_package]["run"]
