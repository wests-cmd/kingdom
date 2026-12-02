# Starred-repository reuse: native model contract

Base source: `58b03b30de33a0ee8268bfff5e9284e378a5eedf`.

The existing native Ollama adapter is the useful integration point for the
user's local models. A new inference engine or scheduler cannot repair malformed
tool-call handling in that path. The strict structured-action boundary used by
[Hermes](https://github.com/NousResearch/hermes-agent) and the small harness
approach in [learn-claude-code](https://github.com/shareAI-lab/learn-claude-code)
are design references; no external source was copied and no dependency added.

Twelve regression cases reproduce malformed list members/function objects,
falsey non-list call fields and nested non-finite JSON arguments. Previously
these either raised incidental attribute errors or became accepted output.
The adapter now rejects them with fixed `NativeChatProtocolError` diagnostics,
without returning partial calls or echoing provider content. Missing/null calls
and valid finite JSON keep their previous behavior. Execution, grant validation,
tool approval and policy ownership remain with the existing runtime.

A separate second-stage review simulated Q-Man (challenge the proof) and
D-Man (attack failure boundaries) perspectives on the adapter/service boundary
and existing none/parallel/budget/linkage tests. These are simulated review
roles, not independent human or agent approvals. This is source-level
verification, not a claim that a model is qualified for autonomous coding or
that installed hardware security is certified. Full test receipts are maintained by the execution lead.

OpenVINO remains a separate Intel-hardware experiment requiring a compatible
model and measured quality/resource results. The starred PrivateLM Flutter
client duplicates current model setup/UI concerns and is a reference rather
than an additional runtime. No cloud account, model download or live inference
was enabled by this repair.

The adapter's structural validation is byte-bounded in both directions: incoming assistant tool history is validated before it is serialized to the provider, and provider-returned calls are validated before they are returned to the client. Each direction permits at most 32 calls, 64 levels, 10,000 nodes per call, 256 KiB serialized arguments per call, and 1 MiB total arguments per conversation/response. Function names and call IDs are capped at 256 characters. Malformed falsey non-list fields, non-finite numbers, cycles, oversized strings, duplicate identifiers and unlinked tool results fail closed. These are transport limits, not execution grants; the existing capability/permission checks still decide whether any downstream invocation is authorized.
