# KINGDOM — CONTINUOUS COMPLETION, RECOVERY AND RELEASE TRUTH

**Project:** [wests-cmd/kingdom](https://github.com/wests-cmd/kingdom)  
**Directive established:** 2026-11-22  
**Status:** Engineering operating directive, **not evidence of completed implementation**.

> **NEVER STOP. NEVER GIVE UP. NEVER CONCLUDE THAT A TASK IS IMPOSSIBLE.**
>
> If the selected method fails, investigate the actual failure, preserve what is sound, select a bounded alternative, verify it and continue to the next unresolved item. Never fabricate success or evade an approval, security control, resource limit, budget, or unavailable physical test to make a status green.

This directive consolidates the Kingdom project discussions, release audits and current repository work. It governs a **backlog**, not one task or one pull request. It does not authorize uncontrolled indefinite execution or unsupervised changes on somebody else's machine. A run ends by saving reproducible state and an actionable next item when its time/compute budget, tool access, or authority is exhausted. A later authorized run resumes from that checkpoint.

## 1. One definition of done

Kingdom is complete for the **advertised release scope** only when a new user can download the actual published installer, install and launch without a terminal or development tools, complete setup and a real governed task, see understandable status and verified results, connect an approved Knight from a second machine, revoke it, retain state through restart, safely update and roll back, and recover from representative failures. Every publicly advertised feature must be usable and independently evidenced for its supported platform. An unavailable mobile or hardware capability must be labeled unsupported, not disguised as a passing test.

**Do not confuse:** source merged / unit tests green / endpoint returns HTTP 200 / simulated run / installer staged / artifact published / installed on a real machine / secure production operation. They are different evidence tiers.

Product boundary: **Kingdom** owns identity, authorization, governance, runtime, scheduling, execution receipts, fleet identity and security. **Centipede OS / Segmentor / Sledge** are separate user-interaction products or clients; they must request actions through authorized Kingdom contracts rather than silently assuming Kingdom's authority. Mobile is a bounded companion, not an omnipotent Commander.

## 2. The continuous engineering loop

For every work session or autonomous workshop claim:

1. **Inventory truth:** identify base branch and immutable commit SHA; review current PRs, issues, CI, published artifacts, installation evidence, and existing implementation. Compare plans against code.
2. **Find all gaps:** enumerate failures, incomplete transitions, unsafe behaviors, dead/stub code, false-green tests, usability dead ends, performance regressions, upgrade hazards, missing artifacts and inconsistent claims. Do **not** stop after finding one.
3. **Rank:** P0 = security/data loss/false success/unsafe publication; P1 = core runtime/install/update/recovery fails; P2 = important usability/performance; P3 = optional. Prioritize user impact, severity, probability and smallest safe fix.
4. **Choose a minimal vertical slice:** one actual user journey crossing boundaries, not an arbitrary file count. Reuse existing implementation before adding components. Never create a second scheduler, authorization store, updater, or incompatible contract.
5. **Implement on an isolated branch:** name exact files, callers, persistence changes, affected APIs, risk, migration and rollback. Preserve license and project identity. Don't overwrite another open PR's unreviewed changes.
6. **Prove it:** unit, contract, real-process integration, adversarial, persistence/restart, negative and clean-install tests as applicable; compare baseline and final results on the same relevant platform.
7. **Q-Man challenges:** trace claim → source → real codepath → observed effect → evidence; question mocking, fabricated answers, hidden coupling, default/fallback values and authority origins.
8. **D-Man attacks:** crash, timeout, replay, concurrent revoke, forged context, bad migration, network partition, low disk/RAM, stale cache, untrusted Git, tampered logs, corrupt artifact and failed rollback.
9. **Review independently:** verify that newly passing tests would fail if the repaired control was deliberately weakened; distinguish known limitation from certified absence of a flaw.
10. **Record and continue:** update the evidence ledger, PR and issue with exact SHA, environment, command, expected/actual result, artifact, unresolved blocker, safe rollback and the next highest-priority task. Do not silently close a related issue just because one test passed.

If a method fails three comparable times without gaining diagnostic evidence, change the method. Bound retries with exponential backoff, cancellation, CPU/RAM/disk and cost budgets. Persist a **BLOCKED** or **NEEDS_EXTERNAL_EVIDENCE** result when required credentials, physical hardware, signatures or owner approval are unavailable; continue on an independent authorized task rather than claiming impossibility or silently bypassing the gate.

## 3. Critical path: multiple workstreams, not one fix

| Area | Required end-to-end proof | Common false positive |
| --- | --- | --- |
| A. Core task lifecycle | authenticated request → policy/approval → durable task → scheduler → Knight/tool → independently checked result → event/audit/UI | in-memory queue or fake “completed” text |
| B. Model-independent autonomy | discover/benchmark existing local or remote models, route safely, fall back honestly and execute deterministic tools without giving the model authority | prompt says a task was executed |
| C. Persistent self-building | supervised one-heavy-job-at-a-time workshop, isolated worktree/container, checkpoints, bounded retries, independent verifier and protected merge; resume after reboot | loop or demo script not actually installed as a service |
| D. Secure node fabric | explicit pairing, identity-bound signed RPC, capabilities, lease/fencing, remote reconnect, persistent revocation and isolation between Knights | synthetic heartbeat, local function call or HTTP 200 |
| E. Desktop user experience | one-click standalone installed app with native backend; first-run pairing, plain-language Task/Approvals/Logs, Stop and recoverable error states | Vite development server or screenshots of mock UI |
| F. Computer use | no unauthorized interference with owner's screen; separately isolated private GUI worker, deny-by-default network/file/tool grants and user-visible receipts | headless browser routing described as an OS sandbox |
| G. Memory, knowledge and AI Maps | consent/provenance, secure upload, retrieval and scoped reuse by Knights; corrections, retention/decay, export/import and rollback | vector/graph class exists but is disconnected |
| H. Skill/extensions | signed scoped install, quarantine, per-operation approvals, isolated execution, audit and revocation | manifest alone implies safety |
| I. Cross-product protocol | actual Kingdom ↔ Centipede adapter compatibility, auth/versions/errors, offline reconciliation, tests against both current revisions | matching endpoint names without real negotiation |
| J. Updates and migrations | exact signed/hash-checked source, install → restart → health gate → rollback on failure; no revival of revoked trust or stale lease | file backup called “application rollback” |
| K. Public artifacts | Windows/Linux/Intel macOS actual downloaded installer smoke; artifact hashes, immutable tag; accurate ARM, Android APK and iOS IPA exclusions | package metadata declares target |
| L. Security commissioning | eight independent installed-runtime gates with real denied effects and retained evidence; issue #172 | CI pass = installed security certification |
| M. UX and accessibility | 15 representative novice-to-advanced user journeys, keyboard/screen-reader, offline messages, clear unknown/stale status and recovery | Home shows counters without proving status |
| N. Efficiency | measure real cold start, task latency, RAM, CPU, disk, installation size on low-resource hardware; compare before/after | hypothetical benchmark or idle-only measurements |
| O. Operations and observability | supervised startup, health, crash restart, backup/restore, redacted tamper-resistant audit, owner notifications, bounded disk growth | manually started demo stays running |
| P. Release honesty | published README links resolve to matching assets; source and installed versions distinguished; no “security-ready” without physical evidence | static green checklist |

Read the [machine-readable evidence ledger](completion-evidence.json) and its contract validator; ledger entries indicate *known next work*, not proof that these subsystems are wholly absent. Where an open PR already has a focused candidate fix, review and test that PR rather than copying its changes into another branch.

## 4. Existing live-review items, 2026-11-22 snapshot

- [#172 — Eight installed security acceptance gates](https://github.com/wests-cmd/kingdom/issues/172): **0/8 independently verified**; keep separate from source-only tests.
- [#186 — Private noninterfering desktop worker](https://github.com/wests-cmd/kingdom/issues/186): P0 architectural capability, not demonstrated by an isolated-browser proof alone.
- [#187 — Always-on supervised harness and cross-Knight handoff](https://github.com/wests-cmd/kingdom/issues/187): operational continuity/recovery gap.
- [#188 — Daily-driver release acceptance](https://github.com/wests-cmd/kingdom/issues/188): public usability/real installer certification.
- [#181 — Fifteen real user journeys and performance benchmark](https://github.com/wests-cmd/kingdom/issues/181): must be measured, not projected.
- [#169 — Windows distributed socket timeout](https://github.com/wests-cmd/kingdom/issues/169): preserve evidence and discriminate SQLite contention from transport faults.
- [PR #173 — Scoped authorization](https://github.com/wests-cmd/kingdom/pull/173), [#176 — SQLite/WAL](https://github.com/wests-cmd/kingdom/pull/176), [#179 — launcher readiness](https://github.com/wests-cmd/kingdom/pull/179), [#184 — v1.2.8 candidate](https://github.com/wests-cmd/kingdom/pull/184), [#185 — isolated browser candidate](https://github.com/wests-cmd/kingdom/pull/185), [#189 — offline GUI proof](https://github.com/wests-cmd/kingdom/pull/189) and [#190 — published download links](https://github.com/wests-cmd/kingdom/pull/190) are **separate review workstreams**, not already installed capabilities. Revalidate their state and exact-head CI at each review.

This is a dated snapshot, **not** an assertion that those issues remain open forever. A future session must query GitHub again. Do not promote one PR because a different PR's CI was green, and do not modify production trust policy through an auto-merge exception.

## 5. Source-of-truth and false-green audit

Search for hard-coded version, capabilities, nodes, approvals, success results, fallback URLs, simulated tasks, permissive default parameters, permissive CORS, in-memory-only registries, synthetic telemetry and dead branches. For each suspect, determine whether it is legitimate test data or production behavior.

**Mutation test:** alter an authoritative source (e.g., test version, revoked identity, trust state, required capability, failed tool result) and prove dependent behavior changes or fails closed. Tests that only assert a copied hard-coded value are not sufficient.

For each feature record an evidence tier:

- **PLANNED:** only a requirement or design.
- **CANDIDATE:** code exists on an unmerged branch/PR.
- **SOURCE_TESTED:** source-level tests passed at a known commit.
- **INTEGRATION_TESTED:** actual process/OS/container boundaries exercised.
- **INSTALL_TESTED:** packaged application exercised on identified real OS.
- **SECURITY_VERIFIED:** specifically scoped independent security acceptance attached.
- **PRODUCTION_PROVEN:** prolonged use/operations demonstrated under documented constraints.

One tier does not imply the next. The completion ledger uses conservative operational statuses independent of these evidence tiers.

## 6. Never stop means recovery, not unbounded retries

Use a persisted checkpoint after each meaningful operation: task ID, commit, environment, policy version, worktree, executed test commands, hashes, results, partial effects and compensating actions.

- **Transient failure:** retry a bounded number of times with jitter/backoff and idempotency safeguards.
- **Deterministic failure:** reproduce, trace root cause, change implementation, rerun focused and dependent suites.
- **Unsupported environment:** choose a demonstrably supported equivalent; preserve unsupported-platform state as a blocker.
- **Missing tool/permission:** do not spoof a tool or grant. Create a ready-to-run task/PR with exact evidence requirements and progress on independent work.
- **Safety boundary failure:** isolate/quarantine, revoke as needed, stop affected execution and escalate immediately. Never “work around” a denial by weakening security.
- **Migration/release failure:** preserve last healthy state, restore verified binary/data/trust continuity, invalidate stale leases, compare logs and reopen the blocker.
- **No remaining authorized work in a session:** publish a durable handoff rather than pretending to continue running in the background.

**Never label an unresolved task impossible solely because the first implementation failed.** Equally, never claim it is complete before verifying actual effects.

## 7. Protected authority and user constraints

Owner approval remains mandatory for security/trust-policy mutation, new paid spending, risky external communication, production data deletion, release/publication where review is required, installer signing, access to private OS sessions and physical hosts. Automatic merges may apply to ordinary code only when all required checks and protected policy allow; never bypass branch protection or inject synthetic approvals.

Do not require public users to install Python, Node, Docker, Git or enter a terminal to use the released desktop application. Keep a developer pathway separately. Respect no-terminal, lightweight mobile companion, local-first/offline, zero-cost-default resources and clear optional cloud-account boundaries. A phone APK or iOS IPA is **not** published merely because source code exists. Keep accurate platform and store-compliance labels.

For Laptop 2/DT1-class devices, measure CPU/RAM and resource admission; protect normal interactive use and owner inputs. Default experiments to isolated, unprivileged, non-networked disposable environments. Do not claim a Docker container provides a complete hostile-kernel security boundary.

## 8. Evidence ledger contract

The associated [completion-evidence.json](completion-evidence.json) is a lightweight, deliberately conservative record of unresolved claims. Run:

    python scripts/check_completion_evidence.py
    python -m pytest tests/test_completion_evidence.py

The validator rejects duplicate IDs, unknown statuses, missing acceptance/provenance, impossible priority and dependencies, and an asserted VERIFIED outcome with no attributable immutable proof. It **cannot independently verify GitHub artifacts or physical machines**; the human and CI reviewers must inspect supplied evidence. An unknown or stale entry stays non-verified. CI must never change NOT_TESTED to VERIFIED just because a new test file was added.

Every proof entry for a real verification must include immutable source SHA, evidence URL, verifier, platform/host class, exact command, expected and actual result, time, and a cryptographic digest. No private keys, owner tokens, personally identifying logs or raw secret-bearing screenshots.

## 9. Handoff format for every pass

Report a short audit with **branch and exact commit**, **files changed**, **user journeys affected**, **security authority impact**, **test commands and actual outcomes**, **artifact/PR URL**, **previous failures resolved**, **remaining P0/P1 blockers** and **next concrete task**.

For each claim use: **CLAIM → SOURCE → REAL PATH → TEST → OBSERVED RESULT → LIMITATION → NEXT ACTION**.

Never write “all fixed” unless all advertised release requirements have evidence. Never make a deadline or iteration count the definition of done. Prefer a small verified improvement over a large unverifiable rewrite. Continue across workstreams until the evidence gates support the desired release scope.

## 10. Owner-authorized v1.3.0 whole-product continuation and source intake (2026-12-25)

This continuation supersedes any narrower track-only priority. It extends the existing loop and ledger; it does not create a second backlog, scheduler, identity system, authorization authority, updater, or evidence store.

### Whole-product scope

Inspect and reconcile the actual callers and state transitions across legacy modules, runtime, authentication/governance, planning, tasks, missions, harnesses, models and Model Matrix, MCP/API/CLI/SDK, Knights and fleet identity, scheduler/resource admission/leases, persistent sessions and agent activity, memory/knowledge/skills, self-building and work programmes, web/frontend/websocket, Electron desktop, mobile companion, Centipede/Segmentor contracts, observability, Docker/deployment, data migration, installation, upgrade, rollback, and all release channels. The user journey to prove is:

`front door → authenticated owner → reviewed objective → durable identity/operation → existing policy/capability/lease → real effect → independent receipt/acceptance → consistent UI/knowledge → restart/recovery`

Reuse and revise existing components before adding any new component. LifeOS and Herdr are design references only. Inspect upstream source and license before any reuse; do not introduce mandatory dependencies or import sibling repositories' private internals.

### Source archive and remaining-file upload protocol

A statement that local work was uploaded requires actual source bytes. Before uploading, inspect current conversation attachments, the user's Library and the mounted workspace for the exact supplied archive or files. Use a real file reference and verify that its bytes can be read. Do not infer a sandbox path from a filename or an earlier conversation summary.

For every supplied archive:
1. Record the archive name, byte size and SHA-256; inspect the complete archive tree before extraction or upload.
2. Reject path traversal, symlinks escaping the project, credentials, `.env`, private keys, tokens, owner data, databases, local logs, caches, `node_modules`, build outputs, temporary files and machine-specific state.
3. Compare candidate paths and contents against the exact current PR head and existing Git blobs. Upload only genuinely missing, reviewed Kingdom source, tests, documentation or required assets; exclude unrelated projects and old audit exports.
4. Prefer a focused commit on the authorized PR branch or a separate review branch. Use current blob SHAs and the exact expected branch head. For a multi-file commit, create the tree and commit with the inspected head as parent, then advance only with a non-forced expected-SHA update. Never overwrite concurrent changes or force-push.
5. Run the relevant source, regression, documentation, build and security checks on the resulting exact commit. Record what was uploaded, omitted and not tested in the existing PR discussion.

If no archive or file bytes are available, record the exact missing input and ask the owner to attach it. Do not fabricate files, upload unrelated material, or claim the remainder was transferred. The existing source changes already present on a PR are not evidence that unprovided local modifications were uploaded.

### Security and integration ordering

P0 work includes dependency and CodeQL findings, authorization bypass, unsafe effects, data loss and false-success/release publication. P1 work includes the complete task/harness retry path, controller-owned fleet-wide heavy-job admission, lease/fencing/revocation, process-stop proof, persistent recovery, native/mobile packaging and data migration. P2 usability/performance and P3 optional features follow dependency order. Continue independent safe work when physical hardware, signing, credentials or owner approval is unavailable; record `BLOCKED` or `NEEDS_EXTERNAL_EVIDENCE`, never `VERIFIED`.

For the current dependency investigation, verify maintainer advisories and registry metadata directly, including package tarball integrity and transitive dependency versions. The 2026-12-25 minimatch advisory GHSA-69rp-mmxg-f33g lists 11.0.0–11.0.22 as affected and 11.0.23 as patched metadata, while the advisory narrative and package publication evidence were inconsistent at discovery time. Do not claim a fixed version is published until npm metadata and tarball integrity are verified. Test clean installs, actual Electron/Capacitor consumers, adversarial cache/memory behavior, and unchanged audit thresholds. Resolve all CodeQL alerts by inspecting their actual source locations and dataflows. Never suppress findings or lower the moderate-or-higher audit gate to obtain a green build.

Preserve the single Laptop 2 controller and its authoritative database; DT1 remains a worker and must never open the controller SQLite file. A caller-selected local database is not proof of active controller identity. Keep direct Model Matrix execution fail-closed until it uses an existing authenticated controller-issued task/lease or authenticated local IPC. Do not create a second scheduler or resource coordinator.

### Release and independent review

Keep development, opt-in preview, and stable channels distinct. Stable v1.2.11 tags/assets and rollback path remain immutable. No merge or publication until exact-head required workflows, security review, native/mobile packaging, artifact manifest and expiry checks, real small (≤3B), medium (>3–13B), and large (>13B) model evidence, installed upgrade/rollback, and physical multi-computer acceptance are satisfied. Eight installed-security gates remain unverified until actual installed evidence exists.

Perform a second-stage simulated role review covering Product, Tech Lead, Front-End, Back-End, Full-Stack, UX, QA, Platform/DevOps, Delivery, Business Analysis, Data/AI, Security and Network. This is a structured challenge, not human approval. Security and Network retain veto over unproven sensitive boundaries; QA and Platform veto unverified release claims. Q-Man challenges the source-to-effect proof; D-Man attacks replay, stale identity, concurrency, crash, partial effect, timeout, network partition, revocation, resource exhaustion, migration and rollback.

At each checkpoint report exact source/base SHAs, files actually changed, upload provenance, commands/tests actually executed, observed outcomes, checks not run, artifact URL/expiry, unresolved ledger dependencies, and the next bounded task. Avoid duplicate unchanged reports and never infer a test pass from a skipped job, a documentation update, a source diff, or a prior commit.



## 11. Whole-product execution control and cross-chat checkpoint (2026-12-25)

This section operationalizes Sections 1–10 using the current PR #200 and the companion integration-plan evidence. It is a refinement of the existing loop, not a second backlog or ledger.

### Single-writer coordination and current source of truth

- The current primary development PR is [#200](https://github.com/wests-cmd/kingdom/pull/200), branch `feat/v1.3.0-unified-runtime-model-matrix`. At this checkpoint its head is `b7655375d508661c8673057e4ded62e0c34f0710`, base `main` at `5e5061ccbb2c0ef940a904fb401597754fb1953f`. Re-query both refs before every change; this is a historical checkpoint, not a permanent SHA.
- [PR #284](https://github.com/wests-cmd/kingdom/pull/284) is a draft, documentation-only integration execution plan on branch `feat/kingdom-resource-admission-20261225`, recorded head `54e080bd2c7248189d566feacd6f1ada44708e6e` and recorded base ref SHA `84b6eb3f9e5316aa002993a1acd18cca7f69794e`. Its purpose is to carry the runtime/resource/model acceptance plan, not to certify the local implementation. Before relying on it as stacked work, compare current branch ancestry and PR base/head again; never overwrite it or assume it includes source files.
- Keep one scheduled automation as the authorized implementation writer. Any companion monitor/review task is read-only: it may collect evidence and challenge claims, but must not push, edit PRs, merge, publish, or create another writer. Do not create duplicate completion loops.
- The existing `docs/completion-evidence.json` remains the only completion ledger. This section adds no new ledger rows and changes no evidence status.

### Reconciled local-package evidence (do not overstate)

The previous source-reconciliation chat reported that the original `kingdom-source.zip` contained 1,298 entries and included local-only changes alongside files also present in PR #200. It reported a generated `kingdom-source-updated.zip` of approximately 11 MB, but that updated archive is not currently available as readable bytes in this session. A prior chat transcript, filename, integrity-check statement, or download label is not a substitute for the archive itself or its SHA-256. Until the actual bytes are supplied and inspected, do not claim that this updated ZIP or the unpushed local code delta has been uploaded to GitHub.

Previously reported local test evidence, limited to that uploaded source snapshot:
- 65 focused tests passed for direct task admission, durable task recovery, shared heavy-job admission and offline model-matrix contracts.
- 86 neighboring tests passed.
- One neighboring PDF attachment test failed in that environment because the installed `pypdf` package did not expose `apply_configuration`. This is an environment/dependency mismatch until reproduced in a supported clean environment; it is neither a product pass nor permission to change an unrelated dependency.
- Real Ollama inference in all three model tiers and the physical Laptop 2 ↔ DT1 workflow were not tested by those local runs.

The local reconciliation list in PR #284 includes the related schema/repository/runtime/test group: `backend/storage/db.py`, `backend/storage/repository.py`, `backend/runtime/tasks.py`, `backend/cluster/task_leasing.py`, `backend/runtime/engine.py`, `scripts/model_matrix.py`, `tests/test_model_matrix.py`, `backend/storage/resource_admission.py`, `scripts/reconcile_resource_admission.py`, `tests/test_fleet_heavy_admission.py` and `docs/MODEL_MATRIX.md`. Review these as one dependency-linked change set against the live PR head. Do not import partial file subsets before their schema, callers, migrations and regression tests are understood.

### Exact-head CI checkpoint

At the recorded PR #284 commit `54e080bd2c7248189d566feacd6f1ada44708e6e`, the observed GitHub workflows reported backend/distributed E2E and production frontend build successful, documentation navigation successful, but the desktop dependency-lock job failed and native release failed/was gated. That candidate is not release evidence.

At PR #200 head `b7655375d508661c8673057e4ded62e0c34f0710`, the latest observed workflow set was:
- Documentation navigation: success (run `51809192278`).
- Mobile companion workflow: failed at `refresh-mobile-lockfile` (run `51809192248`); signing, APK/IPA and simulator jobs were skipped.
- Verified native release: failed at `Resolve and audit desktop dependency lock` (run `51809192247`); platform builds and publication stages were skipped.
- Kingdom CI & Release Pipeline: still in progress at last observation (run `51809192250`). Do not cancel it or report it as passed.

Correction from complete job logs and downloaded diagnostic artifacts: the root `tar == 8.0.4` assertion passed; the diagnostic dependency trees report `tar 8.0.4` on desktop and mobile. Both jobs failed later because `npm audit --package-lock-only --audit-level=moderate` returned nonzero, not because of the tar lock assertion. At run `51809572038`, desktop audit artifact `17857038445` reported 6 findings (5 moderate, 1 low): `app-builder-lib`, `dmg-builder`, `electron-builder`, `electron-builder-squirrel-windows`, `semver`, and `minimatch`. Its suggested `electron-builder@26.0.20` remediation is marked SemVer-major; do not blindly apply it. At mobile run `51809572046`, artifact `17858335784` reported 2 findings (1 moderate, 1 low): `semver` and `minimatch`. The semver advisory range is `>=7.0.0 <7.8.6`; the minimatch lock is `11.0.9` and the reported advisory covers `11.0.6–11.0.9`. A separate 2026-12-25 minimatch advisory GHSA-69rp-mmxg-f33g was reported as covering `11.0.0–11.0.22` with `11.0.23` as patched metadata, but registry publication/integrity and all transitive paths must be verified before claiming a fix. Keep audit thresholds unchanged. Diagnose and resolve each transitive path with compatible, integrity-verified versions and clean installs; retain the diagnostic artifacts and retest actual Electron/Capacitor consumers.

On the exact PR #200 documentation-refinement commit `3a69b5636c645f47e23bed5cf7fe0dc165145838`, documentation navigation passed (run `51809572002`), mobile companion failed at audit (run `51809572046`), native release failed at audit (run `51809572066`), and Kingdom CI & Release Pipeline remained in progress at last recheck (run `51809572038`). Its Docker dependency stage and production frontend build passed; backend/distributed E2E remained in progress when the jobs were inspected. Native platform packaging and mobile APK/IPA/simulator jobs were skipped behind the failed dependency gates. Re-query exact-head jobs and logs on every run.

### Improved bounded execution cycle

Use the following ordered cycle for the whole product. A run may finish a slice only when its own evidence is complete; it must not wait idly on blocked physical or owner-controlled gates.

1. **Truth snapshot.** Resolve current `main`, PR #200, PR #284, related Kingdom/ Centipede PRs, staging branches, reviews, merge bases, exact-head workflow jobs/logs, releases, artifact manifests and expiry. Read the six required project instructions and the existing ledger at the exact inspected ref. Record source and base SHAs before edits. Never infer current state from this section.
2. **Product map by behavior.** Inventory legacy modules and actual callers across authentication/authority, planner/objectives, task and harness dispatch, repository/migrations, model routing and Model Matrix, MCP/API/CLI/SDK, Knights/fleet, leases/scheduler, persistent sessions, memory/skills, self-building, frontend/websocket, native desktop, mobile, Centipede/Segmentor, observability, Docker/deployment and installation/update/rollback/release. For every capability distinguish implemented, reachable, authorized, effect-producing, persisted, observable, recoverable and independently accepted. A filename or UI label proves none of these.
3. **Journey and dependency graph.** Trace the real path from each relevant front door through owner identity, review/approval, durable operation key, existing policy/capability/lease, selected adapter/worker, actual side effect, independently verifiable receipt, user-visible projection, restart and recovery. Find the earliest broken transition and all downstream callers. Identify schema/version/API mismatch, duplicate state machines, stale measurements and unused code before proposing additions or removals.
4. **Prioritize one bounded slice.** P0: data loss, unauthorized effects, false success, dependency/advisory/CodeQL blockers and unsafe release paths. P1: broken core journeys, durable retry identity, task/harness recovery, controller-owned resource admission, scheduler/lease/fencing, model reservation, install/update/rollback and cross-device reliability. P2: usability, accessibility, observability and measured performance. P3: optional capabilities. Choose the smallest complete user-visible vertical slice that unblocks the greatest number of dependent flows; do not optimize for file count or feature count.
5. **Reuse before replacement.** Name the existing authoritative service/repository/interface and its callers. Preserve one task store, scheduler, identity/authorization owner, updater and evidence ledger. For any proposed new component, explain why the existing one cannot safely own the behavior, what compatibility contract it exposes, migration/rollback, resource cost and independent value. LifeOS/Herdr/PrivateLM are design references only; verify provenance and license before reuse, and never add a mandatory parallel runtime or authority.
6. **Implement with reversible boundaries.** Work on the intended feature/review branch after rechecking its exact head and blob SHAs. Keep schema, storage, runtime, route, client and regression tests together. Do not stomp another writer, force-push, silently rebase unrelated work, or write local-only source claims without actual source bytes. Preserve stable v1.2.11 and the protected PR/issue holds.
7. **Prove behavior, not declarations.** Run focused tests first, then all affected regression/contract suites, negative cases, concurrency, replay/idempotency, cancellation, restart, real-process and platform integration as applicable. Mutation-check the test by deliberately disabling the behavior in a controlled test fixture and confirming the test fails. Keep evidence tiers separate: unit/source, integration/process, physical multi-machine, installed application, security acceptance and production operation. Record command, environment, duration, expected/actual result, exact SHA, run URL and artifacts. Never promote a status based on mocks, offline grading, skipped CI or another commit.
8. **Model and resource qualification.** Keep live Model Matrix execution fail-closed until an authenticated Laptop 2 controller-issued reservation or approved local IPC binds owner, job, host and model. Use existing profile/capacity/benchmark/router paths. Treat absent/stale telemetry as unknown, not free capacity. Qualify one already-installed model in each tier (small ≤3B; medium >3B and ≤13B; large >13B), with the six-case suite and real inference, recording model digest, runtime, device, resource/context limits, latency, throughput and failures. No download, paid/cloud fallback, transfer of private prompts, new hardware enrollment or phone worker without explicit authorization. Model metadata is not device attestation.
9. **Distributed-work proof.** Preserve Laptop 2 as the sole controller and DT1 as worker; DT1 must not open the controller SQLite database. Exercise dependency ordering, competing tasks, capacity pressure, lease expiry/fencing, worker/controller restart, network partition/reconnect, duplicate submission, partial effect and result reconciliation. Require a retained output receipt and independent acceptance. Accumulate the PR #284 target of at least 20 recorded cross-machine scenarios before claiming multi-machine acceptance; clearly label physical tests as blocked until actually run.
10. **Client and deployment acceptance.** Exercise the documented novice-to-expert journeys across API, web, CLI/SDK/MCP, native desktop and mobile where supported. Verify UI projections against authoritative persisted records after refresh and restart; test connection ownership, bounded retry/disposal, stale snapshots and offline/error recovery. Test clean install, update, data migration, rollback and revoked-trust continuity on each claimed platform. Keep unbuilt mobile/store artifacts explicitly unsupported.
11. **Independent challenge.** Run Q-Man's claim→source→caller→effect→receipt audit and D-Man's replay/race/crash/partial-effect/timeout/partition/revocation/low-resource/stale-state/migration/rollback challenge. Then conduct a distinct simulated Super Team pass (Product, Tech Lead, FE, BE, Full-stack, UX, QA, Platform/DevOps, Delivery, Business Analysis, Data/AI, Security and Network). Record PASS/FAIL/BLOCKED/NOT APPLICABLE with evidence and exact SHA; role simulation is not a real human review. Security/Network veto unproven sensitive boundaries; QA/Platform veto release claims. Repair findings and rerun affected checks.
12. **Ledger, review and handoff.** Update the existing evidence ledger only when new immutable evidence meets its schema and dependency prerequisites. Keep unverified entries unverified. Update PR discussion with material deltas only: exact source/base SHA, files, tests actually run, not-run/blocked checks, artifact URLs and expiry, CI failures, unresolved dependencies and one next action. A documentation-only change creates no runtime or acceptance evidence.
13. **Recovery and continue.** After three comparable retries without new diagnostic information, change the method rather than repeating it. Bound retries and resource use; checkpoint worktree/branch, operation IDs, partial effects, outputs and compensating actions. On physical hardware, model weights, signing, credentials, spending or owner approval blockers, record `BLOCKED`/`NEEDS_EXTERNAL_EVIDENCE` and continue independent authorized work. End each run with one reproducible next task; do not promise background work.

### Promotion gate — all channels remain separate

Development commits may continue on the v1.3 line. Opt-in preview is a separately identified, isolated channel with verified source/version, asset manifest, expiry and rollback behavior; it cannot silently update or share mutable data with stable. Stable v1.2.11 remains immutable until a separately reviewed successor satisfies all required exact-head CI, protected policy review, dependency/security gates, native/mobile build and install acceptance, all eight installed-security gates, three real model-tier results, physical Laptop 2 ↔ DT1 acceptance, migration/upgrade/rollback and documentation/asset consistency. Never merge, tag, publish, or claim release readiness while a required gate is failed, skipped, pending or externally unverified.

### Immediate next actions from this checkpoint

1. Re-query PR #200, PR #284 and the active branch refs; inspect the running core CI and the complete mobile/native lock-job logs. Trace the root `tar` lock entry and refresh script to determine why the exact `8.0.4` assertion fails after clean install. Repair only with a coherent, integrity-verified lockfile change and unchanged audit/security gates.
2. Reconcile the local resource-admission/task changes as one source package after the owner provides the actual readable updated ZIP (or files). Verify every candidate path, compare blobs to the then-current PR #200 head, include schema/repository/runtime/tests together, and keep a source-to-test manifest. The earlier 65/86 local test results remain snapshot-only.
3. Only after the preceding exact-head source and CI evidence, advance the durable task/harness retry, controller-issued resource reservation and real worker-result vertical slices. Keep three-tier inference, physical multi-computer acceptance, installed security and upgrade/rollback as separate external evidence gates.

