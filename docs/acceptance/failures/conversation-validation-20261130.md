# Conversation validation response crashes the page

- Priority: P1, core conversation recovery.
- Branch: `fix/conversation-validation-20261130`.
- Examined base: `4dac6833d49be378442c2914b2e87059fc56c4bd`.
- Observed: 2026-11-30, Windows x64, Node 24.22.3.
- Evidence tier: disposable component/HTTP integration and source regression.
- Installed Laptop 2 and physical Android acceptance: not performed by this repair.

## Failure and first broken boundary

`backend/runtime/request_api.py::RequestInput.project_scope` permits at most 200
characters. A longer project name produces a normal HTTP 422 `detail` array.
`frontend/src/components/UnifiedConversation.jsx::submit` stored that array in
`error`, and the component's `<p role="alert">{error}</p>` rendered its object
members as React children. React threw `Objects are not valid as a React child`
instead of displaying the validation message. Object-shaped API error details
failed at the same boundary. The failed operation had not created a request.

Affected journeys: new conversation submission, continuing a saved request,
model benchmarking, cancellation errors, learning a shortcut, and reviewing
harness proposals. The shared component also appears in the desktop quick window.
The failure does not establish that the installed Bitcoin-request exception was
caused by validation; that separate failure must retain its own evidence.

## Small compatible repair

The existing ToolWorkshop `messageFor` already converted validation arrays into
text. Extract that behavior into `frontend/src/common/requestErrorMessage.js`,
handling null/malformed entries and preserving ordinary string errors. Return at
most 4,000 characters and include only message strings: never serialize rejected
`input`, context, response bodies, or arbitrary objects.

Use the helper for all conversation error catches and reuse it in ToolWorkshop.
No request schema, model route, grant, approval, database, or publication behavior
changes. Other components with similar catches remain separate follow-up work.

## Changed files

- `frontend/src/common/requestErrorMessage.js`: shared text-only error boundary.
- `frontend/src/components/UnifiedConversation.jsx`: normalize caught API errors.
- `frontend/src/components/ToolWorkshop.jsx`: reuse the existing shared behavior.
- `frontend/tests/conversationValidation.test.js`: actual component submit handler,
  loopback HTTP 422, and actual React alert rendering; polling and hook state are
  controlled fixtures, not a claim of a browser or production-server test.
- `frontend/tests/requestErrorMessage.test.js`: malformed detail, omitted private
  body fields, ordinary errors, and bounded output.
- This failure checklist.

## Checklist and retest

- [x] Reproduce against current source before repair.
- [x] Retain failed output with exact React failure.
- [x] Confirm the corrected test fixture also fails against original source.
- [x] Render validation-array errors as text without a page crash.
- [x] Preserve and HTML-escape ordinary string errors.
- [x] Reject malformed detail objects without displaying their body fields.
- [x] Keep the unsent message available after failed submission.
- [x] Run focused tests: 5 passed.
- [x] Run all current frontend/mobile/desktop Node tests: 103 passed, 0 failed.
- [ ] Review the candidate independently and publish the repair branch.
- [ ] Build the exact reviewed frontend and install only through approved update.
- [ ] Repeat invalid-input recovery on actual Laptop 2 and the paired test phone.

Run from the repository root with Node 24 and existing pinned dependencies:

```text
node --test frontend/tests/conversationValidation.test.js frontend/tests/requestErrorMessage.test.js
node --test frontend/tests/*.test.js apps/mobile/mobile-client.test.js apps/mobile/native/tests/*.test.js desktop/*.test.js
git diff --check
```

Local receipts are under `outputs/kingdom-full-app-20261130/` in the owning Codex
workspace (not shipped as application data):

| Receipt | Observed result | SHA-256 |
| --- | --- | --- |
| `conversation-validation-red-confirmed.log` | Original component: 1 passed, 2 failed | `3f68f8cdd2f3bcbfab7e895e96f2380427d28cd33c0f7f341d9398ff859c93d1` |
| `conversation-validation-green-confirmed.log` | Repaired focused suite: 5 passed | `001c2a7d3200a76639395a7c5c8a253119f21756f0ba6f7f48a6470fb7e722e7` |
| `conversation-validation-regression.log` | Combined suite: 103 passed | `805b1cca5e0d8835bce04e6b477318e7c94501cd191973f04121887676b252b7` |

The first candidate test run caught a fixture ordering mistake: changing project
scope intentionally clears the draft. The fixture now selects its project before
typing the message, and was rerun against original source to preserve a genuine
red/green result. A Windows console encoding error affected printing one wrapper's
summary; raw test receipts and a separate Node regression run establish the actual
exit results. Neither issue was silently counted as a product pass.

## Risk, rollback, and next boundary

Risk is limited to error wording and truncation. The helper does not claim to be
a general secret scanner; it avoids copying rejected inputs and arbitrary bodies.
Revert this repair commit to restore prior source behavior. No production state or
migration rollback is needed because neither was changed.

Owner: Codex for source repair and evidence; owner-approved installation process
for activation. Next independent boundary: audit other UI catches that pass
non-string API details directly to React, and add actual component regressions
before extending the helper. Keep memory-pressure failures and unavailable mobile
artifacts separate from this fixed validation-rendering defect.

## Second-stage resource review — 2026-12-02

The initial candidate bounded nesting and node count but did not bound one very large string, aggregate arguments across many calls, call count, or function-name/ID length. It also bounded provider responses but not owner-supplied assistant tool history before that history was serialized back to the provider. That left request- and response-amplification paths despite the structural limits. The forward-port applies symmetric validation to incoming history and provider-returned calls: a 256 KiB per-call serialized argument cap, a 1 MiB aggregate argument cap, a 32-call cap, and 256-character name/ID caps. The iterative depth/node checks and fixed safe protocol diagnostics remain.

The adapter returns data only. It does not invoke ToolEngine, approve a tool, create a capability, or execute a native call. The existing ToolEngine still requires the actor's granted capabilities and permissions, and chat-proposal handling remains owner-reviewed. Exact integrated CI is pending; the added byte/call-boundary tests are not marked passed here.
