# Preparing native stable and preview releases

## Current preparation checkpoint

Published stable: [v1.2.11](https://github.com/wests-cmd/kingdom/releases/tag/v1.2.11). The v1.3.0 candidate is on [PR #200](https://github.com/wests-cmd/kingdom/pull/200). Exact-source preview build `6c1144ff38870e7b0182f95e3b7bcadbd910e652` passed backend/frontend, mobile and native workflows (runs 46947805878, 46947805989 and 46947805697); documentation/live-inventory run 46955915247 passed on pointer-only head `0a1387c9849424b09ad051946322370529699f2c`. Temporary native artifacts expire January 1, 2027 UTC and mobile simulator/debug artifacts expire March 2, 2027 UTC. The native public-release job was skipped. The first post-pointer backend/native preflight stopped on a missing DOC-01 evidence SHA-256; the manifest digest has been added and those workflows must rerun. Native CI artifacts are opt-in test downloads, not stable releases.

## Three distinct delivery channels

1. **Development:** the working branch and pull request are source under review, not a downloadable or supported installer channel.
2. **Opt-in preview:** expose a downloadable candidate only after the exact current PR #200 source has completed backend, frontend, documentation, mobile and native checks. Verify the native run's source SHA, platform manifests, archive digests, per-file hashes and artifact expiry. Label every artifact as temporary, unsigned where applicable, and not a GitHub Release or stable-updater target. Use a separate disposable installation and data directory. Never replace stable assets.
3. **Stable:** only the latest published, verified GitHub Release is the supported download and update source. The current stable baseline is v1.2.11.

The v1.3.0 preview uses the same application version as the planned stable release. The native desktop updater is `desktop/updates.js`: it reads a version-matched `kingdom-release.json` manifest and only a build explicitly classified as `stable` may query `/releases/latest`. Its GitHub transport uses a dedicated HTTPS agent with Node's bundled CA roots, explicit certificate verification and TLS 1.2+, without environment-derived CA or proxy settings; redirects are restricted to allowlisted GitHub hosts on port 443 and malformed redirects fail closed. Preview, development and unknown builds fail closed and use separate user-data roots. `backend/system/updater.py` remains a separate stable-feed helper; it is not the native desktop updater entry point. A 1.3.0 preview cannot be upgraded in place to a 1.3.0 stable release because the version is the same and preview updater access is disabled. The preview installer still lacks a distinct native application/install identity, so side-by-side installation is not certified: do not install a preview over a stable copy or on a normal user machine. Use only an isolated disposable test environment until that identity is implemented. No durable public preview release is published today.

Compare each preview against the current stable baseline: reproduce the target improvement, confirm regressions and resource use, verify local startup without mandatory protection, and test the integrated task/approval/receipt and recovery paths. Record real model-size and installed-security gates separately. A CI success alone is not promotion evidence.

Promote only when every required gate and independent protected-policy review passes. Prepare a new exact stable version and reviewed notes, merge through normal checks, and run the existing exact-main native publication pipeline. Never move existing tags or delete the rollback release.

Fleet release reconciliation compares the desired `stable` or `preview` channel with each signed report; an unknown or mismatched channel is never classified as current. Development is not a promotable fleet target.

Stable publication is separately blocked by `scripts/check_completion_evidence.py --require-public-ready`: the existing ledger must be classified `public-ready` or `security-ready`, every P0/P1 item must be `VERIFIED`, and verified items must have verified dependencies plus attributable immutable evidence. The current `source-candidate` classification is not publishable. Preview CI does not change the ledger or unlock stable publication.

After publication, verify actual release assets and checksums; reconcile the default README, documentation, version metadata and updater-facing metadata. Test installation, health and rollback before advertising new capabilities. Continue the next preview from the newly proven stable baseline.

A preview CI artifact is temporary test output, not a permanent signed prerelease package. The stable updater intentionally ignores prereleases. Keep live-model, physical installed and security acceptance gates intact.

The source candidate now reads its immutable build manifest before enabling the desktop updater and gives non-stable builds separate user-data roots (`Kingdom-Preview`, `Kingdom-Development`, or `Kingdom-Unknown`). Stable builds retain the existing data root. The native installer still needs a distinct preview application/install identity before side-by-side installation is certified; do not install a preview over a stable copy. No preview installer or GitHub Release is published by this change.

The canonical version is the literal `STATE['version']` in backend/state.py.
Native CI resolves it once, validates the four package versions and three lockfile
root versions, and requires reviewed version-specific release notes. All platform
builds and aggregate publication use that version and the exact candidate SHA.
This removes workflow version edits; it does not remove test or publication gates.

Run `python scripts/prepare_version.py X.Y.Z` first. This is a dry-run: it reports
the proposed files and performs no writes. Choose an explicit newer stable
version. Review that plan, then use the same command with `--apply` when ready.
If old package metadata diverges, the command stops; inspect it before explicitly
adding `--repair-existing-metadata`. This migration option repairs metadata only,
not runtime or acceptance failures.

Preparation synchronizes backend/state.py, frontend/desktop/mobile/native-mobile
package versions, their existing lockfile root entries, Android versionName and
iOS MARKETING_VERSION. It also resets frontend/ui-compatibility.json to the new
backend version only, preserving other catalog keys. Older-backend compatibility
is not inherited; add it only after independent compatibility acceptance.
Validation requires that the explicit catalog include the canonical version.
Dependency versions and Android/iOS store build numbers
are preserved; store publication and signing remain separate work. Historical
release notes and README download links are not blindly rewritten.

All changes are validated and staged before replacement. Failed replacements
roll back prior replacements. Each file replacement is atomic; the collection is
not a filesystem transaction and is not power-loss atomic. An interrupted process
can retain `.version-preparation.lock`; inspect the files and restore consistency
before removing that lock and retrying. Do not run preparation concurrently with
other metadata edits or an in-progress candidate verification.

The generated docs/releases/vX.Y.Z.md is a scaffold with
`<!-- RELEASE_REVIEW_REQUIRED -->`. Replace it with factual reviewed changes,
exact-source validation and remaining limits, then remove that marker. Native CI
rejects missing or unreviewed notes. A scaffold is never evidence of passing tests,
trusted signing, general autonomous coding or hardware acceptance.

Run `python scripts/validate_version.py --tag vX.Y.Z` and relevant tests locally.
Commit the reviewed metadata, notes and actual implementation together through
the normal PR process. Native CI still builds/tests three platforms, exercises
installers, audits dependencies and checks artifact hashes. Main publication still
requires the exact current main SHA and matching tag, refuses to replace an
already published release, creates a draft, downloads/verifies its bytes, and
only then makes it stable. Preparation never pushes, tags, builds or publishes.

Version-script and versioned release-note changes trigger native checks. PR
checks and branch protections remain applicable; docs-only changes are not a
reason to assume required checks are waived.
## Automated README and channel-drift guard

The documentation workflow runs `python scripts/check_download_inventory.py --offline`
on pull requests to validate that the README keeps stable and preview channels
separate, pins a stable asset inventory, names all three supported x86_64 preview
artifacts, and discloses that those artifacts are temporary and not updater-visible.
On main and PR #200, the same workflow uses read-only GitHub metadata to compare pinned stable
URLs with the actual latest published release. An explicit no-download preview state must
contain no temporary artifact links and no self-referential source/run pointers. When downloads
are advertised, the check verifies that PR #200's recorded source is an ancestor of the current
head with only approved pointer-only changes, the native run built that exact source, and each platform artifact plus the cross-platform manifest artifact still exists,
its archive digest matches the README, and it has not expired. A stale preview link or an out-of-date
stable asset list fails the documentation check.

This metadata check does not download installers or certify their bytes. The
native release workflow remains responsible for archive manifests, per-file
hashes, installer smoke tests and source identity. Physical installation,
multi-computer recovery, real model tiers and installed-security acceptance remain
separate ledger gates; this guard never changes their status.

