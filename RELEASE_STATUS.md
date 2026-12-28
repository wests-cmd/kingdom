# Release status

Last reconciled: 2026-12-28
Default branch: `main`
Source commit: `3075859dfc3f7efc32a71eab55423ecf4538cb93`

## Release identity
- Published stable: **v1.2.11** (README release identity).
- Next target: **v1.3.0 development preview**; not a stable release.
- Supported published packages documented: Windows x64, Intel macOS, Linux x64, Debian/Ubuntu x64.
- Published Windows/macOS installers are unsigned; macOS is not notarized (existing README disclosure).

## Verification
- Main source SHA above is the merged #298 commit.
- Post-merge CI and native run were checked in the portfolio review: Linux and Windows native jobs passed; macOS verification was still running at that checkpoint. Recheck exact-head runs before publishing.
- No v1.3.0 release is certified by this file.

## Release blockers
- #277: v1.3 desktop dependency audit and artifact ancestry.
- #240: one durable fleet-wide heavy-job admission slot across local and remote paths.
- #172 and #208: installed-runtime adversarial security gates remain mandatory.
- #186–#188 and #181: isolated desktop worker, durable always-on recovery, daily-driver and real-user acceptance.
- Reconcile UX PRs #287 and #289–#292 against current main and validate one integrated user journey.

## Release gate
Do not publish v1.3.0 until clean dependency installation/audit, supported-platform packaging, installed-runtime security evidence, local-to-remote task lifecycle, cancellation/revocation, restart recovery, checksums and exact source/tag identity all pass.

## Evidence discipline
This status records repository declarations and the verification checkpoint above. Update it only with exact commit SHAs, workflow run IDs, job outcomes and real-device test dates. A green unit-test suite is not installed-runtime certification.
