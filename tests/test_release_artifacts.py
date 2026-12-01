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

def test_native_release_build_uses_the_audited_desktop_lock_before_npm_ci():
    import yaml

    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release.yml")
        .read_text(encoding="utf-8")
    )
    refresh_steps = workflow["jobs"]["refresh-desktop-lockfile"]["steps"]
    refresh = next(
        step for step in refresh_steps
        if step.get("name") == "Apply only compatible fixes and require a clean audit"
    )
    assert "printf 'npm_audit_fix_exit=%s\\n'" in refresh["run"]
    assert "sha256sum package-lock.json" in refresh["run"]
    steps = workflow["jobs"]["native-build"]["steps"]
    download = next(
        i for i, step in enumerate(steps)
        if step.get("uses") == "actions/download-artifact@v4"
        and step.get("with", {}).get("name") == "kingdom-desktop-lock-refresh"
    )
    apply_lock = next(
        i for i, step in enumerate(steps)
        if step.get("name") == "Apply audited desktop dependency lock"
    )
    install = next(
        i for i, step in enumerate(steps)
        if "npm --prefix desktop ci" in step.get("run", "")
    )
    assert steps[download]["with"]["path"] == ".desktop-lock-refresh"
    assert download < apply_lock < install
    assert "desktop-lock-refresh.txt" in steps[apply_lock]["run"]
    assert "sha256" in steps[apply_lock]["run"]
    assert "desktop/package-lock.json" in steps[apply_lock]["run"]
