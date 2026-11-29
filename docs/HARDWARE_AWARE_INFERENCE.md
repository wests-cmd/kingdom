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
