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

The existing gross-pressure guard and legacy stream call are present in the #200 source tree. This file remains a historical failure/acceptance record from `fix/local-model-resource-admission-20261130` at source head `89e8f1ddcaedf0a74a210106c07cfe44c8a72d30`; its 218-test result is not a claim that the later #200 integration was tested or installed. The focused direct `ModelService.stream()` rejection/recovery and remote-host non-measurement regressions are added on `phase-model-resource-admission-20261201`. Exact integrated CI and physical installed tests remain pending.

## v1.3 whole-product forward-port — 2026-12-02

The current #200 integration head at the time this forward-port began was
`bb3536ce423b621c6338cb48ac0d84f1f961c06c`. The draft repair is tracked in
Kingdom PR #253, branch
`fix/legacy-ollama-capacity-leases-20261202`.

The repair reuses the existing process-local `ModelCapacity` manager and adds
endpoint plus optional computer-group reservations. It routes legacy direct
Ollama generate and stream calls through the same lease as profile-backed
requests, rechecks the relevant saved capacity configuration after waiting,
and closes the underlying async provider stream on cancellation. Regression
cases cover same-endpoint/different-label admission, localhost/IPv4 loopback
normalization, legacy generate/stream across separate service instances,
legacy/profile sharing, stale capacity configuration, cancellation cleanup,
local stream pressure/recovery, and remote-host no-controller-memory behavior.

**Verification state for this forward-port: NOT YET VERIFIED.** The first
integrated CI attempt failed at Python import/collection because the candidate
capacity module had a duplicated initializer. That source error was corrected
in a follow-up commit. A fresh exact-final-head backend/native/mobile/docs run
is required; the failed run is not a pass. No local execution, installed-device
test, real model benchmark, or physical multi-computer test is claimed here.

The guarantee remains process-local. It does not protect against independent
ThreadMap/Ollama clients or other processes consuming RAM, does not provide
fleet-wide leases, and does not prove model-specific peak memory or context
fit. Laptop 2/DT1 installed measurements, authenticated remote telemetry,
thermal/latency overhead, real small/medium/large models, and physical recovery
remain separate acceptance gates.

## Second-stage integration review — 2026-12-02

The initial candidate did not reserve the HTTP streaming slot before the route returned StreamingResponse; only memory was preflighted, so a capacity timeout could otherwise occur after SSE headers. The forward-port adds ModelService.open_stream(), enters the existing process-wide lease in the route, maps capacity timeout and invalid/conflicting inventory to HTTP 503 before headers, and closes the context from both the stream-finally and response-background paths.

The legacy direct endpoint now reserves every matching computer-group label as well as the normalized endpoint. This preserves the existing regression where one endpoint is configured under different labels while ensuring the direct legacy path also shares capacity with other endpoints in every matching group. Conflicting hosting classifications fail closed. The profile-backed and legacy paths still use one ModelCapacity authority; no second scheduler was introduced.

Focused regressions added: cross-service legacy generate/stream serialization; shared legacy/profile admission; localhost/127.0.0.1 aliasing; configuration mutation while waiting; cancellation and provider close; local-pressure recovery; remote no-controller-memory; pre-header HTTP capacity timeout; stream lease held before response and released after body; and cleanup when the body never starts. Exact integrated CI is pending; these tests are not marked passed here.

## Evidence-ledger validation correction — 2026-12-02

The first forward-port CI attempt failed before tests because the new COHERENCE-01 and COHERENCE-04 records omitted the required SHA-256. Both now reference the exact PR #200 build-manifest artifact 15562025587 from native run 46787923561, digest 6c7943b462e9420a01c7653403e2f8f819a709dd22c6e1516c7186cdfa456ff5. The original attempt is recorded as a schema failure only; it provides no test evidence. Exact corrected-head CI remains pending.
