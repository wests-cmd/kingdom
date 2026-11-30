# Fleet-wide heavy-job admission

**State: source candidate; not installed on DT1.** This gate is designed for one authoritative Kingdom controller database shared by its local scheduler and paired remote workers.

## What is serialized

The single `fleet-heavy` slot is required for tasks with the trusted `process.execute` capability or the fixed tool identities `process.run@1.0.0`, `harness.run@1.0.0`, and `build.run@1.0.0`. Model Lab preparation/evaluation uses the governed harness path and therefore takes the same slot. A remote issue cannot mark itself light or choose a resource class.

Local task execution and remote node dispatch use the same SQLite `runtime_state` record and `BEGIN IMMEDIATE` transaction. This closes the gap between mailbox-local serialization and the controller's local/remote execution paths. Existing per-node leases, exact Kingdom authorization, process capability grants and task verification remain mandatory.

## Recovery semantics

- The slot has no automatic TTL. A missing, corrupt or `RECOVERY_REQUIRED` holder blocks new heavy work.
- A terminal task releases the slot through the durable TaskManager transition path.
- A retry from `RECOVERY_REQUIRED` keeps the reservation attached to that same task and marks its holder unassigned. Only that task may reacquire it after the explicit recovery transition.
- A remote claim that loses its task-version compare-and-swap releases only the new, still-unstarted reservation.
- Local tasks that cannot acquire the slot move to `WAITING_RESOURCE`; the oldest waiter is requeued when the slot becomes free.
- Emergency stop prevents new reservations. It does not erase the current holder or automatically resume work.

## Scope and limitations

This is fleet-wide only when all participating workers and project queues are governed by the same authoritative Kingdom controller database. Separate, independently running Kingdom controllers with different databases are not coordinated; do not claim a cross-controller lock.

The slot limits concurrency, not memory usage. Model Lab retains its independent measured RAM/VRAM/disk admission. DT1's latest worker receipt reported 1.39 GiB available RAM and 0 GiB VRAM, so its existing training gate must continue to reject heavy training. A slot is not a hardware upgrade.

The gate does not create an arbitrary shell. Recipes remain local fixed argument vectors, `shell=False`, exact `process.execute` authorization and existing owner approval. A workspace working directory is not an OS sandbox. No service, container, project policy, credential or DT1 data is changed by this source candidate.

## Verification

`tests/test_fleet_resource_admission.py` covers competing managers, concurrent reservation, non-heavy tasks, emergency stop, corrupt slot records, terminal release, waiting-resource wakeup and recovery handoff. Exact-head GitHub CI is required before any deployment or merge.
