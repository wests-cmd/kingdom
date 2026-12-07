# Permanent model-size acceptance — v1.3.0 onward

Every candidate runs the normal full CI suite, including offline matrix contract tests. Those tests are NOT real inference. Before approving a model-certified v1.3.0 or later release, run the same six synthetic tasks through Kingdom's actual ModelService on three distinct, preinstalled local models and retain exact-source evidence.

| Tier | Actual parameter count | Example size (not preinstalled or verified) |
| --- | --- | --- |
| Small | 1–3 billion or fewer | 1.5B |
| Medium | >3–13 billion | 7B |
| Large | >13 billion | 32B |

Live model execution is currently **HOLD**. The CLI must first obtain an authenticated, controller-issued reservation from the Laptop 2 controller. A caller-selected local SQLite path is not proof that the file is the live controller database; a copied or stale database could create a second heavy-job authority. Do not work around this by mounting or sharing SQLite across machines. The controller reservation must be bound to the authenticated owner, exact task/job identity, model host, fencing generation and verified release/recovery receipt. Until that API-backed path exists and passes concurrent/restart tests, only offline grading and report verification may run. No model download, cloud service, paid API, or unreviewed tool call is permitted. Host/model metadata alone is not independent attestation.

Once the controller-issued reservation API is implemented and independently accepted, the live runner instructions will be restored with explicit reservation and receipt handling. For now, the `verify` subcommand remains available for validating already-collected reports; it does not execute inference.

The exit code is nonzero when inference fails, a tier is unavailable, the model changes, or evidence is incomplete. The six checks cover literal instructions, arithmetic, conversation context, JSON, reading code without execution, and one untrusted-data instruction boundary. This is not a proof of general prompt-injection resistance, model intelligence, safe agent operation, native tool use or vision; those need additional capability-specific suites. The script refuses hosts with less available system RAM than the installed model file plus 512 MiB (minimum 1 GiB). This is a conservative preflight, not a proof of runtime RAM or VRAM sufficiency; the operator must choose a suitable dedicated host. No real tier is claimed until the owner lab has run it. Do not count simulated HTTP adapters or fabricated records.

The release reviewer must hold the model-certified release until all three live records pass for the exact candidate, and repeat the matrix after source or model changes. For final release, repeat against the exact release checkout if the merge changes the source commit. No publication workflow or signing policy is silently bypassed.

## Required publication gate (v1.3.0 and later)
The normal PR CI runs offline grading and evidence-validation contract tests. For a release, an authorized repository operator runs the three local tests on the exact reviewed revision, then dispatches **Review live model matrix evidence** on the exact main revision, supplying the three JSON reports. The GitHub-hosted workflow verifies them and stores only synthetic case metadata. The native publication job requires a successful dispatch for the exact main commit and independently revalidates the downloaded records; missing, stale, simulated or failed evidence blocks publication. After submitting evidence, rerun the failed publication job. Do not enroll public-repository self-hosted runners or expose Ollama to GitHub. The records are operator-supplied, not independently attested; deliberate fabrication is outside this validation's guarantees. Keep the original lab logs and review them before dispatch. A candidate must also pass normal native and security gates.

Lab reports must use a new path outside the checkout. Before importing repository code, the runner verifies that the tracked and untracked working tree is clean; an untracked module therefore cannot shadow the reviewed code during evidence setup. It rechecks the same source revision after inference. Duplicate JSON keys, zero-duration cases and completion token counts outside the configured 128-token budget are rejected. These are contract safeguards, not real model evidence.
