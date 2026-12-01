# Hardware-aware inference: initial native setup slice

Inspired by PrivateLM (https://github.com/orailnoor/cross-platform-llm-client, MIT). Original implementation; no upstream source copied.

The native setup report now distinguishes installed RAM from Linux MemAvailable or OS free-memory observations. Unknown values stay unknown. CPU thread, context and parallel-request advice are conservative trial starting points, not model-fit evidence. A snapshot may be stale; container limits, GPU allocation, model weights, KV cache, thermal state and runtime overhead require independent measurement. The wizard does not change the user's selected model, settings or installation profile, download a model or transmit prompts.

Next integration gates:
- Extend existing ModelProfiles, ModelCapacity, ModelLab and mobile contracts, not a second scheduler. Preserve owner authorization, endpoint TLS and credential isolation.
- Qualify local/remote providers with observed capabilities, budget and measured resource demand; explicit offline/privacy policy, no paid fallback without consent.
- Add model-fit and load/unload evidence with real low-memory hardware; compare peak RAM, responsiveness and latency. No inferred performance from model names.
- Pair mobile inference workers via existing device trust and revocation. Independent inference jobs first; model-layer splitting is experimental and requires bandwidth/latency evidence and authenticated transport.
- Standalone clients keep their own adapters and do not require Kingdom. Reuse versioned contracts only after compatibility tests.

Run `node --test desktop/inference-advice.test.js`. CI already discovers desktop/*.test.js. These synthetic tests do not certify physical devices or model execution.

ModelService now re-reads and validates the selected profile revision after acquiring shared model capacity and before forwarding a prompt. A disabled, replaced or changed profile requires a new request; explicit trial profiles remain allowed. This is a configuration fence, not a remote-host or installed-model digest attestation.

Model profile availability, generation, chat, legacy OpenAI-compatible generation, and legacy Ollama health/generation/stream requests disable ambient proxy and environment TLS overrides with `trust_env=False` and refuse redirects. Use owner-configured certificates in model profiles for private CAs. This does not attest DNS identity, enforce network segmentation, or qualify an external model service.

Legacy Ollama and OpenAI-compatible transports now apply the same URL policy as saved profiles before network use: plaintext HTTP is limited to the existing loopback host allowlist; remote servers require HTTPS. URLs with embedded credentials, queries, fragments, invalid ports or ambiguous backslashes are rejected. Retained profiles are revalidated immediately before availability probes, generation, chat and embedding, so older database records cannot bypass the current scheme policy. HTTP `localhost` is normalized to numeric `127.0.0.1` to avoid hosts-file/DNS resolution; HTTPS `localhost` retains its hostname for certificate SAN verification. Existing remote HTTP deployments must migrate to authenticated TLS or a local loopback service. This is not general DNS pinning or device attestation; remote TLS identity still depends on certificate validation, and private CA certificates are revalidated at use.

Knowledge ingestion, search, and Discord export import use the same direct model transport. Each operation keeps its initial profile revision through all batches. The provider checks that revision before waiting for capacity and rechecks the revision and URL policy before sending text. If the revision changes, ingestion discards the unfinished document. A Discord import binds the revision when the import request starts and preserves documents that were already committed. The preview confirms the export, scope, and profile name.

TLS roots are explicit: without a profile CA, HTTPX uses its certifi bundle with `trust_env=False`; with an owner-configured private CA, the same certifi bundle and that CA are loaded explicitly. Ambient `SSL_CERT_FILE` and `SSL_CERT_DIR` do not add trust roots. Existing OS-installed private roots must be configured in the model profile before use. This avoids silently trusting process-environment overrides; it does not replace certificate hostname validation or DNS/network segmentation.
