# Preparing native stable and preview releases

## Current preparation checkpoint

Published stable: [v1.2.11](https://github.com/wests-cmd/kingdom/releases/tag/v1.2.11). The v1.3.0 candidate is on [PR #200](https://github.com/wests-cmd/kingdom/pull/200). Native CI artifacts are opt-in test downloads, not stable releases.

## Three distinct delivery channels

1. **Development:** the working branch and pull request are source under review, not a downloadable or supported installer channel.
2. **Opt-in preview:** expose a downloadable candidate only after the exact current PR #200 source has completed backend, frontend, documentation, mobile and native checks. Verify the native run's source SHA, platform manifests, archive digests, per-file hashes and artifact expiry. Label every artifact as temporary, unsigned where applicable, and not a GitHub Release or stable-updater target. Use a separate disposable installation and data directory. Never replace stable assets.
3. **Stable:** only the latest published, verified GitHub Release is the supported download and update source. The current stable baseline is v1.2.11.

The v1.3.0 preview uses the same application version as the planned release. The current updater in `backend/system/updater.py` reads only `/releases/latest` and offers an update only when the published stable version is strictly greater than the installed version. Therefore a 1.3.0 preview cannot be upgraded in place to a 1.3.0 stable release. Keep preview and stable in separate installations and data directories; back up compatible data and reinstall the stable package when promotion occurs. A durable preview channel would require its own explicit channel identity, version/asset validation, opt-in updater path and isolated app-data root. No such durable channel is published today.

Compare each preview against the current stable baseline: reproduce the target improvement, confirm regressions and resource use, verify local startup without mandatory protection, and test the integrated task/approval/receipt and recovery paths. Record real model-size and installed-security gates separately. A CI success alone is not promotion evidence.

Promote only when every required gate and independent protected-policy review passes. Prepare a new exact stable version and reviewed notes, merge through normal checks, and run the existing exact-main native publication pipeline. Never move existing tags or delete the rollback release.

After publication, verify actual release assets and checksums; reconcile the default README, documentation, version metadata and updater-facing metadata. Test installation, health and rollback before advertising new capabilities. Continue the next preview from the newly proven stable baseline.

A preview CI artifact is temporary test output, not a permanent signed prerelease package. The stable updater intentionally ignores prereleases. Keep live-model, physical installed and security acceptance gates intact.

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
installers, audits dependencies and checks artifact hashes. An ordinary push to main and the default manual workflow dispatch are verification-only;
they do not publish. Stable publication requires an explicit lightweight vX.Y.Z
tag push, or a manual dispatch on main with publish=true after that tag already
exists. In either case the publisher verifies that the tag is the exact current
main commit and matches the canonical version. The publisher never creates, moves
or deletes tags. It refuses to replace any existing draft or published release;
a version collision requires a separately reviewed new version. After all native
builds pass, it creates a new draft, downloads and verifies the uploaded bytes,
and only then makes the release stable. If a failed attempt already left a draft,
stop for owner review rather than deleting or overwriting it. Preparation never
pushes, tags, builds or publishes.

Version-script and versioned release-note changes trigger native checks. PR
checks and branch protections remain applicable; docs-only changes are not a
reason to assume required checks are waived.
