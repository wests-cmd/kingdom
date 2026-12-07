"""Offline and fixture-driven tests for stable/preview README release coherence."""
from datetime import datetime, timezone

from scripts.check_download_inventory import main, validate_live, validate_structure


REPO = "https://github.com/wests-cmd/kingdom"
TAG = "v1.2.11"
HEAD = "a" * 40
BASE = "d" * 40
MERGE = "c" * 40
CURRENT = "b" * 40
RUN = 12345
IDS = {"windows": 101, "macos": 102, "linux": 103, "manifest": 104}
DIGESTS = {"windows": "sha256:" + "1" * 64, "macos": "sha256:" + "2" * 64, "linux": "sha256:" + "3" * 64, "manifest": "sha256:" + "4" * 64}
EXPIRY = "2027-01-01T13:07:04Z"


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

Artifact source PR head: `{HEAD}`.
Artifact merge-build base: `{BASE}`.
Manifest merge-build commit: `{MERGE}`.
Artifact retention ends January 1, 2027 (UTC).

| Computer | Temporary CI artifact | ZIP SHA-256 |
| --- | --- | --- |
| Windows 64-bit x86_64 | [Download ZIP]({REPO}/actions/runs/{RUN}/artifacts/{IDS["windows"]}) | `{DIGESTS["windows"]}` |
| Intel macOS x86_64 | [Download ZIP]({REPO}/actions/runs/{RUN}/artifacts/{IDS["macos"]}) | `{DIGESTS["macos"]}` |
| Linux 64-bit x86_64 | [Download ZIP]({REPO}/actions/runs/{RUN}/artifacts/{IDS["linux"]}) | `{DIGESTS["linux"]}` |
| Cross-platform manifest | [Download manifest ZIP]({REPO}/actions/runs/{RUN}/artifacts/{IDS["manifest"]}) | `{DIGESTS["manifest"]}` |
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
    return {"number": 200, "head": {"sha": CURRENT, "ref": "feat/v1.3.0-unified-runtime-model-matrix"}}


def fixture_run():
    return {"id": RUN, "name": "Verified native release", "head_sha": HEAD,
            "head_branch": "feat/v1.3.0-unified-runtime-model-matrix",
            "event": "pull_request", "status": "completed", "conclusion": "success"}



def fixture_compare():
    return {"status": "ahead", "ahead_by": 1, "behind_by": 0, "files": [
        {"filename": "README.md"},
        {"filename": "docs/completion-evidence.json"},
        {"filename": ".github/workflows/docs.yml"},
        {"filename": "scripts/check_download_inventory.py"},
        {"filename": "tests/test_download_inventory.py"},
        {"filename": "docs/RELEASE_PROCESS.md"},
        {"filename": "docs/V1_3_REDESIGN.md"},
        {"filename": "docs/WHOLE_PROJECT_COHERENCE.md"},
        {"filename": "docs/acceptance/failures/desktop-cross-spawn-20261201.md"},
        {"filename": "docs/acceptance/failures/mobile-swiftpm-artifact-collision-20261201.md"},
    ]}


def fixture_merge_commit():
    return {"sha": MERGE, "parents": [{"sha": BASE}, {"sha": HEAD}]}

def fixture_artifacts():
    return {"artifacts": [
        {"id": IDS[platform], "name": f"kingdom-verified-{platform}",
         "digest": DIGESTS[platform], "expired": False, "expires_at": EXPIRY}
        for platform in ("windows", "macos", "linux")
    ] + [
        {"id": IDS["manifest"], "name": "kingdom-build-manifest",
         "digest": DIGESTS["manifest"], "expired": False, "expires_at": EXPIRY}
    ]}


def test_readme_channel_structure_is_explicit():
    assert validate_structure(fixture_readme()) == []


def test_live_inventory_accepts_exact_stable_release_and_preview_run():
    errors = validate_live(
        fixture_readme(), fixture_release(), fixture_pr(), fixture_run(),
        fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc),
        compare=fixture_compare(), merge_commit=fixture_merge_commit(),
    )
    assert errors == []


def test_stable_readme_must_match_latest_published_release_assets():
    readme = fixture_readme().replace("Kingdom-Setup-1.2.11.exe", "Kingdom-Setup-1.2.10.exe")
    errors = validate_live(readme, fixture_release(), fixture_pr(), fixture_run(),
                           fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc),
                           compare=fixture_compare(), merge_commit=fixture_merge_commit())
    assert any("pinned readme stable asset links differ" in error.lower() for error in errors)


def test_preview_must_match_recorded_artifact_source_and_merge_commit():
    readme = fixture_readme().replace(HEAD, "f" * 40)
    errors = validate_live(readme, fixture_release(), fixture_pr(), fixture_run(),
                           fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc),
                           compare=fixture_compare(), merge_commit=fixture_merge_commit())
    assert any("not built from the recorded artifact source" in error for error in errors)
    assert any("does not bind the recorded base and artifact source" in error for error in errors)


def test_preview_allows_only_pointer_files_after_artifact_source():
    compare = fixture_compare()
    compare["files"].append({"filename": "backend/api.py"})
    errors = validate_live(fixture_readme(), fixture_release(), fixture_pr(), fixture_run(),
                           fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc),
                           compare=compare, merge_commit=fixture_merge_commit())
    assert any("non-pointer/product files" in error for error in errors)


def test_preview_rejects_diverged_pointer_history():
    compare = {**fixture_compare(), "status": "diverged", "behind_by": 1}
    errors = validate_live(fixture_readme(), fixture_release(), fixture_pr(), fixture_run(),
                           fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc),
                           compare=compare, merge_commit=fixture_merge_commit())
    assert any("not an ancestor" in error for error in errors)


def test_preview_merge_commit_must_bind_recorded_source_and_base():
    merge = {"sha": MERGE, "parents": [{"sha": BASE}, {"sha": "e" * 40}]}
    errors = validate_live(fixture_readme(), fixture_release(), fixture_pr(), fixture_run(),
                           fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc),
                           compare=fixture_compare(), merge_commit=merge)
    assert any("does not bind the recorded base and artifact source" in error for error in errors)


def test_preview_rejects_missing_expired_or_wrong_platform_artifacts():
    artifacts = fixture_artifacts()
    artifacts["artifacts"][0]["expired"] = True
    artifacts["artifacts"][1]["name"] = "kingdom-verified-windows"
    errors = validate_live(fixture_readme(), fixture_release(), fixture_pr(), fixture_run(),
                           artifacts, now=datetime(2026, 11, 30, tzinfo=timezone.utc))
    assert any("windows preview artifact is expired" in error for error in errors)
    assert any("macos artifact ID resolves to the wrong platform" in error for error in errors)


def test_preview_requires_cross_platform_manifest_artifact():
    readme = fixture_readme().replace("| Cross-platform manifest", "| Manifest omitted")
    assert any("cross-platform release-manifest artifact" in error
               for error in validate_structure(readme))


def test_preview_manifest_artifact_must_be_live_and_digest_matched():
    artifacts = fixture_artifacts()
    manifest = next(item for item in artifacts["artifacts"] if item["id"] == IDS["manifest"])
    manifest["digest"] = "sha256:" + "f" * 64
    manifest["expired"] = True
    errors = validate_live(
        fixture_readme(), fixture_release(), fixture_pr(), fixture_run(), artifacts,
        now=datetime(2026, 12, 2, tzinfo=timezone.utc),
        compare=fixture_compare(), merge_commit=fixture_merge_commit(),
    )
    assert any("manifest archive digest differs" in error for error in errors)
    assert any("manifest artifact is expired" in error for error in errors)


def test_platform_archive_digest_must_match_github_metadata():
    artifacts = fixture_artifacts()
    artifacts["artifacts"][0]["digest"] = "sha256:" + "f" * 64
    errors = validate_live(
        fixture_readme(), fixture_release(), fixture_pr(), fixture_run(), artifacts,
        now=datetime(2026, 12, 2, tzinfo=timezone.utc),
        compare=fixture_compare(), merge_commit=fixture_merge_commit(),
    )
    assert any("windows artifact archive digest differs" in error for error in errors)


def test_preview_retention_date_must_match_live_artifact_expiry():
    readme = fixture_readme().replace(
        "Artifact retention ends January 1, 2027 (UTC).",
        "Artifact retention ends December 30, 2026 (UTC).",
    )
    errors = validate_live(
        readme, fixture_release(), fixture_pr(), fixture_run(), fixture_artifacts(),
        now=datetime(2026, 12, 2, tzinfo=timezone.utc),
        compare=fixture_compare(), merge_commit=fixture_merge_commit(),
    )
    assert sum("retention date differs" in error for error in errors) == 4


def test_preview_run_must_be_completed_successfully():
    run = {**fixture_run(), "conclusion": "failure"}
    errors = validate_live(fixture_readme(), fixture_release(), fixture_pr(), run,
                           fixture_artifacts(), now=datetime(2026, 11, 30, tzinfo=timezone.utc),
                           compare=fixture_compare(), merge_commit=fixture_merge_commit())
    assert any("has not completed successfully" in error for error in errors)


def fixture_readme_unavailable():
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

Any future downloads are temporary, opt-in CI artifacts—not a GitHub Release, not a durable preview channel, and not discoverable by the stable updater.

**No downloadable preview artifacts are currently available.** The previous temporary artifacts are superseded and intentionally unlinked.

"""


def fixture_pending_run():
    return {"id": RUN, "name": "Verified native release", "head_sha": HEAD,
            "head_branch": "feat/v1.3.0-unified-runtime-model-matrix",
            "event": "pull_request", "status": "pending", "conclusion": None}


def test_no_download_preview_state_is_explicit():
    assert validate_structure(fixture_readme_unavailable()) == []


def test_no_download_preview_state_rejects_stale_artifact_links():
    readme = fixture_readme_unavailable().replace(
        "The previous temporary artifacts are superseded and intentionally unlinked.",
        f"[Download ZIP]({REPO}/actions/runs/{RUN}/artifacts/999).",
    )
    errors = validate_structure(readme)
    assert any("must not contain artifact download links" in error for error in errors)


def test_no_download_preview_needs_no_self_referential_pr_or_run_pointer():
    errors = validate_live(
        fixture_readme_unavailable(), fixture_release(), {}, {}, {},
        now=datetime(2026, 11, 30, tzinfo=timezone.utc),
    )
    assert errors == []


def test_no_download_preview_does_not_validate_nonexistent_artifact_ancestry():
    compare = fixture_compare()
    compare["files"].append({"filename": "backend/api.py"})
    errors = validate_live(
        fixture_readme_unavailable(), fixture_release(),
        {"number": 200, "head": {"sha": CURRENT, "ref": "feat/v1.3.0-unified-runtime-model-matrix"}},
        {"id": 999, "name": "Wrong run", "head_sha": BASE},
        {"artifacts": []}, now=datetime(2026, 11, 30, tzinfo=timezone.utc), compare=compare,
    )
    assert errors == []


def test_no_download_preview_rejects_self_referential_source_and_run_metadata():
    injected = (
        "The previous temporary artifacts are superseded and intentionally unlinked.\\n\\n"
        f"Artifact source PR head: {chr(96)}{HEAD}{chr(96)}.\\n"
        f"Current native workflow run: {chr(96)}{RUN}{chr(96)}."
    )
    readme = fixture_readme_unavailable().replace(
        "The previous temporary artifacts are superseded and intentionally unlinked.", injected,
    )
    errors = validate_structure(readme)
    assert any("must not claim source, run" in error for error in errors)


def test_artifact_pointer_may_follow_approved_program_documentation_only():
    compare = fixture_compare()
    errors = validate_live(
        fixture_readme(), fixture_release(), fixture_pr(), fixture_run(), fixture_artifacts(),
        now=datetime(2026, 11, 30, tzinfo=timezone.utc), compare=compare,
        merge_commit=fixture_merge_commit(),
    )
    assert errors == []


def test_preview_rejects_unrelated_acceptance_note_changes():
    compare = fixture_compare()
    compare["files"].append({"filename": "docs/acceptance/failures/unrelated.md"})
    errors = validate_live(
        fixture_readme(), fixture_release(), fixture_pr(), fixture_run(), fixture_artifacts(),
        now=datetime(2026, 11, 30, tzinfo=timezone.utc), compare=compare,
        merge_commit=fixture_merge_commit(),
    )
    assert any("non-pointer/product files" in error for error in errors)


def test_live_inventory_workflow_runs_for_pr_200_and_main():
    from pathlib import Path

    workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "docs.yml").read_text(encoding="utf-8")
    assert "actions: read" in workflow
    assert "pull-requests: read" in workflow
    assert "github.event.pull_request.number == 200" in workflow
    assert "github.ref == 'refs/heads/main'" in workflow
    assert "python scripts/check_download_inventory.py --live" in workflow


def test_live_no_download_skips_self_referential_github_reads(tmp_path, monkeypatch):
    readme = tmp_path / "README.md"
    readme.write_text(fixture_readme_unavailable(), encoding="utf-8")
    calls = []

    def github_get(repo, endpoint, token):
        calls.append(endpoint)
        assert repo == "wests-cmd/kingdom"
        assert token == "fixture-token"
        if endpoint == "releases/latest":
            return fixture_release()
        raise AssertionError(f"No-download state must not fetch {endpoint}")

    monkeypatch.setattr("scripts.check_download_inventory.github_get", github_get)
    monkeypatch.setenv("GH_TOKEN", "fixture-token")

    assert main(["--live", "--readme", str(readme), "--repo", "wests-cmd/kingdom"]) == 0
    assert calls == ["releases/latest"]
