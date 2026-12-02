# Local model resource admission

Kingdom checks a fresh host memory and swap snapshot immediately before sending a local model request. On Linux, the snapshot is capped by a visible finite cgroup v2 memory limit and usage, or the conventional v1 memory controller when v2 is absent. A finite limit with missing or malformed usage fails closed. If no finite visible limit exists, the host snapshot remains the fallback.

This is a gross-pressure guard, not proof that a particular model, quantization, context window, KV cache, GPU allocation or runtime will fit. It does not attest nested cgroup limits or a model server in a separate container. The controller's memory is never used to admit a non-loopback remote model. A local pressure rejection does not silently route to a remote provider or trigger a model download; the owner must free memory or explicitly choose another already-configured connection.

The measurements are read on each request and are not cached. They still cannot guarantee that memory will remain available after admission. Real small, medium and large model measurements and physical multi-computer tests remain separate acceptance requirements.

## Shared inference admission lease

The existing `ModelCapacity` manager is the single in-process admission mechanism for profile-backed and legacy Ollama inference. Each admitted profile reserves both:

- its normalized endpoint key; and
- its optional owner-defined `computer_id` capacity-group key.

The effective limit is the most conservative `max_parallel` across every profile sharing either key. Consequently, the same endpoint cannot be overcommitted merely because profiles carry different computer labels, while different endpoints explicitly assigned to one computer continue to share that computer's limit. `localhost` and its normalized IPv4 loopback form share one endpoint key.

`computer_id` is scheduling metadata only. It is not device identity, attestation, authentication, authorization, or proof that a remote worker is trustworthy.

Legacy direct `ModelService.generate()` and `ModelService.stream()` acquire this same manager rather than bypassing profile-backed capacity. They use the saved endpoint inventory to inherit the conservative limit for a matching endpoint, default to one slot when no saved profile matches, and revalidate the relevant endpoint/computer capacity configuration after waiting. A stream holds the lease for its entire provider-generator lifetime and explicitly closes the provider generator on cancellation or disconnect. The HTTP stream route retains its early memory-pressure preflight before SSE headers; the service-level check also covers non-HTTP callers.

These leases are **in-process only**. They do not coordinate separate Kingdom processes, other model clients, ThreadMap, Centipede workers, or independent machines. They do not reserve physical memory against unrelated processes, prove a selected model's weights/context/KV-cache/GPU fit, attest remote host capacity, or replace measured small/medium/large model and physical multi-computer qualification.

## HTTP streaming boundary

The legacy /models/stream route enters the same capacity context before returning StreamingResponse. Capacity timeout, local memory pressure, or inconsistent saved hosting metadata is translated to HTTP 503 before SSE headers are sent. The provider generator and slot remain owned by one async context; completion, cancellation and disconnect close the provider and release every endpoint/computer key. A response background cleanup also releases the lease if the body iterator never starts. Cleanup is idempotent across the body-finally and background paths.

For a direct legacy endpoint matching several saved profiles, the transient admission reserves the normalized endpoint and every configured computer-group label for that endpoint. Conflicting hosting classifications fail closed. These labels are still scheduling metadata, not remote identity or attestation.

## Capacity endpoint identity

The shared capacity key canonicalizes syntactic URL aliases (host case, IDNA spelling, trailing DNS dot, literal IP compression and default ports) while preserving the configured path and non-default port. This prevents equivalent URL spellings from bypassing an endpoint's configured concurrency limit. It does not resolve DNS aliases, attest a remote host, or coordinate separate Kingdom processes.

Legacy profile matching, inherited computer-capacity groups and the post-wait revision signature use the same canonical endpoint key as slot admission. Equivalent URL spellings therefore cannot omit a saved group or hide a profile change while a legacy request waits.
