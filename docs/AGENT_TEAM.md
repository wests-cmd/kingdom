# Codex + Claude agent team

Kingdom can coordinate an installed Codex CLI and Claude Code CLI as two distinct
engineering workers. This feature uses the existing governed harness task path;
it does not copy provider credentials into Kingdom or replace the native model
runtime.

## Setup

1. Install and sign in to Codex CLI and Claude Code on the computer running the
   Kingdom backend. Kingdom does not install either CLI.
2. Open **Workbench → Delegate to an installed harness**.
3. Find the provider presets and save:
   - one Codex or Claude **workspace-write** profile for implementation;
   - the other provider's **read-only** profile for independent review.
4. Use an existing, initialized Git repository root inside the Kingdom workspace.
   It must have an initial commit and a clean working tree. Use a dedicated clone
   or Git worktree, not your primary working directory; Kingdom does not create
   isolated Git worktrees automatically yet. The starting HEAD is recorded and
   used as the independent review baseline.
5. Start Runtime and grant the local Apprentice the existing **process.execute**
   capability. Each task still follows Kingdom's normal authorization and
   approval policy.
6. Confirm that both CLI accounts use existing included usage before launching a team run.

The profiles use the provider CLI's existing local sign-in. Before starting a
team run, confirm that both CLIs are using existing included subscription or
free-tier usage, not pay-as-you-go API keys. Kingdom does not add API keys or
buy credits, and the coordinator requires this confirmation. Kingdom cannot
independently inspect which billing source the CLI account is using; provider
quotas and plan limits still apply.

## Execution loop

- Kingdom records an idempotent team run and submits one implementation task.
- The implementer works in the selected workspace using the provider's
  workspace-write or acceptEdits mode.
- After a successful, receipt-verified harness task, Kingdom queues the other
  provider in read-only/plan mode to inspect the actual working-tree diff.
- A strict JSON review report is validated. Critical/high findings force a
  repair request even if the reviewer labels the result PASS.
- Reviewer PASS dispatches the existing governed `process.run@1.0.0` project-test
  job for `tests/test_agent_team.py` and `tests/test_harness_connections.py`.
  Source checkouts use `python -m backend.runtime.project_test_runner`; packaged
  desktop builds invoke the sibling `kingdom-test-runner` executable beside
  `kingdom-backend`, so a system Python installation is not required.
- The project-test report verifies the task receipt, process exit code, and a
  nonempty pytest pass summary. Pytest is included in Kingdom's runtime/build
  dependencies and the desktop test-runner binary. A receipt-backed nonzero exit
  can trigger a bounded repair; missing, truncated, or invalid evidence is held
  for the owner.
- Only one team run can be active at a time. The default is one implementation
  attempt; the owner may explicitly select up to three attempts. Each individual
  test command is admitted once and is never replayed as the same task.
- CHANGES_REQUESTED or a verified test failure can trigger another
  implementation/review/test cycle, bounded to the owner-selected attempt limit.
- A passing focused test report ends at **needs_owner_review**. The owner must
  inspect the diff and receipts. It is not merge approval, release approval,
  or deployment authorization.

The coordinator persists the owner identity, existing-usage confirmation, every stage task ID, profile revisions, and stage checkpoints. Restart recovery uses
the same direct-admission identity for each stage, preventing duplicate task
submission when a process stops between queue admission and checkpoint save.
Failed, uncertain, malformed, or missing evidence is held for owner review;
the coordinator does not replay an uncertain side effect. A latched emergency
stop pauses team advancement. A stop request is not reported as successful
until task termination can be confirmed.

## Permission and evidence boundaries

- Codex profiles use codex exec with sandbox read-only for review and
  sandbox workspace-write for implementation, with noninteractive approval
  set to never so out-of-sandbox requests fail rather than prompt indefinitely.
- Claude Code profiles use permission-mode plan for review and
  permission-mode acceptEdits for implementation.
- These are provider CLI permission modes, **not an operating-system sandbox**.
  External CLIs run as the Kingdom host user. Use a dedicated, backed-up
  workspace or a disposable VM/container for untrusted repositories.
- Kingdom still checks the existing process.execute grant and task approval,
  records an execution receipt, and verifies the receipt before advancing.
- The reviewer output is an opinion and is treated as untrusted data. It cannot
  grant permissions, change the objective, approve its own work, or authorize
  external effects.
- The QA report is scoped to the focused Kingdom Agent Team/harness regression
  tests. The full repository CI suite remains a separate required gate. The
  report verifies the process receipt and pytest summary; its source revision is
  the recorded baseline and is not an independent source-tree attestation.
- No automatic commit, push, merge, publish, or deploy is performed.

## Current limitations

This is a local CLI team, not a cloud Codex/Claude API integration. Both
executables must be installed and authenticated on the Kingdom host. The team
does not distribute one CLI session across multiple computers; remote placement
continues to use the existing Knight task/lease system. The CI suite uses disposable fake CLI task receipts and a mocked project-test
report for coordinator tests. It does not prove the user's installed provider
sessions, local pytest environment, or a physical-machine sandbox.
