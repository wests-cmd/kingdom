#!/usr/bin/env python3
"""Fail-closed README checks for stable downloads and the opt-in preview inventory.

Offline mode checks channel structure. Live mode compares the README with GitHub's
latest stable release, PR #200, the exact-source native run, its two-parent merge-build
commit, all three platform ZIPs, the cross-platform manifest ZIP, archive digests and
expiry. This does not download installers or replace native per-file hash verification."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPO = "wests-cmd/kingdom"
PLATFORMS = {
    "windows": "kingdom-verified-windows",
    "macos": "kingdom-verified-macos",
    "linux": "kingdom-verified-linux",
}
ASSET_NAMES = lambda version: (
    f"Kingdom-Setup-{version}.exe",
    f"Kingdom-{version}.dmg",
    f"Kingdom-{version}.AppImage",
    f"kingdom-desktop_{version}_amd64.deb",
    "SHA256SUMS",
    "release-manifest.json",
)
ARTIFACT_URL = re.compile(r"/actions/runs/(\d+)/artifacts/(\d+)")
ARTIFACT_DIGEST = re.compile(r"sha256:([0-9a-f]{64})")


def preview_section(readme: str) -> str:
    marker = "## Try the next Kingdom"
    if readme.count(marker) != 1:
        raise ValueError("README must contain exactly one v1.3 preview section")
    return readme.split(marker, 1)[1].split("\n## ", 1)[0]


def parse_preview(readme: str) -> dict:
    section = preview_section(readme)
    unavailable = "No downloadable preview artifacts are currently available." in section
    if unavailable:
        if "Download ZIP" in section or "Download manifest ZIP" in section or ARTIFACT_URL.search(section):
            raise ValueError("Preview marked unavailable must not contain artifact download links")
        if re.search(
            r"Artifact source PR head:|Current native workflow run:|Artifact merge-build base:|Manifest merge-build commit:|Artifact retention ends",
            section,
        ):
            raise ValueError("No-download preview must not claim source, run, build or artifact-retention metadata")
        return {"available": False, "section": section}

    source_head = re.search(r"Artifact source PR head:\s*\x60([0-9a-f]{40})\x60", section)
    if not source_head:
        raise ValueError("Preview must record the exact artifact-source PR head SHA")
    build_base = re.search(r"Artifact merge-build base:\s*\x60([0-9a-f]{40})\x60", section)
    merge_commit = re.search(r"Manifest merge-build commit:\s*\x60([0-9a-f]{40})\x60", section)
    retention = re.search(r"Artifact retention ends ([A-Za-z]+ \d{1,2}, \d{4}) \(UTC\)", section)
    if not build_base:
        raise ValueError("Preview must record the merge-build base SHA")
    if not merge_commit:
        raise ValueError("Preview must record the manifest merge-build commit SHA")
    if not retention:
        raise ValueError("Preview must disclose the artifact expiry date in UTC")
    try:
        retention_date = datetime.strptime(retention.group(1), "%B %d, %Y").date()
    except ValueError as error:
        raise ValueError("Preview artifact expiry date is invalid") from error

    rows = {}
    manifest = None
    for line in section.splitlines():
        if "Download ZIP" in line:
            if line.startswith("| Windows"):
                platform = "windows"
            elif line.startswith("| Intel macOS"):
                platform = "macos"
            elif line.startswith("| Linux"):
                platform = "linux"
            else:
                continue
            match = ARTIFACT_URL.search(line)
            digest = ARTIFACT_DIGEST.search(line)
            if not match or not digest or platform in rows:
                raise ValueError(f"Preview must contain one valid {platform} artifact row with an archive digest")
            rows[platform] = {
                "run_id": int(match.group(1)),
                "artifact_id": int(match.group(2)),
                "digest": f"sha256:{digest.group(1)}",
            }
        elif line.startswith("| Cross-platform manifest"):
            match = ARTIFACT_URL.search(line)
            digest = ARTIFACT_DIGEST.search(line)
            if not match or not digest or manifest is not None:
                raise ValueError("Preview must contain one valid cross-platform manifest artifact row with an archive digest")
            manifest = {
                "run_id": int(match.group(1)),
                "artifact_id": int(match.group(2)),
                "digest": f"sha256:{digest.group(1)}",
            }
    if set(rows) != set(PLATFORMS):
        raise ValueError("Preview must link one Windows, Intel macOS and Linux x86_64 artifact")
    if manifest is None:
        raise ValueError("Preview must link the cross-platform release-manifest artifact")
    run_ids = {row["run_id"] for row in rows.values()} | {manifest["run_id"]}
    artifact_ids = [row["artifact_id"] for row in rows.values()] + [manifest["artifact_id"]]
    if len(run_ids) != 1 or len(set(artifact_ids)) != len(artifact_ids):
        raise ValueError("All preview artifacts and the manifest must come from one run and have distinct IDs")
    return {
        "available": True,
        "source_head_sha": source_head.group(1),
        "build_base_sha": build_base.group(1),
        "merge_commit_sha": merge_commit.group(1),
        "retention_date": retention_date,
        "run_id": next(iter(run_ids)),
        "rows": rows,
        "manifest": manifest,
        "section": section,
    }

def validate_structure(readme: str) -> list[str]:
    errors = []
    try:
        preview = parse_preview(readme)
    except ValueError as error:
        return [str(error)]
    stable = readme.split("## Try the next Kingdom", 1)[0]
    if not re.search(r"\*\*Stable\s*[—-]\s*v\d+\.\d+\.\d+", stable):
        errors.append("README stable section must name its published semantic version")
    if "https://github.com/wests-cmd/kingdom/releases/latest" not in stable:
        errors.append("README stable section must link to the latest published release")
    pinned = re.findall(
        r"\((https://github\.com/wests-cmd/kingdom/releases/download/[^)\s]+)\)", stable
    )
    if not pinned:
        errors.append("README stable section has no pinned release asset links")
    if "temporary, opt-in CI artifacts" not in preview["section"]:
        errors.append("Preview must explain that any future downloads are temporary opt-in CI artifacts")
    if "not a GitHub Release" not in preview["section"]:
        errors.append("Preview must not be presented as a GitHub Release")
    if "not a durable preview channel" not in preview["section"]:
        errors.append("Preview must disclose that no durable preview channel exists")
    if "not discoverable by the stable updater" not in preview["section"]:
        errors.append("Preview must disclose that it is not discoverable by the stable updater")
    if not preview["available"] and "No downloadable preview artifacts are currently available." not in preview["section"]:
        errors.append("No-download preview state must be explicit")
    if re.search(r"/releases/download/v1\.3\.0/", preview["section"]):
        errors.append("Preview downloads must not masquerade as stable release assets")
    return errors


def validate_live(readme: str, release: dict, pr: dict, run: dict,
                  artifact_payload: dict, *, now: datetime | None = None,
                  compare: dict | None = None, merge_commit: dict | None = None) -> list[str]:
    errors = validate_structure(readme)
    if errors:
        return errors
    stable = readme.split("## Try the next Kingdom", 1)[0]
    preview = parse_preview(readme)
    tag = release.get("tag_name", "")
    match = re.fullmatch(r"v(\d+\.\d+\.\d+)", tag)
    if not match:
        return ["GitHub latest release must have a vX.Y.Z tag"]
    version = match.group(1)
    if release.get("draft") is not False or release.get("prerelease") is not False:
        errors.append("GitHub latest release is not a published stable release")
    label = re.search(r"\*\*Stable\s*[—-]\s*v(\d+\.\d+\.\d+)", stable)
    if not label or label.group(1) != version:
        errors.append(f"README stable version does not match GitHub latest release {tag}")

    assets = release.get("assets")
    if not isinstance(assets, list):
        assets = []
    by_name = {asset.get("name"): asset.get("browser_download_url") for asset in assets}
    expected_urls = {}
    for name in ASSET_NAMES(version):
        url = by_name.get(name)
        if not isinstance(url, str) or not url.startswith("https://"):
            errors.append(f"Latest stable release is missing required asset {name}")
        else:
            expected_urls[url] = expected_urls.get(url, 0) + 1
    pinned = re.findall(
        r"\((https://github\.com/wests-cmd/kingdom/releases/download/[^)\s]+)\)", stable
    )
    if Counter(pinned) != Counter(expected_urls):
        errors.append("Pinned README stable asset links differ from the live release inventory")

    # A no-download preview has no binary to bind to a source or run. Requiring
    # README to pin its own commit creates a self-referential loop: the pointer
    # changes the PR head and invalidates itself on every documentation update.
    if not preview["available"]:
        return errors

    current_head = (pr.get("head") or {}).get("sha")
    current_branch = (pr.get("head") or {}).get("ref")
    if pr.get("number") != 200 or not current_head or not current_branch:
        errors.append("README preview must resolve to the expected PR #200")
    elif current_head != preview["source_head_sha"]:
        if not isinstance(compare, dict):
            errors.append("Current PR head differs from the artifact source but no ancestry comparison was supplied")
        elif compare.get("status") != "ahead" or compare.get("behind_by") != 0:
            errors.append("README artifact source is not an ancestor of the current PR head")
        else:
            changed = compare.get("files")
            allowed_pointer_files = {
                "README.md", "docs/completion-evidence.json", "docs/RELEASE_PROCESS.md",
                "docs/V1_3_REDESIGN.md", "docs/WHOLE_PROJECT_COHERENCE.md",
                "docs/acceptance/failures/desktop-cross-spawn-20261201.md",
                "docs/acceptance/failures/mobile-swiftpm-artifact-collision-20261201.md",
                ".github/workflows/docs.yml", "scripts/check_download_inventory.py",
                "tests/test_download_inventory.py",
            }
            if not isinstance(changed, list):
                errors.append("Could not enumerate changes since the artifact source")
            else:
                names = {item.get("filename") for item in changed if isinstance(item, dict)}
                if not names or not names <= allowed_pointer_files:
                    errors.append("Changes after the artifact source include non-pointer/product files")

    if run.get("id") != preview["run_id"] or run.get("name") != "Verified native release":
        errors.append("Preview link does not identify the verified native release workflow")
    if run.get("head_sha") != preview["source_head_sha"]:
        errors.append("Preview native run is not built from the recorded artifact source PR head")
    if run.get("head_branch") != current_branch or run.get("event") != "pull_request":
        errors.append("Preview native run is not associated with the current PR #200 branch")

    if run.get("status") != "completed" or run.get("conclusion") != "success":
        errors.append("Preview native workflow has not completed successfully")

    if not isinstance(merge_commit, dict) or merge_commit.get("sha") != preview["merge_commit_sha"]:
        errors.append("Manifest merge-build commit could not be verified")
    else:
        parents = {item.get("sha") for item in merge_commit.get("parents", []) if isinstance(item, dict)}
        if parents != {preview["build_base_sha"], preview["source_head_sha"]}:
            errors.append("Manifest merge-build commit does not bind the recorded base and artifact source")

    artifacts = artifact_payload.get("artifacts")
    if not isinstance(artifacts, list):
        artifacts = []
    by_id = {item.get("id"): item for item in artifacts}
    observed_now = now or datetime.now(timezone.utc)
    for platform, row in preview["rows"].items():
        artifact = by_id.get(row["artifact_id"])
        if not artifact:
            errors.append(f"README {platform} artifact ID is absent from the workflow run")
            continue
        if artifact.get("name") != PLATFORMS[platform]:
            errors.append(f"README {platform} artifact ID resolves to the wrong platform")
        if artifact.get("digest") != row["digest"]:
            errors.append(f"README {platform} artifact archive digest differs from GitHub metadata")
        if artifact.get("expired") is not False:
            errors.append(f"README {platform} preview artifact is expired or expiry is unknown")
        try:
            expiry = datetime.fromisoformat(artifact["expires_at"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError):
            errors.append(f"README {platform} preview artifact has no valid expiry timestamp")
            continue
        if expiry <= observed_now:
            errors.append(f"README {platform} preview artifact has expired")
        if expiry.date() != preview["retention_date"]:
            errors.append("README preview retention date differs from the live artifact expiry")

    manifest_artifact = by_id.get(preview["manifest"]["artifact_id"])
    if not manifest_artifact:
        errors.append("README cross-platform manifest artifact ID is absent from the workflow run")
    else:
        if manifest_artifact.get("name") != "kingdom-build-manifest":
            errors.append("README manifest artifact ID resolves to the wrong artifact")
        if manifest_artifact.get("digest") != preview["manifest"]["digest"]:
            errors.append("README manifest archive digest differs from GitHub metadata")
        if manifest_artifact.get("expired") is not False:
            errors.append("README manifest artifact is expired or expiry is unknown")
        try:
            manifest_expiry = datetime.fromisoformat(manifest_artifact["expires_at"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError):
            errors.append("README manifest artifact has no valid expiry timestamp")
        else:
            if manifest_expiry <= observed_now:
                errors.append("README manifest artifact has expired")
            if manifest_expiry.date() != preview["retention_date"]:
                errors.append("README preview retention date differs from the live manifest artifact expiry")
    return errors

def github_get(repo: str, endpoint: str, token: str) -> dict:
    request = Request(
        f"https://api.github.com/repos/{repo}/{endpoint}",
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {token}",
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "Kingdom-download-inventory-check"},
    )
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true", help="Check channel labels and README structure only")
    mode.add_argument("--live", action="store_true", help="Compare README with live GitHub release and CI metadata")
    parser.add_argument("--readme", type=Path, default=ROOT / "README.md")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO))
    args = parser.parse_args(argv)
    try:
        readme = args.readme.read_text(encoding="utf-8")
        if args.offline:
            errors = validate_structure(readme)
        else:
            token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
            if not token:
                raise ValueError("GH_TOKEN or GITHUB_TOKEN is required for live inventory validation")
            preview = parse_preview(readme)
            release = github_get(args.repo, "releases/latest", token)
            pr = {}
            run = {}
            artifacts = {"artifacts": []}
            compare = None
            merge_commit = None
            if preview["available"]:
                pr = github_get(args.repo, "pulls/200", token)
                run = github_get(args.repo, f"actions/runs/{preview['run_id']}", token)
                artifacts = github_get(args.repo, f"actions/runs/{preview['run_id']}/artifacts?per_page=100", token)
                current_head = (pr.get("head") or {}).get("sha")
                if current_head and current_head != preview["source_head_sha"]:
                    compare = github_get(args.repo, f"compare/{preview['source_head_sha']}...{current_head}", token)
                merge_commit = github_get(args.repo, f"commits/{preview['merge_commit_sha']}", token)
            errors = validate_live(readme, release, pr, run, artifacts,
                                   compare=compare, merge_commit=merge_commit)
    except (OSError, UnicodeError, ValueError, HTTPError, URLError) as error:
        print(f"DOWNLOAD INVENTORY FAIL: {error}", file=sys.stderr)
        return 1
    if errors:
        for error in errors:
            print(f"DOWNLOAD INVENTORY FAIL: {error}", file=sys.stderr)
        return 1
    preview = parse_preview(readme)
    if args.offline:
        if preview["available"]:
            print("DOWNLOAD INVENTORY STRUCTURE PASS: stable links and three-platform exact-source preview rows.")
        else:
            print("DOWNLOAD INVENTORY STRUCTURE PASS: stable links and explicit no-download preview state.")
        print("Live release assets are checked on PR #200 and main; exact source/run checks apply only when preview downloads are advertised.")
    else:
        if preview["available"]:
            print("DOWNLOAD INVENTORY LIVE PASS: stable assets match; preview artifacts match the exact source, merge base, pointer-only changes and live expiry.")
            print("Scope: GitHub metadata only. Installer bytes and manifest hashes remain the native workflow's responsibility.")
        else:
            print("DOWNLOAD INVENTORY LIVE PASS: stable assets match; no preview downloads are advertised; no self-referential source/run pointer is required.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
