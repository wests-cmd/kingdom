# Desktop build dependency: Windows command injection in cross-spawn

Date: 2026-12-01. Stable base: `ed91e57dc1774df1bbf990e2f552243b94202d93`.
Branch: `fix/desktop-cross-spawn-20261201`.
Status: **SOURCE REMEDIATION CANDIDATE; exact-head CI pending**.
Priority: P0, build-time supply-chain security.

## Reproduction

The Linux native-release job for Kingdom PR #200 at source `90d2af0550a279470ad85735093064162545bc99` stopped at `npm audit --audit-level=high` with one critical `cross-spawn` finding. The lockfile resolved `cross-spawn@7.0.6` through existing `builder-util` and `@malept/cross-spawn-promise` dependencies.

The published advisories describe Windows command injection when untrusted arguments are routed through `cmd.exe` and a batch-file invocation is misclassified:
- https://github.com/advisories/GHSA-ghv9-86vm-4v8m
- https://github.com/advisories/GHSA-w3gc-668g-rf8f

## Minimal repair

- Add an npm `overrides` floor of `cross-spawn@^7.1.1` to the existing desktop package manifest.
- Lock the single shared transitive package to `7.1.1`, with the exact npm registry tarball URL and SHA-512 integrity.
- Upstream tag `moxystudio/node-cross-spawn@v7.1.1` confirms the package remains MIT-licensed and retains the existing `path-key`, `shebang-command` and `which` dependencies.
- Keep the application version at `1.2.11`; do not alter stable release tags or assets. No new runtime, dependency family, permissions, service or network path is introduced.

## Acceptance and limits

- [ ] Exact-head `npm ci` succeeds from the committed lockfile.
- [ ] Exact-head `npm audit --audit-level=high` reports no high/critical findings.
- [ ] Native Linux, Windows and Intel macOS packaging jobs complete against the same source SHA.
- [ ] Confirm no unrelated lockfile package changes and preserve the existing package integrity checks.
- [ ] Keep the fix separate from preview feature work until reviewed and merged through the normal PR path.

A clean npm audit is dependency evidence, not a complete Windows installed-app exploit test or release certification. The current CI failure was observed in Linux packaging; Windows is the affected runtime platform. No production installation, public release, model download or device access was performed.

## Rollback

Revert the two manifest/lockfile commits together through the normal reviewed PR process. The source-only change has no database migration; reverting restores the previous dependency resolution and also restores the known audit finding.
