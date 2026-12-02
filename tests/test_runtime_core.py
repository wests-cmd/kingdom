from tests.auth_support import owner_client
import asyncio
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.main import app
from backend.memory.service import MemoryService
from backend.runtime.engine import RuntimeEngine
from backend.state import STATE


async def wait_for_task_completion(engine: RuntimeEngine, task_id: str, timeout: float = 5.0) -> dict:
    start_time = asyncio.get_running_loop().time()
    while asyncio.get_running_loop().time() - start_time < timeout:
        task = engine.tasks.get(task_id)
        if task and task.get("status") in ["completed", "failed", "cancelled"]:
            return task
        await asyncio.sleep(0.01)
    raise TimeoutError(f"Task {task_id} did not complete within {timeout}s timeout")


async def wait_for_task_event(engine: RuntimeEngine, event_type: str, task_id: str, timeout: float = 5.0) -> dict:
    """Wait for the durable task event after its database state becomes terminal."""
    start_time = asyncio.get_running_loop().time()
    while asyncio.get_running_loop().time() - start_time < timeout:
        for event in engine.events.history(50):
            if event.get("type") == event_type and event.get("task_id") == task_id:
                return event
        await asyncio.sleep(0.01)
    raise TimeoutError(f"Task {task_id} event {event_type} was not observed within {timeout}s timeout")


class RuntimeCoreTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = RuntimeEngine()
        self.engine.tasks.clear()

    async def test_lifecycle_and_task_completion_emit_events(self):
        engine = self.engine
        task = engine.submit_task("research resilient distributed systems", {"source": "test", "tool": "text.analyze@1.0.0"})
        self.assertEqual(task["status"], "queued")
        await engine.start()
        completed = await wait_for_task_completion(engine, task["id"], timeout=5.0)
        self.assertIsNotNone(completed)
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["result"]["results"][0]["knight"], "researcher")
        self.assertEqual(completed["result"]["results"][0]["outcome"]["output"]["words"], 4)
        self.assertEqual(completed["result"]["results"][0]["verification"]["state"], "VERIFIED")
        self.assertTrue(engine.status()["running"])
        # The task row is committed before RuntimeEngine publishes its terminal event.
        # Wait for both instead of racing the database poll against event publication.
        event = await wait_for_task_event(engine, "task.completed", task["id"], timeout=5.0)
        self.assertEqual(event["data"]["id"], task["id"])
        self.assertEqual(event["data"]["status"], "completed")
        history = engine.events.history(50)
        knight_positions = [
            index for index, item in enumerate(history)
            if item.get("type") == "knight.completed"
            and item.get("data", {}).get("task_id") == task["id"]
        ]
        task_positions = [
            index for index, item in enumerate(history)
            if item.get("type") == "task.completed" and item.get("task_id") == task["id"]
        ]
        self.assertTrue(knight_positions, "The Knight completion event must be observed")
        self.assertTrue(task_positions, "The durable task completion event must be published")
        self.assertLess(max(knight_positions), max(task_positions))
        await engine.stop()
        self.assertFalse(engine.status()["running"])

    async def test_swarm_decomposes_and_executes_subtasks(self):
        engine = self.engine
        task = engine.submit_task("coordinate", {"subtasks": ["code a test", "research an option"], "tool": "text.analyze@1.0.0"})
        await engine.start()

        completed = await wait_for_task_completion(engine, task["id"], timeout=5.0)
        self.assertEqual(completed["status"], "completed")
        self.assertEqual([result["knight"] for result in completed["result"]["results"]], ["coder", "researcher"])
        event_types = [event["type"] for event in engine.events.history(20)]
        self.assertIn("swarm.planned", event_types)
        self.assertIn("knight.completed", event_types)
        await engine.stop()

    async def test_only_queued_tasks_can_be_cancelled(self):
        engine = self.engine
        task = engine.submit_task("code a status page")
        cancelled = engine.cancel_task(task["id"])
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(engine.tasks.counts()["cancelled"], 1)

    async def test_failed_task_is_requeued_until_its_attempt_limit(self):
        engine = self.engine
        task = engine.submit_task("retry this", {"max_attempts": 2})
        running = engine.tasks.claim_next()

        requeued = engine.tasks.retry_or_fail(running["id"], "temporary failure")
        self.assertEqual(requeued["status"], "queued")
        self.assertEqual(requeued["attempt"], 1)

        running = engine.tasks.claim_next()
        failed = engine.tasks.retry_or_fail(running["id"], "permanent failure")
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["attempt"], 2)


class RuntimeApiTests(unittest.TestCase):
    def test_task_api_and_websocket_snapshot(self):
        client = owner_client(app)
        response = client.post("/tasks", json={"prompt": "code a health check"})

        self.assertEqual(response.status_code, 201)
        task_id = response.json()["id"]
        self.assertEqual(client.get(f"/tasks/{task_id}").json()["status"], "queued")

        websocket = client.websocket_connect("/ws")
        websocket.__enter__()
        try:
            snapshot = websocket.receive_json()
            self.assertEqual(snapshot["type"], "runtime.snapshot")
            self.assertEqual(snapshot["data"]["version"], "v1TAS")
            self.assertEqual(snapshot["data"]["release_version"], STATE["version"])
            self.assertEqual(snapshot["data"]["protocol"], {"major": 1, "minor": 4})
            self.assertIn("filesystem.read", snapshot["data"]["capabilities"])
        finally:
            websocket.__exit__(None, None, None)

    def test_mode_api_rejects_unknown_modes(self):
        client = owner_client(app)
        self.assertEqual(client.put("/mode", json={"mode": "burst"}).json(), {"mode": "burst"})
        self.assertEqual(client.put("/mode", json={"mode": "unknown"}).status_code, 422)

    def test_knights_api_exposes_live_registry(self):
        response = owner_client(app).get("/knights")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["knights"][0]["name"], "planner")

    def test_model_api_is_explicit_when_no_provider_is_configured(self):
        from unittest.mock import patch
        from backend.api import engine
        client = owner_client(app)
        # A developer machine can have real saved profiles. This case explicitly
        # tests the absent-provider configuration without contacting that model.
        with patch('backend.models.profiles.ModelProfiles.list', return_value=[]), patch.object(engine.models, 'default_provider', 'disabled'):
            response = client.post("/models/generate", json={"prompt": "hello"})
            self.assertEqual(response.status_code, 503)
            self.assertIn("No model provider", response.json()["detail"])
            self.assertEqual(client.post("/models/stream", json={"prompt": "hello"}).status_code, 503)


class MemoryServiceTests(unittest.TestCase):
    def test_memory_persists_graph_and_searches(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryService(directory)
            entry = memory.add("resilient distributed runtime", {"source": "test", "tool": "text.analyze@1.0.0"})
            restored = MemoryService(directory)

            self.assertEqual(restored.search("distributed")[0]["id"], entry["id"])
            self.assertEqual(restored.graph()["nodes"][0]["id"], entry["id"])


if __name__ == "__main__":
    unittest.main()
