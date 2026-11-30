# Mobile companions displayed as Knight computers

- Branch: `fix/mobile-companion-ui-20261130`.
- Examined source: `4dac6833d49be378442c2914b2e87059fc56c4bd`.
- Date: 2026-11-30 Pacific.
- Priority: P1 for confusing approval/revocation; P2 for incorrect identity display.
- Source tests: Windows x64, Node 24.22.3.
- Candidate tier: disposable component/HTTP integration, not installed acceptance.

## Actual hardware findings and current-source reproduction

The parent commissioning run used an isolated published v1.2.11 Linux native
canary and a Samsung A32 running Android13. Its owner screen put the paired phone
under **Paired Knights**, displayed computer health/task/load fields, offered
**Revoke Knight**, and displayed **No verified fingerprint recorded**. The phone's
registry state aged to DISCONNECTED although a subsequent authenticated status
request could still succeed. Owner-triggered revocation then caused the phone's
next status request to fail, as intended.

Reviewed local screenshots (kept private outside this repository):

| Artifact | Observation | SHA-256 |
| --- | --- | --- |
| `screen-1796047980312836900.jpg` | Phone shown as a disconnected Knight computer | `0614925e65742877a016ef4d17725b693cc31e2bf736ba519d7f2d7597ebe7bd` |
| `phone-1796048078744386900.png` | Session rejected after owner revocation | `2c78b739bf770755e1d858427a5de1ab662ce836a7f1494308ed215423d627e6` |

These observations establish the installed defect and existing revocation path.
They do not prove this candidate has been installed or retested on the phone.

### MOB-01: wrong device class and management path

First broken boundary: `frontend/src/pages/Nodes.jsx::fetchClusterState` filters
remote records by presence of `public_identity` and `fingerprint`, but does not
exclude mobile companions. Current
`backend/cluster/mobile_pairing.py::process_mobile_pairing` supplies both fields,
so new mobile records still pass that filter. Legacy mobile records without them
instead disappear from the owner's computer list entirely. This was reproduced
against current source, not inferred from an older screenshot alone.

Repair: partition mobile records by their recorded `mobile_gateway` role or
`public_identity.node_type === 'mobile'`. Keep them in an always-visible
**Phone and browser companions** section under Computers, separate from Knight
counts, worker health and pending Knight approvals. Reuse the existing
DevicePairing module and the existing owner API client. Approval/revocation use
only `/mobile/{device_id}/approve` and `/mobile/{device_id}/revoke`; no capability
grant is sent. Verify the returned device ID and status before claiming success.
Failed refresh disables changes, and revoked/rejected records cannot be approved
through this UI.

### MOB-02: actual fingerprint format rejected by the display

First broken boundary: `backend/cluster/identity.py::compute_fingerprint` records
the first16 SHA256 digest bytes as colon-separated hex pairs. Existing
`frontend/src/components/common/presentation.js::fingerprintLabel` accepts only
64 unseparated hex characters, so it suppresses valid existing identity records.

Repair: accept both the existing16-pair colon format and the existing64-hex
format for presentation. Reject arbitrary text, extra pairs and malformed values.
This does not change fingerprint generation, proof-of-possession verification,
trust roots, authorization or comparison rules. A formatted label is not new
cryptographic verification.

## State contract that remains unresolved

The registry exposes one `node_state` field, not separate durable approval and
phone-session liveness fields. DISCONNECTED therefore remains a recorded state;
the UI must not invent an approval result, send synthetic heartbeats or assert
that the phone is unavailable. For that state the owner view says **Approval not
reported separately** and **Live phone session not verified**. A successful phone
status response is described as an authenticated session-status result, distinct
from registry state. Core state policy is unchanged and remains a separate review.

## Exact files and effects

- `frontend/src/pages/Nodes.jsx`: partition records; retain legacy companions;
  show scoped management outside the Knight tabs; confirm action results.
- `frontend/src/components/DevicePairing.jsx`: reuse this module for the companion
  list and update the pairing approval guidance.
- `frontend/src/api.js`: owner client helpers for existing mobile endpoints.
- `frontend/src/components/common/presentation.js`: explicit device-class predicate
  and support for the authoritative existing fingerprint format.
- `frontend/src/pages/ConnectDevice.jsx`: point users to companion management and
  separate a successful session check from a disconnected registry state.
- `frontend/tests/mobileCompanions.test.js`: real Nodes component and API helpers
  with a disposable loopback HTTP server. Only hook state and unrelated visual
  children are controlled fixtures; no production service or phone is contacted.
- `frontend/tests/presentation.test.js`: backend-format regression and invalid
  format rejection.
- This failure record.

## Checklist and reproducible tests

- [x] Inspect current source and reproduce MOB-01: original4 component tests fail.
- [x] Reproduce MOB-02 before repair in both label and companion-card rendering.
- [x] Keep PENDING_APPROVAL, APPROVED, DISCONNECTED and REVOKED presentation distinct.
- [x] Keep legacy mobile records visible without inventing identity or health.
- [x] Exercise scoped approval and revocation with actual API helpers over HTTP.
- [x] Assert no Knight capability/grant fields are submitted.
- [x] Reject wrong-device operation confirmations.
- [x] Disable changes after stale/failed refresh.
- [x] Cancelled revocation confirmation sends no operation.
- [x] Focused component/presentation checks: 10 passed.
- [x] Frontend, mobile-client, native-mobile and desktop Node regression:106 passed.
- [ ] Independently review and publish the candidate branch.
- [ ] Build exact reviewed source and activate only through approved installation.
- [ ] Repeat pairing, approval, stale-state display and revocation on the Samsung.
- [ ] Review the separate approval/liveness state contract without weakening trust.

Run from the repository root with Node24 and pinned existing dependencies:

```text
node --test frontend/tests/mobileCompanions.test.js frontend/tests/presentation.test.js
node --test frontend/tests/*.test.js apps/mobile/mobile-client.test.js apps/mobile/native/tests/*.test.js desktop/*.test.js
git diff --check
```

Receipts under the owning workspace's `outputs/kingdom-full-app-20261130/`:

| Receipt | Result | SHA-256 |
| --- | --- | --- |
| `mobile-companions-red.log` | Original source: 0 passed,4 failed | `4c8379c1b1eae99b4761d57715c3c57357369cebe2f5eabba65277f74ce0d3c9` |
| `mobile-fingerprint-red-confirmed.log` | Before format repair:5 passed,2 failed | `803bf601d7b449f8119bb365b0d8e8d0dd0ce21104606815cfddb951617eba14` |
| `mobile-companions-focused-final.log` | 10 passed | `6e8743458c5a156c05289e04f2527f2b7d663a0e8a314d23a416fcb3da5d6815` |
| `mobile-companions-regression-final.log` | 106 passed | `4d1d7212b7a5aac0b89e1dadf3ead9906dcd862e8da2de39cc8c7809f46b3f41` |

## Browser compatibility observation

In the parent's actual phone campaign, Chrome124 rejected the required WebCrypto
Ed25519 operation with NotSupportedError. Firefox161 completed the pairing path.
The native companion required restart after changing the default browser before
it used the new selection. This is an observed browser compatibility/setup note,
not a new claim that all browsers or native versions have passed. Do not replace
the signature scheme, disable HTTPS or weaken proof of possession as a workaround.

## Risk, rollback and ownership

Risk: changed owner navigation and labels may require updated instructions. The
API helpers use existing authenticated owner requests. No backend route,
credential, authority, node-state transition, heartbeat or session expiry changed.
Revert this commit to restore prior source; no data migration or production data
rollback is required. Codex owns source/tests; the approved commissioning process
owns activation and actual hardware retests. The separate liveness contract stays
open even after these presentation tests pass.
