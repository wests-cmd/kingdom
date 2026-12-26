# Local model requests can start during severe host memory pressure

Date: 2026-11-30 Pacific. Base: `23e4d0d22ae7ee10260e26cef0278b02921d349b`.
Branch: `fix/local-model-resource-admission-20261130`.
Status: **SOURCE_TESTED candidate; not installed-system acceptance**.
Priority: P1, interactive-host availability.

## Failure and first missing boundary

The Laptop 2 hardware audit found approximately 650–850 MiB available RAM on a
3.7 GiB machine, nearly/full 1.5 GiB swap, stalled remote control, and two
OOM-kill/restart events in the separate ThreadMap model service. This is evidence
of an actual resource incident, not proof of a model reasoning defect.

`ModelService.chat` and configured-profile generation acquired existing inference
slots and posted to the provider without checking host memory headroom. A
successful `/api/tags` request is installation/reachability evidence, not memory
admission. `ModelCapacity` remains process-local and cannot reserve memory used
by independent ThreadMap clients or other processes.

Before this patch, twelve reproducing cases sent provider requests despite low
or invalid measured memory. They failed because the expected admission rejection
did not occur. The test provider was a local HTTP fixture and performed no
model inference.

## Minimal repair and exact impact

- `backend/models/capacity.py:require_local_headroom`: use existing `psutil`
  measurements and existing saved-profile hosting semantics. Deny configured
  local inference with less than **1 GiB or 20% physical RAM available**. When
  swap is at least 90% used, require at least 25% physical RAM available. Missing,
  invalid or unavailable measurements fail closed with fixed safe diagnostics.
- `backend/models/service.py`: check immediately before provider POST in
  `chat` and `_generate_connection`, after reading the selected saved profile.
  Existing slot-finalization releases capacity on rejection. There is no retry,
  alternative selection, model launch or service restart.
- `backend/runtime/agent_activity.py`: reuse `AgentRejection` with fixed
  `model_resource_pressure` and `model_resource_unavailable` categories. The
  conversation retains its failed attempt and safe reason; it is not silently
  requeued and no background waiting/resume is claimed.
- `tests/test_model_offloading.py`: exercise the real ModelService and a real
  local HTTP fixture with controlled memory. Verify zero provider POST, capacity
  release, explicit later success after recovered headroom, safe durable failure,
  no pool substitution, threshold boundaries and preserved relay/remote behavior.
- `tests/test_auto_model_selection.py` and one HTTP diagnostic test in
  `tests/test_request_bridge.py`: isolate their transport/selection fixtures from
  the test runner's actual RAM load. These fixture-only guard substitutions are
  not evidence for resource admission. Resource-specific cases call the actual
  guard with controlled measurements.

Hosting is existing owner-authenticated configuration:
`workspace_api.py` requires `require_owner` for the router; `ProfileRequest`
validates `hosting`; `save_profile` persists it through `ModelProfiles.save`.
An untrusted `hosting='cloud'` value in chat data cannot override this saved
profile. No schema, dependency, authorization policy or service was changed.

## Scope and limits

The guard applies to the controller host only when a standard loopback endpoint
(`localhost`, `127.0.0.1`, `::1`) is classified as local by existing hosting
semantics: native Ollama auto/local, or explicitly local compatible providers.
An explicitly cloud-hosted loopback relay is preserved. Nonloopback model hosts
need their own authenticated measurements; controller RAM is not remote evidence.
Existing ambiguous OpenAI-compatible loopback `auto` profiles retain their prior
cloud classification. Configure actual local compatible servers explicitly as
local; this candidate does not change that ambiguity policy.

This is a conservative **gross host-pressure preflight**, not a model-specific
peak-memory estimate, reservation, cgroup/provider MemoryMax fit, fleet-wide
heavy-job lease or protection from an independent process starting afterward.
It does not stop ThreadMap's independent service, inspect its model footprint,
kill inference, protect CPU/IO latency or guarantee that an arbitrary model fits.
Legacy unprofiled Ollama `generate` and `/models/stream` now reuse this gross headroom guard for loopback hosts. The
stream route preflights before SSE headers so a pressure rejection remains a
structured HTTP 503. Remote Ollama is not assessed using controller RAM.
Environment-configured OpenAI-compatible direct calls remain outside because
they have no saved hosting classification; do not infer remote host resources
from the controller. This still does not establish model-specific peak memory,
context fit or remote authenticated telemetry.
Inference stays disabled until the applicable qualification and hardware gates
pass. No original B01–B46 benchmark is newly accepted by these source tests.

## Checklist and receipts

- [x] Reproduce before implementation: **12 failed** admission cases.
- [x] Verify initial focused repair: **16 passed** including relay/remote checks.
- [x] Expand boundary/invalid-number/no-substitution cases; final relevant
  regression: **218 passed**, one existing Starlette warning, 38.88 seconds.
- [x] Prove actual local HTTP fixtures receive zero inference POST under pressure;
  a later explicit attempt succeeds after controlled headroom recovery.
- [x] Prove failure survives service reconstruction, failed identity does not
  replay, and caller-supplied hosting does not change owner configuration.
- [x] Keep red/green/regression logs and JUnit evidence in the session's
  `outputs/kingdom-full-app-20261130/resource-*` artifacts.
- [ ] Independently review the exact patch and hosting boundaries.
- [ ] On Laptop 2, test this exact candidate in a disposable database/process
  against a disposable local HTTP provider, using actual memory measurements.
  Do not run a model or deliberately exhaust memory. Record guard code, POST
  count, slot state and time. If host headroom is adequate, record that honestly;
  do not manufacture a dangerous pressure condition.
- [ ] Separately qualify provider model/context budgets and supervised restart
  behavior before restoring inference on this low-resource host.
- [x] Extend the same gross guard to legacy loopback Ollama generation and
  streaming; remote Ollama is not measured using controller RAM.
- [x] D-Man challenge: `psutil.AccessDenied` is a `psutil.Error`, not an `OSError`. Catch the
  provider's documented error base explicitly for both memory and swap reads.
  Regressions assert a fixed `model_resource_unavailable` result, zero provider
  POSTs and no retained capacity slot for either denied measurement.
- [ ] Add authenticated remote-host telemetry and explicitly classified local
  OpenAI-compatible legacy routing, or retire that legacy environment path.
- [ ] Qualify per-model peak memory/context requirements and fleet-wide shared
  resource reservations without introducing another scheduler.

## Retest and rollback

```text
python -m pytest tests/test_model_offloading.py tests/test_auto_model_selection.py tests/test_request_bridge.py tests/test_background_continuation.py tests/test_agent_sessions.py tests/test_agent_activity.py tests/test_planner_routing.py -q
python scripts/check_completion_evidence.py
python scripts/check_docs.py
git diff --check
```

Expected: no POST or retained active capacity under controlled local pressure;
normal explicit inference after recovered measurements; configured relays and
remote hosts are not assessed using controller memory. Source tests are not live
model performance or installed-system acceptance.

Risk: legitimate local workloads can be conservatively refused on small/loaded
hosts. Existing data and previous results remain intact. Reverse through the
normal reviewed source revert; there is no migration or database restoration.
Owner: Codex. No production installation or configuration change was performed.


## Forward-port status in Kingdom v1.3

The integrated #200 source at base head `29aec4cd996394b821b84a95978eb4d1d6d3eab2` already routes direct `ModelService.stream()` through the existing legacy admission and memory guard. This forward-port adds two direct-service regressions: a loopback local stream is rejected before the provider method under controlled low headroom, then succeeds after controlled recovery with the capacity slot released on both paths; a remote HTTPS stream is admitted only with a saved owner profile explicitly set to `hosting=cloud`, while patched `psutil` methods fail the test if controller RAM or swap is sampled.

D-Man correction: the earlier HTTP-only remote fixture was insufficient because the legacy transport policy rejects remote plaintext HTTP before reaching resource classification. The replacement test uses HTTPS plus the saved explicit Cloud profile, so it exercises the intended remote-host branch rather than passing at the earlier transport gate.

The provider stream in both focused tests is a deterministic test double. No model weights, external network, paid API, physical device or production configuration were used. Exact integrated CI and independent review remain pending; Laptop 2/DT1 installed testing, model-tier qualification and authenticated remote-host telemetry remain open.