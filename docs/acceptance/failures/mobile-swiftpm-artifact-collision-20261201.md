# iOS Simulator build: SwiftPM binary-artifact path collision

Date: 2026-12-01.
Source: PR #200 head `bea183d30f0c8c088573bad5e2663c785635caa5`.
Status: **SOURCE REPAIR CANDIDATE; exact-head mobile CI pending**.
Priority: P1, native mobile build reliability.

## Reproduction

The iOS Simulator job in mobile workflow run `46583443077` failed during `xcodebuild` package resolution after the Capacitor 8.5.2 Swift package was checked out. SwiftPM reported that downloads for the Cordova and Capacitor XCFramework artifacts already existed at the artifact-cache destination and could not be resolved. Android debug validation passed in the same workflow.

The prior cleanup removed only matching top-level entries from one cache directory. The retry path was not bounded or recorded, so the failure could not distinguish a stale partial artifact from a transient package-download failure.

## Repair

- Clear the disposable SwiftPM binary-artifact caches before the simulator build.
- Use a job-unique cloned package checkout directory.
- Retry exactly once only when the first build reports the known `already exists in file system` artifact-path collision; clear only disposable runner caches and derived data before retrying.
- Preserve normal failure for compile errors, other dependency failures and a second collision.
- Run the existing fail-closed dependency audit before mobile `npm ci`, then run `npm audit --audit-level=high` against the locked mobile tree.
- Pin mobile's transitive `cross-spawn` to the upstream-fixed `7.1.1`.

## Acceptance and limits

- [ ] Exact-head mobile workflow: Android debug/emulator and iOS Simulator build/smoke.
- [ ] Mobile `npm audit --audit-level=high` passes with no high/critical findings.
- [ ] Retry is exercised only for the specific SwiftPM artifact-path collision and never masks unrelated failures.
- [ ] A simulator build is not an installable iPhone IPA or physical-device test. Signed IPA and physical iPhone acceptance remain blocked pending approved signing credentials and device evidence.

No model downloads, new permissions, cloud inference, app signing or publication were performed.
