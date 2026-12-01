# Desktop build dependency: Windows command injection in cross-spawn

Date: 2026-12-01. Stable base: `ed91e57dc1774df1bbf990e2f552243b94202d93`.
Status: **MAIN FIX MERGED; PREVIEW FORWARD-PORT CANDIDATE, exact-head preview CI pending**.
Priority: P0, build-time supply-chain security.

## Reproduction

The native-release job for Kingdom PR #200 at source `bea183d30f0c8c088573bad5e2663c785635caa5` failed on Linux, Windows and Intel macOS at `npm audit --audit-level=high`. Each platform reported critical `cross-spawn@7.0.6` through the existing `builder-util` and `@malept/cross-spawn-promise` dependency tree.

The published advisories describe Windows command injection when untrusted arguments are routed through `cmd.exe` and a batch-file invocation is misclassified:
- https://github.com/advisories/GHSA-ghv9-86vm-4v8m
- https://github.com/advisories/GHSA-w3gc-668g-rf8f

## Main remediation and verification

- Upstream `moxystudio/node-cross-spawn@v7.1.1` retains the existing dependencies and MIT license.
- PR [#226](https://github.com/wests-cmd/kingdom/pull/226) pinned the shared desktop dependency to `7.1.1`, added an override floor, and merged to main as `1a6a5203614f972f179e2cec8e37bed1a5558b7c`.
- Exact PR workflows passed: native release `46584830326`, Kingdom CI `46584830363`, documentation `46584830373`.
- The subsequent main push run `46587425097` built and passed all three native platform jobs. Its publication job stopped because the already-published `v1.2.11` release exists; it explicitly refused to replace stable assets. No tag or release asset was changed.
- The preview forward-port keeps the v1.3 desktop version and existing minimatch override while applying the cross-spawn floor. The preview's exact-head CI remains required.

## Acceptance and limits

- [x] Main PR exact-head dependency audit and native packaging passed.
- [ ] Exact-head PR #200 desktop `npm ci`, audit and Linux/Windows/Intel macOS packaging.
- [ ] Keep the pre-install audit fail-closed for vulnerable or unpinned cross-spawn lock entries.
- [ ] No unrelated dependency or lockfile changes.
- [ ] Installed Windows exploit resistance and physical-machine security acceptance remain separate, unverified gates.

A clean npm audit is dependency evidence, not a complete installed-Windows exploit test or release certification. Stable v1.2.11 assets remain immutable.

## Rollback

Revert the manifest/lockfile changes together through the normal reviewed PR path. Reverting restores the known dependency finding. No application schema, data or authority migration is involved.
