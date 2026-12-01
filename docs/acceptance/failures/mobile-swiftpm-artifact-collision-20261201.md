# iOS Simulator build: SwiftPM binary-artifact path collision

Date: 2026-12-01.
Status: **EXACT-HEAD HOSTED ANDROID/IOS SIMULATOR VALIDATION PASSED; SIGNED PHONE RELEASE AND PHYSICAL DEVICE ACCEPTANCE REMAIN BLOCKED**.
Priority: P1, native mobile build reliability.

## Reproduction

The iOS Simulator job in earlier mobile workflow run `46583443077` failed during `xcodebuild` package resolution after the Capacitor 8.5.2 Swift package was checked out. SwiftPM reported that downloads for the Cordova and Capacitor XCFramework artifacts already existed at the artifact-cache destination and could not be resolved. Android debug validation passed in the same workflow.

The prior cleanup removed only matching top-level entries from one cache directory. The retry path was not bounded or recorded, so the failure could not distinguish a stale partial artifact from a transient package-download failure.

## Repair and exact-head verification

- Clear the disposable SwiftPM binary-artifact caches before the simulator build.
- Use a job-unique cloned package checkout directory.
- Retry exactly once only when the first build reports the known `already exists in file system` artifact-path collision; clear only disposable runner caches and derived data before retrying.
- Preserve normal failure for compile errors, other dependency failures and a second collision.
- Run the existing fail-closed dependency audit before mobile `npm ci`, then run `npm audit --audit-level=high` against the locked mobile tree.
- Pin mobile's transitive `cross-spawn` to the upstream-fixed `7.1.1`.
- Exact PR #200 source head `9d33bb228d559c13170dc899c38185e8b9250c29` mobile workflow `46604986293` completed successfully.
- Android debug evidence artifact `15467500771` has ZIP SHA-256 `444a6891f4aa80eaabd29e80b06242083c35768ee55b8e9d7d092b2c391e6da0`; its `kingdom-debug.apk` has SHA-256 `a2181ad2eb067e8018753c67e29a08a32543ddf6b6ddd265f250649e4b80df5d`.
- iOS Simulator artifact `15465677027` has ZIP SHA-256 `2974925731a5cb53bb8f4e8602ac91f2088e62c832c0568549ae9a5b1d1579e7`; its `kingdom-ios-simulator.zip` has SHA-256 `da7f4d1c50ebcd201f72325048aa6cfa73e29669f6808e264d44a81fd1ef5640`.
- Both archive digests were checked against GitHub artifact metadata. Android activity/UI/log evidence and the iOS startup screenshot are included. These mobile artifacts expire March 1, 2027.

## Acceptance and limits

- [x] Exact-head mobile workflow completed successfully; Android debug/emulator and iOS Simulator build/smoke artifacts were produced and read back.
- [ ] A deterministic test must force the known SwiftPM artifact-path collision and prove the retry occurs only for that error; the successful workflow alone does not show that the retry branch was exercised.
- [ ] Signed Android APK and iOS device IPA remain unavailable; their release jobs were skipped.
- [ ] Physical Android/iPhone installation, real-device pairing, permission behavior and store compliance remain unverified.

No model downloads, new permissions, cloud inference, app signing, phone installation or publication were performed.
