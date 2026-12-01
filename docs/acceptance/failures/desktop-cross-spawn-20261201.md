# Desktop build dependency: Windows command injection in cross-spawn

Date: 2026-12-01. Stable base: `1a6a5203614f972f179e2cec8e37bed1a5558b7c`.
Status: **PREVIEW FORWARD-PORT VERIFIED BY EXACT-HEAD HOSTED CI; INSTALLED EXPLOIT RESISTANCE REMAINS UNVERIFIED**.
Priority: P0, build-time supply-chain security.

## Reproduction

The native-release job for Kingdom PR #200 at the earlier source `bea183d30f0c8c088573bad5e2663c785635caa5` failed on Linux, Windows and Intel macOS at `npm audit --audit-level=high`. Each platform reported critical `cross-spawn@7.0.6` through the existing `builder-util` and `@malept/cross-spawn-promise` dependency tree.

The published advisories describe Windows command injection when untrusted arguments are routed through `cmd.exe` and a batch-file invocation is misclassified:
- https://github.com/advisories/GHSA-ghv9-86vm-4v8m
- https://github.com/advisories/GHSA-w3gc-668g-rf8f

## Main remediation and exact preview verification

- Upstream `moxystudio/node-cross-spawn@v7.1.1` retains the existing dependencies and MIT license.
- PR [#226](https://github.com/wests-cmd/kingdom/pull/226) pinned the shared desktop dependency to `7.1.1`, added an override floor, and merged to main as `1a6a5203614f972f179e2cec8e37bed1a5558b7c`.
- PR #200 source head `9d33bb228d559c13170dc899c38185e8b9250c29` was built against that main base; merge-build commit `d26c123b59509f47ee452080cd301bf5f4f1299a` has exactly those two parents.
- Exact-head workflows passed: native release `46604986217`, Kingdom CI `46604986208`, documentation `46604986245`, and mobile companion `46604986293`.
- All three native jobs completed `npm audit --audit-level=high`, full pytest, frozen backend smoke, installer packaging, and actual installer setup/dashboard smoke. Windows reported 2,270 passed / 24 skipped; Linux and Intel macOS reported 2,303 passed / 5 skipped. No job failed.
- Temporary native artifacts: Windows `15465743021` (ZIP SHA-256 `55275a527f180e7c535b542f6d619b1773a84332cfc7c36e2cd5643e679cacaa`); Intel macOS `15466932551` (`87c4e84a1c4468d90ace7d04fbe85486c38d2ef5d695e220d30f37245bf1430c`); Linux `15465768963` (`871ee67e7e7c875d0fc3640f86a3da22eae3fa3501a41879a4f73c34d23d54aa`). The archives and every platform-manifest file hash were read back and verified.

## Acceptance and limits

- [x] Main PR exact-head dependency audit and native packaging passed.
- [x] Exact-head PR #200 desktop `npm ci`, high-severity audit, and Linux/Windows/Intel macOS packaging passed.
- [x] Exact-head native installer setup/dashboard smoke passed on all three hosted platforms.
- [ ] Installed Windows exploit resistance and physical-machine security acceptance remain separate, unverified gates.

Windows and macOS installers are unsigned; Intel macOS is not notarized. A clean npm audit is dependency evidence, not a complete installed-Windows exploit test or release certification. The PR native publish job was skipped; stable v1.2.11 assets and tags remain unchanged.

## Rollback

Revert the manifest/lockfile changes together through the normal reviewed PR path. Reverting restores the known dependency finding. No application schema, data or authority migration is involved.
