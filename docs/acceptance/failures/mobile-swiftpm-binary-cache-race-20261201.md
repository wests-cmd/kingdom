# iOS simulator CI: SwiftPM binary artifact cache race

Date: 2026-12-01. Stable base: `ed91e57dc1774df1bbf990e2f552243b94202d93`.
Branch: `fix/ios-swiftpm-toolchain-20261201`.
Status: **WORKFLOW REMEDIATION CANDIDATE; exact-head mobile CI pending**.
Priority: P1 release gate.

## Observed failure

Kingdom PR #200 source `bea183d30f0c8c088573bad5e2663c785635caa5`, mobile workflow run `46583443077`, iOS Simulator job attempt 2, failed during SwiftPM dependency resolution. The log reports both Capacitor and Cordova binary targets failing with `already exists in file system` under `~/Library/Caches/org.swift.swiftpm/artifacts`. Android debug validation passed on the same run.

This error signature matches SwiftPM issue #10138: binary artifact cache entries can race when package resolution runs concurrently. The upstream fix was merged in SwiftPM PR #10203 and backported to the 6.4 release line. The failing runner was macOS 15 arm64 using Xcode 16.4, which predates that fix.

References:
- https://github.com/swiftlang/swift-package-manager/issues/10138
- https://github.com/swiftlang/swift-package-manager/pull/10203
- https://github.com/swiftlang/swift-package-manager/pull/10253

## Repair

- Move the simulator job to GitHub-hosted `xcode-27` (not a self-hosted runner) so the CI toolchain includes SwiftPM 6.4.
- Record exact `xcodebuild -version` and `swift --version` in every run.
- Resolve the package graph once into job-local `build/swiftpm-cache` and `build/swiftpm-checkouts`.
- Build with `-disableAutomaticPackageResolution` and the same cache/checkouts, preventing a second implicit resolution pass.
- Keep the Capacitor-managed Package.swift and package versions unchanged; add no dependency.

The iOS deployment target remains iOS 15; the selected Xcode supports that target. The signed device IPA job remains disabled without explicit signing configuration.

## Acceptance

- [ ] Exact-head mobile workflow: Android debug build and emulator smoke test pass.
- [ ] Exact-head mobile workflow: iOS simulator package resolution and build pass on the recorded SwiftPM 6.4 toolchain.
- [ ] The simulator app installs, launches and emits its startup screenshot.
- [ ] No signed iPhone distribution claim is made; simulator output is not an IPA.
- [ ] Physical iPhone installation and real device pairing remain separate, unverified gates.

## Rollback

Revert the workflow change through the normal PR process. No application code, data, identity, model, permission or release metadata changes.
