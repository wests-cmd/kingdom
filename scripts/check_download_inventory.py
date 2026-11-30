#!/usr/bin/env python3
"""Fail-closed README checks for stable downloads and the opt-in preview inventory.

Offline mode checks channel structure. Live mode compares the README with GitHub's
latest stable release, PR #200, its exact successful native run and artifact expiry.
This does not download installers or replace the native artifact hash verification.
"""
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


def preview_section(readme: str) -> str:
    marker = "## Try the next Kingdom"
    if readme.count(marker) != 1:
        raise ValueError("README must contain exactly one v1.3 preview section")
    return readme.split(marker, 1)[1].split("\n## ", 1)[0]


def parse_preview(readme: str) -> dict:
    section = preview_section(readme)
    head = re.search(r"PR head:\s*\x60([0-9a-f]{40})\x60", section)
    retention = re.search(r"Artifact retention ends ([A-Za-z]+ \d{1,2}, \d{4}) \(UTC\)", section)
    if not head:
        raise ValueError("Preview must record the exact 40-character PR head SHA")
    if not retention:
        raise ValueError("Preview must disclose the artifact expiry date in UTC")
    try:
        retention_date = datetime.strptime(retention.group(1), "%B %d, %Y").date()
    except ValueError as error:
        raise ValueError("Preview artifact expiry date is invalid") from error

    rows = {}
    for line in section.splitlines():
        if "Download ZIP" not in line:
            continue
        if line.startswith("| Windows"):
            platform = "windows"
        elif line.startswith("| Intel macOS"):
            platform = "macos"
        elif line.startswith("| Linux"):
            platform = "linux"
        else:
            continue
        match = ARTIFACT_URL.search(line)
        if not match or platform in rows:
            raise ValueError(f"Preview must contain one valid {platform} artifact row")
        rows[platform] = {"run_id": int(match.group(1)), "artifact_id": int(match.group(2))}
    if set(rows) != set(PLATFORMS):
        raise ValueError("Preview must link one Windows, Intel macOS and Linux x86_64 artifact")
    run_ids = {row["run_id"] for row in rows.values()}
    artifact_ids = [row["artifact_id"] for row in rows.values()]
    if len(run_ids) != 1 or len(set(artifact_ids)) != len(artifact_ids):
        raise ValueError("All preview artifacts must come from one run and have distinct IDs")
    return {"head_sha": head.group(1), "retention_date": retention_date,
            "run_id": next(iter(run_ids)), "rows": rows, "section": section}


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
    if "temporary, opt-in CI artifacts" not in preview["section"] or "not a GitHub Release" not in preview["section"]:
        errors.append("Preview must be explicitly labeled as temporary CI artifacts, not a release")
    if "not a durable preview channel" not in preview["section"] or "not discoverable by the stable updater" not in preview["section"]:
        errors.append("Preview must disclose that no durable channel or stable-updater integration exists")
    if re.search(r"/releases/download/v1\.3\.0/", preview["section"]):
        errors.append("Preview downloads must not masquerade as stable release assets")
    return errors


def validate_live(readme: str, release: dict, pr: dict, run: dict,
                  artifact_payload: dict, *, now: datetime | None = None) -> list[str]:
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

    current_head = (pr.get("head") or {}).get("sha")
    current_branch = (pr.get("head") or {}).get("ref")
    if preview["head_sha"] != current_head:
        errors.append("README preview PR head is stale; update it only after exact-source native verification")
    if pr.get("number") != 200 or not current_branch:
        errors.append("README preview must resolve to the expected PR #200")
    if run.get("id") != preview["run_id"] or run.get("name") != "Verified native release":
        errors.append("Preview link does not identify the verified native release workflow")
    if run.get("head_sha") != preview["head_sha"] or run.get("head_sha") != current_head:
        errors.append("Preview native run is not built from the exact current PR head")
    if run.get("head_branch") != current_branch or run.get("event") != "pull_request":
        errors.append("Preview native run is not associated with the current PR #200 branch")
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        errors.append("Preview native workflow has not completed successfully")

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
        if artifact.get("expired") is not False:
            errors.append(f"README {platform} preview artifact is expired or expiry is unknown")
        try:
            expiry = datetime.fromisoformat(artifact["expires_at"].replace("Z", "+00:00"))
        except (KeyError, TypeError, ValueError):
            errors.append(f"README {platform} artifact has no valid expiry timestamp")
            continue
        if expiry <= observed_now:
            errors.append(f"README {platform} preview artifact has expired")
        if expiry.date() != preview["retention_date"]:
            errors.append("README preview retention date differs from the live artifact expiry")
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
            pr = github_get(args.repo, "pulls/200", token)
            run = github_get(args.repo, f"actions/runs/{preview['run_id']}", token)
            artifacts = github_get(args.repo, f"actions/runs/{preview['run_id']}/artifacts?per_page=100", token)
            errors = validate_live(readme, release, pr, run, artifacts)
    except (OSError, UnicodeError, ValueError, HTTPError, URLError) as error:
        print(f"DOWNLOAD INVENTORY FAIL: {error}", file=sys.stderr)
        return 1
    if errors:
        for error in errors:
            print(f"DOWNLOAD INVENTORY FAIL: {error}", file=sys.stderr)
        return 1
    if args.offline:
        print("DOWNLOAD INVENTORY STRUCTURE PASS: channel labels, stable links and three-platform preview rows.")
        print("Live release asset, PR head, workflow result and artifact expiry checks are deferred to main-branch CI.")
    else:
        print("DOWNLOAD INVENTORY LIVE PASS: stable README assets match the published release; preview artifacts match PR #200 and are unexpired.")
        print("Scope: GitHub metadata only. Installer bytes and manifest hashes remain the native workflow's responsibility.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
