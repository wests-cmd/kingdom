# Preparing native stable and preview releases

## Current preparation checkpoint

Published stable: [v1.2.11](https://github.com/wests-cmd/kingdom/releases/tag/v1.2.11). The v1.3.0 candidate is on [PR #200](https://github.com/wests-cmd/kingdom/pull/200). Native CI artifacts are opt-in test downloads, not stable releases.

## Three distinct delivery channels

1. **Development:** the working branch and pull request are source under review, not a downloadable or supported installer channel.
2. **Opt-in preview:** v1.3.0 downloads exist only after the exact current PR #200 source has a completed successful native workflow and its platform manifests and hashes have been checked. Until then, README must explicitly say that no downloads are available and must not retain links to older-source artifacts. When available, pin the source SHA, native workflow run, platform, signing limits, hashes and expiry. These are temporary CI artifacts, not a GitHub Release, durable prerelease package or stable-updater target; never overwrite stable assets.
3. **Stable:** only the latest published, verified GitHub Release is the supported update source. The current stable baseline remains v1.2.11.

The current preview installers report `1.3.0`. The updater in `backend/system/updater.py` reads only `/releases/latest` and offers an update only when the published stable version is strictly greater than the installed version. Therefore, if the eventual stable release is also `1.3.0`, a `1.3.0` preview installation will not be upgraded in place to that same-version stable release. Keep preview and stable in separate installations and data directories. Back up compatible data and reinstall the stable installer when promotion occurs. A future durable preview channel needs its own explicit channel identity, version/asset validation, opt-in updater path and isolated app-data root; none is published today.

4. Compare against the current stable baseline: reproduce the target improvement, confirm regressions and resource use, verify local startup without a mandatory passcode, and check full integrated task/approval/receipt and recovery paths. Record real model and installed security gates separately. A CI success alone is not promotion evidence.
5. Promote only when all required gates and independent trust-policy review pass. Prepare a new exact stable version and reviewed notes, merge through normal checks, run the existing exact-main native publication pipeline. Do not move existing tags or delete the rollback release.
6. After publication verify actual release assets and checksums, reconcile the default README, docs/status and updater-facing metadata. Test installation, health and rollback before advertising new capabilities. Continue the next preview from the newly proven stable baseline.

A preview CI artifact is not a permanent signed prerelease package and must not be advertised as one. The existing stable updater intentionally ignores prereleases. Keep the live-model and physical acceptance gates intact.

The canonical version is the literal `STATE['version']` in backend/state.py.
Native CI resolves it once, validates the four package versions and three lockfile
root versions, and requires reviewed version-specific release notes. All platform
builds and aggregate publication use that version and the exact candidate SHA.

Stable publication additionally requires the existing completion ledger to be
classified `public-ready` (or the stronger `security-ready`) with every P0/P1
dependency satisfied. A source candidate can still build preview artifacts but
cannot publish stable. Existing draft or published releases are never deleted or
replaced; a pre-existing tag must already point at the exact reviewed commit.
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
URLs with the actual latest published release. If preview links are present, it checks that
PR #200's recorded source is an ancestor of the current head with only approved pointer-only
changes, that the native run built that exact source, and that each platform artifact still
exists and has not expired. If no preview links are present, it requires an explicit no-download
state and still verifies the exact source/run identity. A stale preview link or an out-of-date
stable asset list fails the documentation check.

This metadata check does not download installers or certify their bytes. The
native release workflow remains responsible for archive manifests, per-file
hashes, installer smoke tests and source identity. Physical installation,
multi-computer recovery, real model tiers and installed-security acceptance remain
separate ledger gates; this guard never changes their status.
