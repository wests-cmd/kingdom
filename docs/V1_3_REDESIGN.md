# Kingdom v1.3.0 controlled redesign

Base: merged v1.2.11. Do not replace the working main release while development is underway.

Definition of done: a single durable objective lifecycle, one existing identity and authorization authority, one scheduler with recoverable leases, one evidence-backed work projection across front doors, clear team/host distinctions, tested adapter capabilities, and independent verification. Keep Python/FastAPI, React/Electron, SQLite, signed RPC and the existing installer pipeline. Migrate incrementally; no parallel scheduler or new authority service.

1. First vertical slice: permanent model matrix and precise model evidence.
2. Read-only canonical work projection implemented in the development candidate (CI pending; see [work projection](UNIFIED_WORK_PROJECTION.md)); then migrate requests/missions/agent/harness dispatch through a shared admission contract using existing repositories.
3. Bind consequential effects to durable authorization and fencing; require adversarial tests and explicit owner review for trust policy changes.
4. Consolidate the desktop into Conversation, Command Center, Missions, Knowledge Vault, Connections, Approvals and Settings. Keep graph coordinates separate from authority.
5. Resource-aware scheduler, recovery and failure receipts across Knight computers; one heavy job by default for constrained hosts.
6. Unified model/MCP/harness adapter capabilities; preserve free/local defaults, tool grants and explicit external provider use.
7. Isolated self-improvement loop with independent tests, reviewed promotion, rollback that preserves security state, verified memory and skills.
8. Commission physical devices, signed installers and mobile packages where credentials/platforms permit. Issue #172 is not closed by unit tests.

Every slice must retain existing regressions and add its own tests. The model matrix is permanent from v1.3.0 onward; report real small, medium and large evidence separately from fixture tests. Source correctness is not installed production certification.

### Conversation admission consolidation (incremental)

Commander drafts, delegated tasks, harness tasks and agent sessions now share a durable compare-and-swap admission checkpoint in RequestService. A stale running snapshot cannot claim a second admission; an existing intent without a linked child is held for review rather than replayed. The checkpoint confers no permission. Existing child services remain responsible for authorization and execution. Direct non-conversation entry points and independent physical/model acceptance remain outside this slice. Regression tests cover all four routes, competing claims, cancellation and retained children; CI evidence is required before accepting the slice.

### Durable task admission across dispatchers

All new tasks use an insert-only repository operation instead of a creation-time upsert. The deterministic mission/agent step identifier now resolves collisions from persisted state, even when a second dispatcher has a stale cache. A conflicting prompt or reviewed operation/parent binding is rejected; existing terminal results, cancellation, lease and version data are never replaced by task creation. The scheduler and existing authorization service are unchanged. Regression coverage uses independent TaskManager instances sharing a real temporary WAL database. This does not yet provide idempotency keys for all external HTTP entry points or prove multi-host failover.

Admission exception recovery now uses the same read-only child matching as startup recovery. An exception after a child is committed but before its parent linkage is saved is held for explicit review, and older failed requests with a durable submission marker and no child linkage are reconciled on restart. No new job, authorization or completion receipt is created by recovery. Added regression cases for a post-commit submission error and a retained legacy failed checkpoint.

### Exact task lineage at public admission and projection

Direct public task admission rejects both internal request-origin metadata and standalone conversation request identifiers. The scoped work projection requires full reciprocal request, project and conversation identity for task links, as it already does for mission and agent links. Older records without full lineage remain visible in the owner-wide projection only; explicit conflicting lineage is unresolved in both views. These changes grant no authority and do not migrate or replay old work. Added regression cases for cross-conversation lineage, legacy records and public admission spoofing.

### Retryable direct tasks and harness jobs

Owner clients can send an optional `idempotency_key` in the JSON body of `POST /tasks` or `POST /harnesses/{id}/jobs`. Use 1–100 characters from letters, digits, underscores, dots, colons or hyphens. Keep the same key and operation parameters when retrying an uncertain submission. A matching retry returns the retained task and its current state, including an existing approval or result. A changed submission with that key returns HTTP 409. Use a fresh key for an intentional new job. The two routes have separate key spaces. Calls without a key retain their existing submission behavior.

The Python SDK now snapshots and canonicalizes each task/harness JSON submission, creates an opaque per-client idempotency key when the caller omits one, and reuses it after ambiguous transport failures or success responses without a durable task ID. Concurrent same-intent submissions share the key; it is cleared only after a durable task receipt exists and all identical in-flight attempts settle. The key is held in memory only. Callers that need recovery across SDK/process reconstruction must retain and pass their own `idempotency_key`; prompts and metadata are never written to disk. Legacy non-SDK clients that omit the key remain backward-compatible but are not retry-safe. The SDK also rejects remote plaintext HTTP, pins HTTP `localhost` to IPv4 loopback, and does not follow redirects. Its HTTPX client receives a dedicated `SSLContext(PROTOCOL_TLS_CLIENT)` with TLS 1.2 minimum, hostname verification, `CERT_REQUIRED`, certifi roots plus an optional owner-supplied CA bundle, and `keylog_filename=None`; it does not call `ssl.create_default_context`, so `SSLKEYLOGFILE`, `SSL_CERT_FILE` and `SSL_CERT_DIR` cannot silently alter this trust context. HTTPX proxy/CA environment inheritance remains disabled with `trust_env=False`. A real loopback HTTPS regression verifies the owner CA, authorization header, TLS floor, and absence of a key-log file.

The browser submission helper persists only an opaque intent hash, idempotency key and timestamp in per-tab `sessionStorage`; prompts, attachments and metadata are never stored. It snapshots and canonicalizes the exact JSON body before hashing, reuses the same key after ambiguous transport failures or component remount, deduplicates concurrent same-tab submissions, and clears the key only after a durable task ID is returned. It fails closed when browser storage or secure hashing is unavailable or corrupt. This is same-tab recovery, not cross-tab coordination; clearing the tab's session storage loses its local key. Non-browser clients must retain and supply their own key. The Python SDK exposes `idempotency_key` on task and harness submissions; omitting it from legacy `submit_task` calls remains compatible but is not retry-safe. The server persists the binding with the existing task row, so a caller-retained key works across controller restarts. Harness retries retain the original invocation and remain subject to the task's existing authorization and approval checks.

### Five high-priority redesign tracks (incremental)

- Unified execution: extend the observed admission and recovery evidence across remaining clients and qualify the installed execution lifecycle.
- Security: verify exact capability, task version, device and approval binding at effect time; protected trust-policy changes require independent review.
- Distributed scheduling and model integration: model capacity admission now combines candidate and inventory profiles conservatively even when the inventory omits a candidate; malformed capacity bounds are rejected. This is a local inference safeguard, not physical cluster qualification.
- Autonomous self-building: the proposal guard now rejects malformed truthy authorization flags, unsafe Windows path aliases, case-insensitive duplicates, and protected trust-policy paths. The guard still does not run jobs or prove independent authorization; integration with the existing governed work pipeline remains necessary.

All staged changes require actual regression and release checks before integration acceptance.


### LifeOS and Herdr-inspired revision

References: [LifeOS ISA](https://github.com/danielmiessler/LifeOS/blob/main/LifeOS/install/skills/ISA/SKILL.md), [LifeOS Upgrade](https://github.com/danielmiessler/LifeOS/blob/main/LifeOS/install/skills/Upgrade/SKILL.md), [Herdr concepts](https://herdr.dev/tui/docs/concepts/) and [Herdr socket API](https://herdr.dev/tui/docs/socket-api/). No upstream code or mandatory dependencies imported. Existing work projection and desktop overview now expose declared mission progress, distinguishing retained verified step state for the approved revision from pending and attention. No criteria text or independent certification claim is exposed. Next revise existing Commander/mission outcome contracts and work-programme improvement evidence, then harness session identity, observed activity and reconnect/resync. Preserve task authority and scheduler; external session backends remain optional. CI evidence required.

The [whole-project coherence programme](WHOLE_PROJECT_COHERENCE.md) broadens this redesign beyond its five initial tracks, using the existing completion ledger and dependency gates.

### Optional local startup protection

Owner request: fresh installations open directly; users never have to create a passcode; saving an optional passcode does not activate it; explicit activation is separate. Disabling protection retains only the inactive hash, not an active local_access record, so older builds cannot mistake saved inactive protection for enabled on rollback. Existing active passcodes remain active. Local and remote authentication boundaries are unchanged. Automatic local-session failure shows a retry/recovery state instead of an assumed passcode prompt. Device pairing and internal owner credentials remain required at their existing boundaries. Source regressions added; native acceptance pending.
