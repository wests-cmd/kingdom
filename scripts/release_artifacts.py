"""Stage and verify a closed inventory of native installers and build evidence."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.security.capabilities import ALL_CAPABILITIES
from backend.system.compatibility import (
    CENTIPEDE_API_CONTRACT_VERSION,
    CENTIPEDE_PROTOCOL,
    KINGDOM_PRODUCT_VERSION,
)

INVENTORY = {
    "linux": ["Kingdom-{version}.AppImage", "kingdom-desktop_{version}_amd64.deb", "kingdom-backend-linux-x86_64"],
    "windows": ["Kingdom-Setup-{version}.exe", "kingdom-backend-windows-x86_64.exe"],
    "macos": ["Kingdom-{version}.dmg", "kingdom-backend-macos-x86_64"],
}
CHANNELS = ("development", "preview", "stable")


def validate_channel(channel):
    if channel not in CHANNELS:
        raise ValueError("Release channel must be development, preview, or stable")
    return channel


def require(condition, message):
    # Release checks must remain active even when Python is invoked with -O.
    if not condition:
        raise RuntimeError(message)




def expected_artifact_names(platform, version):
    if platform not in INVENTORY:
        raise ValueError("Unknown release platform")
    parts = tuple(map(int, version.split(".")[:3]))
    names = {item.format(version=version) for item in INVENTORY[platform]}
    names.update(f"{platform}-{kind}-evidence.json" for kind in ("backend", "desktop", "dependencies"))
    names.add(f"{platform}-desktop.png")
    if parts >= (1, 2, 1):
        names.add(f"{platform}-updates.png")
    if parts >= (1, 2, 0):
        names.update({f"{platform}-mission-workspace.png", f"{platform}-governance.png"})
        if platform == "linux":
            names.add(f"Kingdom-UI-{version}.zip")
    return names


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def verify_accessibility_evidence(evidence, version):
    matched = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)(?:-[a-zA-Z0-9.]+)?', version)
    if not matched:
        raise ValueError('Invalid release evidence version')
    if tuple(map(int, matched.groups())) < (1, 1, 2):
        return  # Older published releases predate this acceptance gate.
    required = {
        'appearance': ('logoLoaded','lightModeApplied','persistedAfterReload','resetVerified'),
        'accessibility': ('highContrastApplied','scale200Applied','noHorizontalOverflow','ownerPreferencesSaved','persistedAfterReload'),
    }
    for group, checks in required.items():
        data = evidence.get(group)
        if not isinstance(data, dict) or any(data.get(check) is not True for check in checks):
            raise RuntimeError(f'Native {group} evidence incomplete')


def stage(platform, version, commit, channel='development', directory=Path("release_staging")):
    channel = validate_channel(channel)
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    if any(destination.iterdir()):
        raise RuntimeError("Release staging directory must be empty before staging")
    if platform == 'linux' and tuple(map(int,version.split('.')[:3])) >= (1,2,0):
        from scripts.build_ui_component import build
        compatibility=json.loads(Path('frontend/ui-compatibility.json').read_text())['compatible_backends']
        build('frontend/dist',destination/f'Kingdom-UI-{version}.zip',version,compatibility,[commit])
    filenames = [item.format(version=version) for item in INVENTORY[platform]]
    for name in filenames:
        source = (Path("desktop/bin") / ("kingdom-backend.exe" if platform == "windows" else "kingdom-backend")) if name.startswith("kingdom-backend-") else Path("desktop/dist") / name
        if not source.is_file() or source.stat().st_size == 0:
            raise RuntimeError(f"Required artifact missing: {source}")
        shutil.copy2(source, destination / name)
    for kind in ("backend", "desktop", "dependencies"):
        source = Path("evidence") / f"{kind}.json"
        evidence = json.loads(source.read_text())
        expected_platform = {"linux": "linux", "windows": "win32", "macos": "darwin"}[platform]
        if evidence.get("platform") != expected_platform:
            raise RuntimeError("Smoke evidence platform mismatch")
        if evidence.get("version") != version:
            raise RuntimeError("Smoke evidence version mismatch")
        if kind == "desktop" and not all(evidence.get(key) for key in ("dashboardLoaded", "profilePersisted", "catalogLoaded", "realtimeConnected", "runtimeStarted", "runtimeStopped", "taskExecuted")):
            raise RuntimeError("Desktop smoke evidence incomplete")
        if kind == "desktop" and (evidence["taskExecuted"].get("words") != 3 or evidence["taskExecuted"].get("verification") != "VERIFIED"):
            raise RuntimeError("Native task outcome evidence incomplete")
        if kind == "desktop" and evidence.get("arch") != "x64":
            raise RuntimeError("Smoke evidence architecture mismatch")
        if kind == "desktop":
            verify_accessibility_evidence(evidence, version)
        if kind == "backend" and not evidence.get("frontend_served"):
            raise RuntimeError("Backend smoke evidence incomplete")
        if kind == "dependencies" and (not evidence.get("audited") or evidence.get("findings")
                                      or evidence.get("cryptography") != "50.0.2"):
            raise RuntimeError("Dependency audit evidence incomplete")
        shutil.copy2(source, destination / f"{platform}-{kind}-evidence.json")
    shutil.copy2(Path("evidence/desktop.png"), destination / f"{platform}-desktop.png")
    if tuple(map(int,version.split('.')[:3])) >= (1,2,1):
        update_evidence = json.loads((destination/f'{platform}-desktop-evidence.json').read_text()).get('desktopUpdates',{})
        if not update_evidence.get('bridgeAvailable') or not update_evidence.get('settingsAvailable'):
            raise RuntimeError('Native update controls were not exercised')
        if platform == 'windows' and not update_evidence.get('existingDataPreserved'):
            raise RuntimeError('Windows in-place data retention was not verified')
        shutil.copy2(Path('evidence/updates.png'),destination/f'{platform}-updates.png')
    if tuple(map(int,version.split('.')[:3])) >= (1,2,0):
        for name in ('mission-workspace','governance'):
            shutil.copy2(Path('evidence')/f'{name}.png',destination/f'{platform}-{name}.png')
        if not all(json.loads((destination/f'{platform}-desktop-evidence.json').read_text()).get('missionWorkspace',{}).get(key) is True
                   for key in ('fiveLevels','largeEditor','attachmentRoundtrip','missionVerified')):
            raise RuntimeError('Native mission workspace evidence is incomplete')
    require({p.name for p in destination.iterdir()} == expected_artifact_names(platform, version),
            "Staged artifacts do not match the platform allowlist")
    artifacts = [{"filename": name, "size": (destination / name).stat().st_size,
                  "sha256": digest(destination / name), "platform": platform, "arch": "x86_64"}
                 for name in sorted(p.name for p in destination.iterdir())]
    manifest = {"version": version, "tag": f"v{version}", "commit": commit,
                "platform": platform, "release_channel": channel, "artifacts": artifacts}
    (destination / f"{platform}-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def verify(directory, version, commit, channel='development'):
    channel = validate_channel(channel)
    artifacts = []
    for platform, templates in INVENTORY.items():
        manifest_path = directory / f"{platform}-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        require(isinstance(manifest, dict), f"Invalid {platform} manifest")
        require(isinstance(manifest.get("artifacts"), list)
                and all(isinstance(item, dict) for item in manifest["artifacts"]),
                f"Invalid artifact list for {platform}")
        require(manifest.get("version") == version and manifest.get("commit") == commit,
                f"Release version/source mismatch for {platform} manifest")
        require(manifest.get("platform") == platform and manifest.get("tag") == f"v{version}",
                f"Release platform/tag mismatch for {platform} manifest")
        require(manifest.get("release_channel") == channel,
                f"Release channel mismatch for {platform} manifest")
        artifact_names = [item.get("filename") for item in manifest["artifacts"]]
        require(all(isinstance(name, str) for name in artifact_names),
                f"Invalid artifact filename in {platform} manifest")
        require(len(artifact_names) == len(set(artifact_names)),
                f"Duplicate artifact entry in {platform} manifest")
        require(set(artifact_names) == expected_artifact_names(platform, version),
                f"Unexpected or missing artifact in {platform} manifest")
        desktop_evidence = json.loads((directory / f'{platform}-desktop-evidence.json').read_text())
        require(desktop_evidence.get('version') == version, f"Desktop evidence version mismatch for {platform}")
        require(desktop_evidence.get('platform') == {'linux':'linux','windows':'win32','macos':'darwin'}[platform],
                f"Desktop evidence platform mismatch for {platform}")
        verify_accessibility_evidence(desktop_evidence, version)
        for artifact in manifest["artifacts"]:
            name = artifact["filename"]
            require(Path(name).name == name and name not in {".", ".."},
                    f"Unsafe artifact filename in {platform} manifest")
            require(artifact.get("platform") == platform and artifact.get("arch") == "x86_64",
                    f"Artifact platform/architecture mismatch: {name}")
            require(isinstance(artifact.get("size"), int) and not isinstance(artifact.get("size"), bool)
                    and artifact["size"] > 0, f"Invalid artifact size: {name}")
            require(isinstance(artifact.get("sha256"), str)
                    and re.fullmatch(r"[0-9a-f]{64}", artifact["sha256"]),
                    f"Invalid artifact hash: {name}")
            path = directory / name
            require(path.is_file() and path.stat().st_size == artifact["size"],
                    f"Artifact missing or size mismatch: {name}")
            require(digest(path) == artifact["sha256"], f"Artifact hash mismatch: {name}")
            artifacts.append(artifact)
    expected = set().union(*(expected_artifact_names(platform, version) for platform in INVENTORY))
    expected |= {f"{platform}-manifest.json" for platform in INVENTORY}
    require({p.name for p in directory.iterdir()} == expected, "Unexpected or missing staging files")
    release = {"product": "Kingdom", "release_name": "Kingdom v1TAS",
               "version": KINGDOM_PRODUCT_VERSION, "release_version": version,
               "kingdom_version": version,
               "contract_version": CENTIPEDE_API_CONTRACT_VERSION,
               "protocol": dict(CENTIPEDE_PROTOCOL),
               "protocol_version": "kingdom.cluster.v1",
               "capabilities": sorted(ALL_CAPABILITIES),
               "tag": f"v{version}", "commit": commit, "release_channel": channel,
               "artifacts": artifacts, "limitations": ["Windows installers are unsigned.",
               "macOS Intel build is unsigned and not notarized; Apple Silicon native build is not supplied."]}
    (directory / "release-manifest.json").write_text(json.dumps(release, indent=2) + "\n")
    checksums = "".join(f"{digest(p)}  {p.name}\n" for p in sorted(directory.iterdir()) if p.is_file())
    (directory / "SHA256SUMS").write_text(checksums)
    notes = f"""Kingdom v1TAS (v{version})

Source commit: `{commit}`

Verified native x86_64 installers: Linux AppImage and DEB, Windows NSIS, macOS Intel DMG. Each platform builds its own bundled backend; Python and Node.js are not required on the user's machine.

Every build passes the backend test suite, a frozen backend startup/readiness and frontend check, and a packaged desktop first-run setup/profile persistence/dashboard check that submits a real text-analysis task through the UI and verifies its result. Platform evidence and screenshots are attached. These checks establish the documented release gate; they are not exhaustive hardware compatibility testing.

Administrative APIs and live connections require owner authentication. Worker results are signed and bound to exact active leases. Approvals persist, expire, and can be consumed only once for the exact authorized operation. Supported tasks execute bounded text/Python analysis; AI text generation requires a configured model provider and never proves external actions occurred. Broker connection, live market data, and trade execution are unavailable. Desktop upgrades use these verified installers; automatic in-place desktop upgrades are not provided.

Windows installers are unsigned. The macOS Intel installer is unsigned and not notarized; a native Apple Silicon installer is not supplied. OS trust prompts may apply. No signing or notarization claim is made.

This patch adds the user-selected crowned K desktop icon and purple citadel artwork, with working device-local appearance settings: five palettes, custom accent, light/dark/device color mode, spacing, display size, reduced motion, background intensity and reset. Accent text and buttons adjust contrast automatically. Preferences persist on this browser or desktop installation.

This release adds a restrained interface, live recorded activity, persisted and enforced L0-L3 task autonomy, actual runtime polling modes, and cancellation of pending task approvals. Static sample topology and unsupported autonomy/mode cards are removed.

This release fixes knowledge text ingestion, draft skill teaching, worker identity displays, memory listing, task failure explanations, and log filters/timestamps. Device connections support single-use codes and locally generated QR links to a reachable HTTPS server. Browser companions require owner approval and do not gain owner/task authority; native mobile packages remain unavailable.

Portable JSON/YAML skill maps support strict import, preview, owner confirmation and canonical export with SHA-256. Public APIs is untrusted discovery metadata. Explicitly enabled Open Food Facts and Open-Meteo adapters run bounded read-only checks through permissioned local Knights and independent schema/hash verification. Pricing, unrestricted web search, authenticated provider adapters and arbitrary uploaded endpoints are unsupported. Discord is opt-in and disabled by default; its signed adapter and linking workflow are code-tested, but a live Discord connection has not been verified. Follow docs/DISCORD_SKILLMAPS.md for setup and deployment requirements.

Verify downloaded files with `sha256sum -c SHA256SUMS` (or compare SHA-256 using your platform's tools). Exact filenames, sizes, hashes, platforms, and source commit are recorded in `release-manifest.json`.
"""
    Path("release-notes.md").write_text(notes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["stage", "verify"])
    parser.add_argument("--platform", choices=list(INVENTORY))
    parser.add_argument("--version", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--channel", choices=CHANNELS, default="development")
    parser.add_argument("--directory", type=Path, default=Path("release_staging"))
    args = parser.parse_args()
    if args.command == "stage":
        stage(args.platform, args.version, args.commit, args.channel, args.directory)
    else:
        verify(args.directory, args.version, args.commit, args.channel)
