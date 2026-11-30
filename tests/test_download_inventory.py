"""Offline and fixture-driven tests for stable/preview README release coherence."""
from datetime import datetime, timezone

from scripts.check_download_inventory import validate_live, validate_structure


REPO = "https://github.com/wests-cmd/kingdom"
TAG = "v1.2.11"
HEAD = "a" * 40
RUN = 12345
IDS = {"windows": 101, "macos": 102, "linux": 103}
EXPIRY = "2026-12-30T12:00:00Z"


def fixture_readme():
    return f"""# Kingdom

**Stable — {TAG} (published November 26, 2026).**

| Computer | Stable download |
| --- | --- |
| Windows | [Windows installer]({REPO}/releases/download/{TAG}/Kingdom-Setup-1.2.11.exe) |
| Intel Mac | [macOS installer]({REPO}/releases/download/{TAG}/Kingdom-1.2.11.dmg) |
| Linux | [Linux AppImage]({REPO}/releases/download/{TAG}/Kingdom-1.2.11.AppImage) |
| Debian | [Debian package]({REPO}/releases/download/{TAG}/kingdom-desktop_1.2.11_amd64.deb) |

[Latest stable release]({REPO}/releases/latest) · [SHA256SUMS]({REPO}/releases/download/{TAG}/SHA256SUMS) · [Release manifest]({REPO}/releases/download/{TAG}/release-manifest.json)

## Try the next Kingdom — v1.3.0 development preview

The links below are temporary, opt-in CI artifacts—not a GitHub Release, not a durable preview channel, and not discoverable by the stable updater.

PR head: `{HEAD}`.
Artifact retention ends December 30, 2026 (UTC).

| Computer | Temporary CI artifact |
| --- | --- |
| Windows 64-bit x86_64 | [Download ZIP]({REPO}/actions/runs/{RUN}/artifacts/{IDS["windows"]}) |
| Intel macOS x86_64 | [Download ZIP]({REPO}/actions/runs/{RUN}/artifacts/{IDS["macos"]}) |
| Linux 64-bit x86_64 | [Download ZIP]({REPO}/actions/runs/{RUN}/artifacts/{IDS["linux"]}) |
"""


def fixture_release():
    names = (
        "Kingdom-Setup-1.2.11.exe", "Kingdom-1.2.11.dmg",
        "Kingdom-1.2.11.AppImage", "kingdom-desktop_1.2.11_amd64.deb",
        "SHA256SUMS", "release-manifest.json",
    )
    return {"tag_name": TAG, "draft": False, "prerelease": False,
            "assets": [{"name": name, "browser_download_url": f"{REPO}/releases/download/{TAG}/{name}"}
                       for name in names]}


def fixture_pr():
    return {"number": 200, "head": {"sha": HEAD, "ref": "feat/v1.3.0-unified-runtime-model-matrix"}}


def fixture_run():
    return {"id": RUN, "name": "Verified native release", "head_sha": HEAD,
            "head_branch": "feat/v1.3.0-unified-runtime-model-matrix",
            "event": "pull_request", "status": "completed", "conclusion": "success"}


def fixture_artifacts():
    return {"artifacts": [
        {"id": IDS[platform], "name": f"kingdom-verified-{platform}",
         "expired": False, "expires_at": EXPIRY}
        for platform in ("windows", "macos", "linux")
    ]}


def test_readme_channel_structure_is_explicit():
    assert validate_structure(fixture_readme()) == []


def test_live_inventory_accepts_exact_stable_release_and_preview_run():
    errors = validate_live(
        fixture_readme(), fixture_release(), fixture_pr(), fixture_run(),
        fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc),
    )
    assert errors == []


def test_stable_readme_must_match_latest_published_release_assets():
    readme = fixture_readme().replace("Kingdom-Setup-1.2.11.exe", "Kingdom-Setup-1.2.10.exe")
    errors = validate_live(readme, fixture_release(), fixture_pr(), fixture_run(),
                           fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc))
    assert any("pinned readme stable asset links differ" in error.lower() for error in errors)


def test_preview_must_match_current_pr_head_and_native_run():
    readme = fixture_readme().replace(HEAD, "b" * 40)
    errors = validate_live(readme, fixture_release(), fixture_pr(), fixture_run(),
                           fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc))
    assert any("PR head is stale" in error for error in errors)


def test_preview_rejects_missing_expired_or_wrong_platform_artifacts():
    artifacts = fixture_artifacts()
    artifacts["artifacts"][0]["expired"] = True
    artifacts["artifacts"][1]["name"] = "kingdom-verified-windows"
    errors = validate_live(fixture_readme(), fixture_release(), fixture_pr(), fixture_run(),
                           artifacts, now=datetime(2026, 11, 30, tzinfo=timezone.utc))
    assert any("windows preview artifact is expired" in error for error in errors)
    assert any("macos artifact ID resolves to the wrong platform" in error for error in errors)


def test_preview_run_must_be_completed_successfully():
    run = {**fixture_run(), "conclusion": "failure"}
    errors = validate_live(fixture_readme(), fixture_release(), fixture_pr(), run,
                           fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc))
    assert any("has not completed successfully" in error for error in errors)
