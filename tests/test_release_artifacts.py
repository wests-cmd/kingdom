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
