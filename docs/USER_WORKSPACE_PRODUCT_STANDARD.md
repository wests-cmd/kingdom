# Kingdom product refinement standard and loop

**Purpose:** Keep improving Kingdom until the advertised user journeys work consistently for ordinary users and advanced operators. This is an engineering and product-quality standard, not an implementation-completion claim.

## Every refinement cycle

1. Re-query the repository, base branch, active PRs and exact-head check results. Treat remembered commit SHAs and old reports as historical only.
2. Read `AGENTS.md`, the continuous-completion directive, the evidence ledger and the user-workspace product documents.
3. Select one high-impact user journey with a concrete observed gap. Prefer a complete vertical slice over unrelated cosmetic edits.
4. Trace the real frontend route, API contract, runtime owner and persisted result before editing.
5. Reuse existing Kingdom services and presentation patterns. Do not create parallel task, model, device, automation or evidence authorities.
6. Implement on an isolated feature branch. Preserve existing data, route compatibility and the stable release line.
7. Add or update focused tests for the actual behavior and its empty/error/stale/reconnect states.
8. Run relevant frontend, backend, desktop/mobile or documentation checks available for that slice. Record exact command, commit, environment, expected and actual result.
9. Review the journey from a beginner's perspective and an advanced operator's perspective. Check responsive layout, keyboard navigation, accessible names, status clarity and recovery.
10. Update the evidence ledger only when new evidence exists. Report unverified behavior as planned, blocked or not tested.
11. Open or update a reviewable PR with scope, screenshots where appropriate, test evidence, limitations and next step. Do not merge, publish or retag without separate authorization and passing required gates.

## Product quality bar

- Plain-language primary navigation and one obvious next action per screen.
- No invented tasks, agents, devices, models, costs, resource readings or successful outcomes.
- All live values identify their source and last-update time; stale and unknown are first-class states.
- Same task identity and result history across supported clients.
- Responsive layout and basic keyboard/screen-reader usability.
- Clear empty, loading, approval-needed, offline, retrying, failed and completed states.
- Local compute and paid provider usage are accounted for separately.
- Standard, Power and Admin views vary information density, not decision authority.
- A screenshot or mockup is design evidence only; a frontend build is build evidence only.

## Scope limits

This loop is for product UX, general application engineering, documented API/runtime integration, tests, reliability and performance work. Do not perform security-focused code review, vulnerability discovery, security remediation, security configuration changes or incident response. Do not modify identity/trust policy, transport security, credential handling or dependency-audit policy. When a task is inseparable from those areas, record the handoff and move to an independent product task.

Do not sanitize or publish the uploaded app source archive as part of this product-design change. This branch contains only generic product documentation; no claim is made that the original archive has been scrubbed.
