# Stable desktop updater TLS and redirect boundary

Date: 2026-12-02  
Scope: stable Windows desktop updater only  
Status: source candidate; exact-head CI and independent review pending

## Finding

The stable `desktop/updates.js` path used Node's default `https.get` agent and process-wide trust configuration. It also allowed any port on an allowlisted host and did not catch malformed redirect URL parsing. A redirect to an allowed hostname on a non-443 port, or ambient TLS settings, could therefore weaken the updater's intended transport boundary.

## Change

- Use a private `https.Agent` built only from Node's bundled `tls.rootCertificates`.
- Require certificate validation and TLS 1.2 or newer on the agent and each request.
- Do not use `https.globalAgent`, ambient proxy agents, or extra CA roots.
- Require HTTPS, the existing GitHub host allowlist, port 443, no URL credentials, and no fragments for every initial and redirected request.
- Bound redirect depth and convert missing or malformed redirect locations into ordinary fail-closed errors.
- Keep the existing checksum and size validation unchanged.
- Keep the trust object private; only the bounded request helper is exported for direct transport regression tests.

## Source and tests

- Main base: `0b4225fcbcd1df9f6c4c77e6d6451c9799e304a3`
- Implementation commit: `eb0d046941fd194ce2c47188dbf0b69cb662b216`
- Transport regression commit: `899190a95796e0b0c686c147e5ffaa55dc7c6af8`
- Tests cover the private agent/root configuration, explicit certificate verification and TLS version, unsafe initial URLs, malformed redirects, missing redirect locations, untrusted hosts, non-443 ports, and redirect-depth limits. The fixture does not mutate Node's process-wide TLS verification override.
- The existing CI command `node --test frontend/tests/*.test.js apps/mobile/mobile-client.test.js desktop/*.test.js` includes the new test file.

## Evidence limits

The fake-transport tests and exact-head CI must pass before this is accepted. No live GitHub request, physical Windows machine, installed updater, real TLS interception attempt, or update/rollback was exercised in this editing run. The explicit bundled-root policy intentionally does not support arbitrary private CA or proxy interception. This does not certify installed updater security or issue #172.

No installer was downloaded, no model was loaded, no credential was used, and no stable tag, release, asset, version or running service was changed. The v1.3 preview already contains the corresponding updater hardening; this branch forward-ports the stable-main implementation only.
