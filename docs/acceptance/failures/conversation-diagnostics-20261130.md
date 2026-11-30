# Conversation provider failures lose their useful category

Date: 2026-11-30 Pacific. Base: `4dac6833d49be378442c2914b2e87059fc56c4bd`.
Branch: `fix/conversation-failure-diagnostics-20261130`.
Status: **SOURCE_TESTED candidate; not installed-system acceptance**.
Priority: P2 diagnostic defect affecting recovery from P1 model outages.

## Reproduction and cause

An installed Laptop 2 conversation showed `Request failed (Exception).` and an
empty evidence list after a Bitcoin question. That observation alone does not
identify the provider's underlying error or establish that installed files match
this source. Laptop 2 memory pressure is a separate hardware finding.

The current source reproduces this diagnostic loss without inference: raise
`httpx.ReadTimeout`, `httpx.ConnectError` or `httpx.HTTPStatusError` from the
`RequestService.models.chat` seam. `RequestService.run` selects the first
**builtin** exception class in the exception's inheritance chain. These HTTPX
classes resolve to `Exception`, losing the distinction between a timeout,
connection failure, rejected credentials, rate limit and service outage.

The existing decision to omit raw provider exception text is correct: it can
contain endpoint queries, credentials, authorization headers or response bodies.
The repair preserves that boundary and adds fixed, allowlisted categories and
recovery advice. It does not infer that an outage was caused by low memory.

## Affected paths and changes

- `frontend/src/components/UnifiedConversation.jsx`: reads the existing saved
  `error` field. No frontend contract or source change is needed.
- `backend/runtime/request_api.py:run`: retains its existing generic HTTP failure
  response; the durable request contains the detailed safe diagnostic.
- `backend/runtime/request_service.py:RequestService.run`: records stable
  `error_code` values for known HTTPX transport/status failures and fixed
  recovery messages, retaining the failed state and original exception.
- `tests/test_request_bridge.py`: fourteen regression cases cover timeouts,
  connection/protocol failures and HTTP 401, 403, 402, 408, 429, 500, 502, 503,
  504 and 422. They check persisted state after service reconstruction,
  secret exclusion, original exception identity, and no inference replay or
  fallback even when a fallback profile was configured.
  A separate local HTTP integration test exercises real `ModelService` → HTTPX
  → HTTP 503 → durable saved diagnostic, without a model or external account.

There is no schema migration, new dependency, retry, provider substitution,
permission grant, tool addition, policy change or service installation.
Builtin timeout and existing `AgentRejection` handling are preserved. Unknown
exception categories remain conservative rather than inventing a diagnosis.

## Checklist and evidence

- [x] Reproduce on current source, rather than attributing an old installed
  release's behavior to current main without comparison.
- [x] Add reproducing tests first: **14 failed** with missing `error_code`.
- [x] Apply the smallest compatible exception-boundary repair.
- [x] Focused retest: **14 passed**.
- [x] Relevant regression: **177 passed**, one existing Starlette deprecation
  warning in the available Windows Python 3.14.7 environment.
- [x] Preserve failed and passing logs plus JUnit receipts outside the source
  checkout as `diagnostics-red.*`, `diagnostics-green.*` and
  `diagnostics-regression.*` in the session's `outputs/kingdom-full-app-20261130`.
- [ ] Independently review the exact patch before publication or installation.
- [x] Test the candidate against an isolated real HTTP server returning HTTP
  503; no real provider account or inference was used.
- [ ] Extend the real HTTP integration campaign to a timeout and disconnected
  socket; current cases for these errors inject actual HTTPX exception types
  at the existing model-service seam.
- [ ] After separately authorized activation, observe the installed UI's saved
  diagnostic and confirm the prior conversation is retained without replay.
- [ ] Diagnose and retest memory admission independently; this repair neither
  prevents out-of-memory termination nor supplies a live Bitcoin data adapter.
- [ ] Prove audible read-aloud behavior and saved-skill behavior separately.

## Exact source retest

From the repository root with its development requirements installed:

```text
python -m pytest tests/test_request_bridge.py -k provider_failure_diagnostic -q
python -m pytest tests/test_request_bridge.py tests/test_background_continuation.py tests/test_auto_model_selection.py tests/test_agent_sessions.py tests/unit/test_skill_documents.py tests/unit/test_provider_transport_and_discord_http.py -q
python scripts/check_completion_evidence.py
python scripts/check_docs.py
git diff --check
```

Expected focused result: all fourteen categories pass, sensitive sentinel values
are absent, the failed request survives a fresh service instance, and rerunning
that failed identity performs no additional model call.

## Risk and rollback

Low source-change risk: diagnostic fields change for known provider failures.
HTTP 504 and 408 are classified as timeouts; other statuses use a conservative
request-rejection category unless explicitly recognized. A category is not proof
of the server's internal cause. Unknown provider exceptions retain generic safe
diagnostics. No original exception string is persisted.

Rollback is a normal reviewed revert of this repair commit. No database migration
or data restoration is needed. No production rollback is presently necessary:
this candidate has not been installed.

Owner: Codex. No original B01–B46 benchmark is newly accepted on the strength of
these source tests alone.
