# Kingdom

Kingdom is a standalone, local-first AI command center and governed distributed runtime. Use your own models, tools and approved Knight computers without needing a browser for the native desktop application.

## Install Kingdom — no terminal needed

**Stable — v1.2.11 (published November 26, 2026).** Choose your computer. These are the actual published installers, not source ZIPs or backend-only files.

| Computer | Stable download |
| --- | --- |
| Windows 64-bit (Intel/AMD) | **[Windows installer (.exe)](https://github.com/wests-cmd/kingdom/releases/download/v1.2.11/Kingdom-Setup-1.2.11.exe)** |
| Intel Mac (not Apple Silicon) | **[macOS installer (.dmg)](https://github.com/wests-cmd/kingdom/releases/download/v1.2.11/Kingdom-1.2.11.dmg)** |
| Linux 64-bit (Intel/AMD) | **[Linux AppImage](https://github.com/wests-cmd/kingdom/releases/download/v1.2.11/Kingdom-1.2.11.AppImage)** |
| Debian/Ubuntu 64-bit (Intel/AMD) | **[Debian package (.deb)](https://github.com/wests-cmd/kingdom/releases/download/v1.2.11/kingdom-desktop_1.2.11_amd64.deb)** |

[Latest stable release](https://github.com/wests-cmd/kingdom/releases/latest) · [SHA256SUMS](https://github.com/wests-cmd/kingdom/releases/download/v1.2.11/SHA256SUMS) · [Release manifest](https://github.com/wests-cmd/kingdom/releases/download/v1.2.11/release-manifest.json)

Install and launch Kingdom. On its own computer the opening passcode is optional, off by default; no owner code needs to be created for ordinary local use. Start Runtime and try built-in text analysis without an external model. For remote computers or phones, use authorized device pairing. Windows and Intel macOS installers are unsigned, and the Mac package is not notarized; do not bypass operating-system security warnings. No published Apple Silicon, Android APK or iOS IPA is currently supplied.

## Try the next Kingdom — v1.3.0 development preview

These downloads are **temporary, opt-in CI artifacts**—not a GitHub Release, not a durable preview channel, and not discoverable by the stable updater. Published stable remains **v1.2.11**.

**Current preview build:** [Verified native workflow run #46923671698](https://github.com/wests-cmd/kingdom/actions/runs/46923671698). The native build is bound to PR #200 source head `29aec4cd996394b821b84a95978eb4d1d6d3eab2`, merge-build base `5e5061ccbb2c0ef940a904fb401597754fb1953f`, and manifest merge-build commit `a6eaf20b816ed0e97f7d4f09228f3b104a21fd78`. The cross-platform manifest records release version 1.3.0, channel `preview`, and per-file SHA-256 values. The native workflow verified the three platform archive digests and `SHA256SUMS`; its public-release job was skipped.

| Platform | CI artifact ZIP | Archive SHA-256 |
| --- | --- | --- |
| Windows x86_64 | [Download ZIP](https://github.com/wests-cmd/kingdom/actions/runs/46923671698/artifacts/15632315161) | `sha256:6d53c0136523650cac0dae9b25d1dec83b98ceb35c77846e3ac292437ae5e687` |
| Intel macOS x86_64 | [Download ZIP](https://github.com/wests-cmd/kingdom/actions/runs/46923671698/artifacts/15631751573) | `sha256:5d39222abb5ff29bc9485665992417f2be6f9ecbaa1a8822da647ca2d890c182` |
| Linux x86_64 | [Download ZIP](https://github.com/wests-cmd/kingdom/actions/runs/46923671698/artifacts/15628579309) | `sha256:011928766e7d30b545d7ff2d1d7dbfa179991b1852e98bc347e6509f65f243e4` |
| Cross-platform manifest | [Download manifest ZIP](https://github.com/wests-cmd/kingdom/actions/runs/46923671698/artifacts/15632076597) | `sha256:c252b5dd837cd387ac43e437f3bd9571c617f2076113f121d5dacb04f55e35ed` |



Artifact source PR head: `29aec4cd996394b821b84a95978eb4d1d6d3eab2`

Artifact merge-build base: `5e5061ccbb2c0ef940a904fb401597754fb1953f`

Manifest merge-build commit: `a6eaf20b816ed0e97f7d4f09228f3b104a21fd78`

Artifact retention ends January 1, 2027 (UTC). The archive SHA-256 values identify the ZIPs; the included manifest records installer filenames, sizes and per-file SHA-256 values. Extract the selected ZIP and verify its files against the manifest before testing.

**Preview safety and limits:** preview builds use a separate `Kingdom-Preview` data directory and the stable in-app updater is disabled. The preview app/install identity is not yet certified for side-by-side installation, so use only a disposable test environment; do not install over or alongside the stable copy. Windows installers are unsigned; Intel macOS is unsigned and not notarized; no Apple Silicon installer is supplied. Mobile CI produced an Android debug/emulator build and an iOS Simulator build only—not signed distribution packages. No real model-tier, physical installation, upgrade/rollback, or multi-computer acceptance is claimed. Use the published stable release for normal use.
## Watch: Download and use Kingdom (beginner video)

[![Kingdom getting started: from GitHub to your first task](https://raw.githubusercontent.com/wests-cmd/kingdom/main/docs/media/kingdom-getting-started-preview.gif)](https://github.com/wests-cmd/kingdom/blob/main/docs/media/kingdom-getting-started.mp4)

**[Watch the illustrated v1.2.6 install-and-first-task video (with narration)](https://github.com/wests-cmd/kingdom/blob/main/docs/media/kingdom-getting-started.mp4)** · [Read the step-by-step transcript](docs/GETTING_STARTED_VIDEO.md)

Start right here on the Kingdom GitHub page. The video shows where to click to get the published native installer, how to launch the app, configure a model when needed, start Runtime, run **Tasks → Analyze text**, and check the result. It uses illustrated v1.2.6 screens, not a live GitHub or app recording. The [current release](https://github.com/wests-cmd/kingdom/releases/latest) and your OS security protections remain authoritative; native Windows/macOS packages are unsigned.

## Overview

Kingdom is a standalone web and desktop command center for models, Apprentices,
governed tasks, shared knowledge and approved Knight computers. Its direction is
plan → place → execute → verify → remember → adapt. A connected computer or an
AI answer is not proof that a task completed.

**Current stable native downloads:** [Latest published Kingdom release](https://github.com/wests-cmd/kingdom/releases/latest).
The installer links above were verified against published v1.2.11 assets. Source branches, preview artifacts and installed applications are distinct.

**Security status:** Published v1.2.11 is the stable download baseline. Source and packaging checks do not certify all installed security gates. These checks do not establish physical
multi-computer security acceptance or OS signing. See [open security acceptance](https://github.com/wests-cmd/kingdom/issues/172).

<img src="frontend/public/branding/kingdom-icon.png" alt="Kingdom crowned K" width="72">

### Install the desktop app

The **four matching, one-click downloads are at the top of this README**. Open the selected package; native releases include the backend runtime. Do not download the source ZIP or a backend-only executable when you want the desktop app.

For integrity checks, use the [v1.2.11 SHA256SUMS](https://github.com/wests-cmd/kingdom/releases/download/v1.2.11/SHA256SUMS) and [release manifest](https://github.com/wests-cmd/kingdom/releases/download/v1.2.11/release-manifest.json). The macOS package targets **Intel**; Windows/macOS are unsigned, and the Mac package is not notarized. These packages are not ARM64 or mobile releases. If app-control blocks the install, do not bypass protections: see [beginner troubleshooting](docs/GETTING_STARTED_VIDEO.md) or [report a problem](https://github.com/wests-cmd/kingdom/issues).

You can test built-in text analysis without a model. For model-generated answers, configure and test a supported provider under **Routing**. An optional local opening passcode starts disabled; pairing and owner access require separate authorization. [Mission guide](docs/MISSION_WORKSPACE.md).

## Project map

| Piece | Authoritative files | Role |
| --- | --- | --- |
| Web interface | [frontend](frontend), [Vite configuration](frontend/vite.config.js) | React UI; development port 5173; built assets served by the backend |
| API and runtime | [backend/main.py](backend/main.py), [backend/api.py](backend/api.py), [runtime](backend/runtime) | FastAPI, scheduling, policy, tasks and SQLite evidence |
| Connected computers | [backend/cluster](backend/cluster) | Signed peer communication, approvals, capabilities and leases |
| Desktop shell | [desktop](desktop) | Electron wrapper around the bundled loopback backend |
| Companion clients | [apps/mobile](apps/mobile) | Separate web/native companion source and pairing flows |
| Packaging and checks | [scripts](scripts), [.github/workflows](.github/workflows), [tests](tests) | Builds, validation, release and regression evidence |

See [architecture](docs/ARCHITECTURE.md) for request flow and boundaries. Runtime
layout and existing imports stay intact; documentation navigation is the common
entry point rather than a second application tree.

## Run locally

Source development uses Python 3.12 and Node.js 24, matching CI. From the repo root:

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements-dev.txt
npm --prefix frontend ci
npm --prefix frontend run build
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/`. In PowerShell, use `python` and activate with
`venv\Scripts\Activate.ps1` instead. Build the frontend **before** starting the
backend so its static routes find `frontend/dist`. The working directory owns
the source-run `data/` directory. [Development guide](docs/DEVELOPMENT.md) covers
the optional separate Vite server and desktop packaging prerequisites.

## Configuration

The backend reads process environment; copying [.env.example](.env.example)
does not establish that a launcher loads it. Source administrative requests use
`data/owner-token` or `KINGDOM_OWNER_TOKEN`. Keep these private and outside tasks,
maps, source control and public chats. `ALLOWED_ORIGINS` controls browser origins;
frontend development can use `VITE_API_URL` for an explicitly selected backend.
Provider selection, existing grants and autonomy are separate controls.
[Operations and configuration](docs/OPERATIONS.md).

Source also includes opt-in [planning help and retained lessons](docs/PLANNING_HELP.md):
verified local reuse, optional owner-connected ChatGPT advice, and selected local
training exports. It starts disabled and does not establish an installed fleet
update or a complete autonomous coding-and-release loop.

## Verification

Documentation navigation: `python scripts/check_docs.py` (Python 3 standard library). CI checks the same local targets and required README sections; it does not check external URLs or prove runtime completion.

With development dependencies installed and web assets built:

```bash
python -m pytest
node --test frontend/tests/*.test.js apps/mobile/mobile-client.test.js
python scripts/validate_version.py
```

These commands do not prove physical-device connectivity or installed updates.
Use the [cluster shipping checklist](docs/CLUSTER_SHIPPING_CHECKLIST.md) and
[release process](docs/RELEASE_PROCESS.md) for those separate gates.

## Operations and updates

Windows v1.2.1+ exposes **Settings → Desktop updates**. macOS/Linux use their
matching package. Back up data before updates; verify the exact installed source
and rollback path. Publishing a release does not update every Knight.
[Operations](docs/OPERATIONS.md), [containers](docs/docker-cluster.md),
[vault/device layout](docs/VAULT_AND_DEVICE_LAYOUT.md).

## Integrations

[Centipede OS](https://github.com/wests-cmd/Centipede-os) is a separate application
and OS-image project. Configure its connection explicitly; installing either
product does not install, trust or authorize the other. Models, CLI harnesses,
Discord adapters, public APIs and portable skill maps are optional integrations.
Maps and community membership grant no execution authority.
[Integration boundaries](docs/ARCHITECTURE.md#integrations).

For another device, use a reachable trusted HTTPS server, create a single-use
pairing code and approve it. `localhost` on a phone refers to the phone.
[Device connections](docs/device-connections.md).

## Status and roadmap

The published release supports bounded governed work, programmes, scoped peer
reports and analysis tools. General autonomous repository coding, automatic
installation on every Knight, universal self-repair and broad hardware support
remain separate acceptance work. [Current status](docs/PROJECT_STATUS.md),
[architecture direction](docs/ADAPTIVE_CLUSTER_CORE.md), [roadmap](docs/HARNESS_ROADMAP.md).

## Documentation

Start at the [documentation index](docs/README.md): setup, development,
operations, integration, verification and historical reports have separate homes.
Use [GitHub Issues](https://github.com/wests-cmd/kingdom/issues) for reproducible
bugs and [Kingdom Discord](https://discord.gg/4b8f9YS2Wp) for community help.
Never post credentials or private linking codes. [Community guide](docs/COMMUNITY_GUIDE.md).

## License

Read the [CYA License v2.0](LICENSE) and [commercial-use policy](COMMERCIAL_USE.md).
