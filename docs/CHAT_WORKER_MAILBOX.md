# Shared chat worker mailbox (experimental)

The ChatGPT GitHub connector can create/read issues; it cannot directly SSH into a private computer. This host-local relay lets an already-enrolled Linux Kingdom host poll an **owner-controlled private GitHub repository** for narrow requests. Other project chats use the same queue; no separate agent or public listening port is needed. This is transport only, not a new authority or a replacement for Kingdom, Model Lab or Autonomous Workshop.

**Status:** code candidate; not yet commissioned on physical hardware. Do not call it connected until a fresh round-trip probe receipt is returned by the installed host.

## Trust model

- A trusted local operator installs a reviewed, pinned copy of scripts/chat-worker-mailbox.py. Run as a dedicated non-root account that can read its private credentials and use the local Kingdom API. Do not give the relay Docker socket access or unrestricted sudo.
- A fine-grained GitHub credential needs only Metadata read and Issues read/write on the selected **private queue repo**. The existing Kingdom owner token remains on that host. Never paste either token, passwords, SSH keys or machine credentials into issues or chat. Configuration, tokens and state stay outside Git and are owned by the worker user, mode 0600 (state directory 0700).
- Every poll verifies private visibility, owner numeric account ID and full repo name. Only fresh, open owner-created issues with the exact schema and title prefix are accepted. Edited issues are rejected (GitHub timestamps alone are not a cryptographic signature). The queue is not a general command executor. Local policy is the actual authorization boundary, with Kingdom's existing exact process approval still required.
- A local allowlist maps project repository, pinned source SHA and recipe name to a fixed local checkout and exact reviewed task, or an existing Model Lab job ID and request digest. Unenrolled projects/revisions/recipes and extra fields are rejected. A remote issue cannot change policy, source paths, argv, environment, budgets, model identity, approvals, or network destinations.
- Dispatch checks the local Git checkout revision and clean status; this is not a proof against privileged local tampering, ignored files, or a concurrent local source change after checking. Keep enrolled source immutable during jobs and use Kingdom's independent sandbox/approval boundary.
- SQLite retains issue IDs, nonces and pre-submission reservations. Ambiguous writes and interrupted dispatches are held, never automatically replayed, even with a new nonce. Reconcile using the real Kingdom task registry before locally enrolling a new unique recipe. A second mailbox dispatch waits while another mailbox job is unresolved. Independently submitted jobs remain governed by Kingdom; no global resource lock or durable trainer is claimed.
- Receipts publish only request identifiers, bounded status, task/job ID, policy recipe digest and allowlisted hardware counters. No arbitrary logs or model weights. A receipt is a worker/account attestation, not proof of successful inference or an independently signed physical device identity. A private repo's visibility can change between checks; never put secrets in requests or receipts.

## One-time local enrollment

Use the existing authenticated connection to the host. If no such connection is available, one authorized person or already installed trusted service must run setup. The GitHub connector cannot bootstrap a LAN computer from nothing.

1. Place the reviewed relay in a dedicated directory. Python 3.10+ and Git must already be available. Confirm the existing **local** Kingdom server is running and note its loopback port and owner-token file. The relay cannot route to an arbitrary remote Model Lab.
2. Save a local policy JSON, mode 0600. Replace the example values below with actual local values. Start with only a probe enrollment (checkout null, recipes empty); add fixed recipes after validating the machine. Use the numeric GitHub account ID, not a guess from a display name.
3. Run a one-shot poll, then keep the same pinned script running under the existing service supervisor (or a user systemd service). No root installation is required for the relay itself. Keep the state directory and journal across restarts; never delete them to bypass recovery.

Example local policy (not a deployed credential or executable configuration):

```json
{
  "owner_id": 123456,
  "queue_repo": "example/private-mailbox",
  "worker_id": "DT1",
  "hostname": "actual-linux-hostname",
  "kingdom_port": 8000,
  "github_token_file": "/home/worker/.config/kingdom-mailbox/github.token",
  "kingdom_token_file": "/home/worker/.config/kingdom-mailbox/kingdom.token",
  "projects": {
    "example/project": {
      "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "checkout": null,
      "recipes": {}
    }
  }
}
```

```bash
python3 scripts/chat-worker-mailbox.py --policy /path/to/private-policy.json --state-dir /path/to/private-state --once
python3 scripts/chat-worker-mailbox.py --policy /path/to/private-policy.json --state-dir /path/to/private-state
```

The initial probe reads the local authenticated /model-lab hardware summary. It does not train, install dependencies, allocate disks or change existing services.

## Extending one existing local policy to the seven shared projects

The bootstrap helper `scripts/enroll-chat-worker.py` creates a new configuration directory for one initial project. Do not rerun it into an existing directory, create seven relay instances, or reset the SQLite journal. Use `scripts/extend-chat-worker-enrollment.py` to add reviewed project entries to the existing single policy.

Create a separate owner-local manifest file containing only project entries:

```json
{
  "projects": {
    "wests-cmd/kingdom": {"revision": "FULL_40_HEX_SHA", "checkout": null, "recipes": {}},
    "wests-cmd/Centipede-os": {"revision": "FULL_40_HEX_SHA", "checkout": null, "recipes": {}},
    "wests-cmd/autonomous-workshop": {"revision": "FULL_40_HEX_SHA", "checkout": null, "recipes": {}},
    "wests-cmd/discord-bot": {"revision": "FULL_40_HEX_SHA", "checkout": null, "recipes": {}},
    "wests-cmd/SentinelTrade": {"revision": "FULL_40_HEX_SHA", "checkout": null, "recipes": {}},
    "wests-cmd/AI-Run-Business": {"revision": "FULL_40_HEX_SHA", "checkout": null, "recipes": {}}
  }
}
```

The helper enforces the exact approved seven-project scope: the existing `wests-cmd/R3cur-models` enrollment plus these six additional repositories, and no others. The manifest must contain exactly the six additional entries shown here. Every new entry must remain probe-only (`checkout: null`, `recipes: {}`); the helper rejects any checkout path or dispatch recipe. Obtain each full SHA from the locally reviewed project checkout and verify it against the intended GitHub source. A dispatch-capable entry is a separate owner-reviewed change after this probe-only enrollment; do not infer or generate a recipe from a queue issue.

First run a dry-run. The helper requires both parent directories to be worker-owned mode 0700 and both files to be worker-owned, regular, singly linked, mode 0600 files and prints the current policy and manifest SHA-256 values without showing credential contents:

```bash
python3 scripts/extend-chat-worker-enrollment.py --policy /path/to/existing/policy.json --manifest /path/to/reviewed-projects.json
```

Review every project, full revision and mode. To apply exactly that reviewed input, copy both hashes from the dry-run:

```bash
python3 scripts/extend-chat-worker-enrollment.py --policy /path/to/existing/policy.json --manifest /path/to/reviewed-projects.json --apply --expected-policy-sha256 POLICY_HASH_FROM_DRY_RUN --expected-manifest-sha256 MANIFEST_HASH_FROM_DRY_RUN
```

The helper only adds entries. It refuses to change an existing project, queue identity, owner ID, worker ID, hostname, local API port or credential path; it checks that both files are unchanged since review and atomically replaces only the policy file. The SQLite journal, state directory, credentials, containers and running services are untouched. It does not contact GitHub/Kingdom, dispatch a task, start or restart the relay, or enroll an executable recipe. The already-running relay reads policy at process start, so an owner must separately review and authorize any controlled reload/restart needed to apply the new policy; this helper never performs that action.

After enrollment, the first fixed engineering recipe still requires a separate local review of the actual executable path inside the Kingdom container, exact immutable argv, workspace-relative cwd, one attempt, bounded timeout/output, empty environment overrides and no network or writes. The current inventory does not establish that executable path. Do not substitute the host's Python path or a shell command. Existing Kingdom process approval remains mandatory.

## Shared protocol for any project chat

Open an issue in the enrolled private queue with title beginning `[KINGDOM-JOB/v1]`. The body is raw JSON only, no Markdown fence, no labels or edits before admission. One request per issue, unique 32 lowercase hexadecimal nonce, correct worker alias and 40-character pinned source SHA.

```json
{"v":1,"worker":"DT1","repo":"example/project","revision":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","op":"probe","recipe":null,"nonce":"0123456789abcdef0123456789abcdef"}
```

Operations: `probe` (read-only, no recipe), `dispatch` (locally enrolled fixed recipe), `status` (same recipe, read status), `refresh` (Model Lab only, uses normal artifact verification). To enroll a code project, set the exact clean local checkout path and a distinct recipe name. For a harness recipe use `{"kind":"harness","task":{"prompt":"Reviewed fixed test","metadata":{"tool":"harness.run@1.0.0","max_attempts":1,"tool_parameters":{"argv":["/absolute/installed/executable","reviewed","arguments"],"cwd":"workspace-relative-project","timeout_seconds":120,"environment":{}}}}}`. Actual argv and working directory are local owner-reviewed data, not issue fields. For a model recipe use `{"kind":"model_lab","job_id":"existing-local-job-id","request_sha256":"64-lowercase-hex"}`; bind the exact existing job's request using canonical JSON sorted keys, ASCII encoding and separators comma/colon (the relay digest function). Start and refresh go through the existing owner-authenticated API; no auto-promotion, evaluator injection or direct shell.

Polls every 60 seconds. Open, unchanged dispatch issues wait in issue-number FIFO order across enrolled projects; a busy or uncertain worker does not consume their queue position. Read-only probes and status requests may pass waiting dispatches. Closing a not-yet-admitted issue cancels it; closing after admission is not task cancellation. The bounded scan covers up to ten 100-issue pages and fails closed if that limit is reached. Keep the private queue tidy; unadmitted requests expire after 24 hours and must be deliberately resubmitted. Locally enrolled recipes remain one-shot under the existing journal; a completed receipt is not permission to repeat a recipe. Read comments for KINGDOM-RECEIPT/v1 plus the canonical request SHA-256. An issue being created or a receipt saying queued/preparing is not a completed task. Verify actual status and artifact/test evidence independently. The queue serializes mailbox dispatch only; it cannot guarantee resource exclusion against jobs outside this relay. The bounded page scan, 24-hour expiry, timestamp-based edit rejection, lack of queue-wide cryptographic signatures, and local operator enrollment are explicit limitations. Install the reviewed updated relay under the existing supervisor with the same private policy and state directory; do not erase the journal. A repository push alone does not update the running host.

## Validation

Run `python3 -m unittest discover -s tests -p test_chat_worker_mailbox.py -v`. Mock tests cover private visibility, identity, revision and schema checks, replay, uncertain dispatch, serialization, secret filtering and host mismatch. Real acceptance requires live authenticated probe, exact governed test, evidence readback, interruption/recovery, and physical DT1 resource checks. No unverified code should be installed as a privileged service.
