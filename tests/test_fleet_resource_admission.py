import concurrent.futures
import json
import tempfile
import unittest
from pathlib import Path

from backend.runtime.resource_admission import FleetResourceAdmission, SLOT_KEY
from backend.runtime.tasks import TaskManager
from backend.storage.db import Database
from backend.storage.repository import TaskRepository


class FleetResourceAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temp.name) / "kingdom.db")
        self.tasks = TaskManager(TaskRepository(self.database))
        self.admission = self.tasks.resource_admission

    def tearDown(self):
        self.temp.cleanup()

    def heavy(self, name):
        return self.tasks.create(name, {
            "tool": "harness.run@1.0.0",
            "capability": "process.execute",
            "tool_parameters": {
                "argv": ["/usr/bin/python3", "-c", "print('fixed')"],
                "cwd": ".",
                "timeout_seconds": 10,
                "environment": {},
            },
        })

    def running(self, task):
        return self.tasks.transition_task(task["id"], "running")

    def test_heavy_slot_is_shared_by_independent_managers(self):
        first = self.heavy("first")
        second = self.heavy("second")
        first_result = self.admission.acquire(first["id"], "local", allow_queued=True)
        other_manager = FleetResourceAdmission(self.database)
        second_result = other_manager.acquire(second["id"], "dt1", allow_queued=True)
        self.assertTrue(first_result["acquired"])
        self.assertTrue(first_result["created"])
        self.assertFalse(second_result["acquired"])
        self.assertEqual(second_result["reason"], "slot_busy")
        self.assertEqual(self.admission.status()["task_id"], first["id"])

    def test_concurrent_claims_cannot_overbook_the_slot(self):
        first = self.heavy("first")
        second = self.heavy("second")
        managers = [
            FleetResourceAdmission(self.database),
            FleetResourceAdmission(self.database),
        ]
        work = [
            (managers[0], first["id"], "dt1"),
            (managers[1], second["id"], "laptop2"),
        ]
        def reserve(item):
            manager, task_id, holder = item
            return manager.acquire(task_id, holder, allow_queued=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(reserve, work))
        self.assertEqual(sum(bool(item["acquired"]) for item in results), 1)
        self.assertTrue(self.admission.status()["busy"])

    def test_non_process_tasks_do_not_consume_the_heavy_slot(self):
        task = self.tasks.create("analysis", {
            "tool": "text.analyze@1.0.0",
            "capability": "compute",
        })
        result = self.admission.acquire(task["id"], "local", allow_queued=True)
        self.assertFalse(result["required"])
        self.assertTrue(result["acquired"])
        self.assertIsNone(self.admission.holder())

    def test_process_execute_capability_is_heavy_even_for_unknown_tool(self):
        task = self.tasks.create("process", {"capability": "process.execute"})
        result = self.admission.acquire(task["id"], "local", allow_queued=True)
        self.assertTrue(result["required"])
        self.assertTrue(result["acquired"])

    def test_terminal_task_releases_slot(self):
        task = self.running(self.heavy("first"))
        self.assertTrue(self.admission.acquire(task["id"], "local")["acquired"])
        self.tasks.complete(task["id"], {"verified": True})
        self.assertIsNone(self.admission.holder())

    def test_recovery_required_holds_slot_until_reviewed_retry_or_terminal(self):
        task = self.heavy("first")
        self.tasks.transition_task(task["id"], "leased")
        self.assertTrue(self.admission.acquire(task["id"], "dt1")["acquired"])
        self.tasks.transition_task(task["id"], "RECOVERY_REQUIRED")
        self.assertFalse(self.admission.release_terminal(task["id"]))
        other = self.heavy("second")
        blocked = self.admission.acquire(other["id"], "local", allow_queued=True)
        self.assertFalse(blocked["acquired"])

        self.tasks.transition_task(task["id"], "queued")
        handed_off = self.admission.acquire(task["id"], "local", allow_queued=True)
        self.assertTrue(handed_off["acquired"])
        self.assertEqual(handed_off["reason"], "recovery_handoff")
        self.tasks.transition_task(task["id"], "running")
        self.tasks.fail(task["id"], "reviewed retry failed")
        self.assertIsNone(self.admission.holder())

    def test_waiting_resource_task_wakes_after_holder_completes(self):
        first = self.running(self.heavy("first"))
        second = self.running(self.heavy("second"))
        self.assertTrue(self.admission.acquire(first["id"], "local")["acquired"])
        blocked = self.admission.acquire(second["id"], "local")
        self.assertFalse(blocked["acquired"])
        self.tasks.transition_task(second["id"], "WAITING_RESOURCE", {
            "error": "Fleet heavy-job slot is occupied; no process was started."
        })
        self.assertIsNone(self.tasks.wake_resource_waiters())
        self.tasks.complete(first["id"], {"verified": True})
        woken = self.tasks.wake_resource_waiters()
        self.assertEqual(woken["id"], second["id"])
        self.assertEqual(woken["status"], "queued")

    def test_emergency_stop_blocks_new_reservations(self):
        task = self.heavy("first")
        with self.database.get_connection() as conn:
            conn.execute(
                "INSERT INTO runtime_state(key,value_json,updated_at) VALUES(?,?,?)",
                ("runtime_emergency_stop", json.dumps({"stop_id": "test"}), 1.0),
            )
            conn.commit()
        result = self.admission.acquire(task["id"], "local", allow_queued=True)
        self.assertFalse(result["acquired"])
        self.assertEqual(result["reason"], "emergency_stop")

    def test_corrupt_slot_record_fails_closed(self):
        first = self.heavy("first")
        second = self.heavy("second")
        with self.database.get_connection() as conn:
            conn.execute(
                "INSERT INTO runtime_state(key,value_json,updated_at) VALUES(?,?,?)",
                (SLOT_KEY, "{invalid", 1.0),
            )
            conn.commit()
        result = self.admission.acquire(first["id"], "local", allow_queued=True)
        self.assertFalse(result["acquired"])
        self.assertEqual(result["reason"], "slot_record_invalid")
        self.assertFalse(self.admission.acquire(second["id"], "dt1", allow_queued=True)["acquired"])

    def test_recovery_retry_transfers_same_task_slot_only(self):
        task = self.heavy("first")
        self.tasks.transition_task(task["id"], "leased")
        self.assertTrue(self.admission.acquire(task["id"], "dt1")["acquired"])
        self.tasks.transition_task(task["id"], "RECOVERY_REQUIRED")
        self.tasks.transition_task(task["id"], "queued")
        result = self.admission.acquire(task["id"], "laptop2", allow_queued=True)
        self.assertTrue(result["acquired"])
        other = self.heavy("other")
        self.assertFalse(self.admission.acquire(other["id"], "local", allow_queued=True)["acquired"])


if __name__ == "__main__":
    unittest.main()
