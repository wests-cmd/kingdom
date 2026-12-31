import unittest
import json
import sqlite3
from backend.memory.persistence import MemoryStore

import tempfile
from backend.memory.service import MemoryService

class TestMemoryStore(unittest.TestCase):

    def setUp(self):
        self.store = MemoryStore()

    def test_memory_add_and_search(self):
        rec = self.store.add_memory("Unique secret codebase architecture note", metadata={"category": "audit"})
        self.assertIsNotNone(rec["id"])

        results = self.store.search_memory("codebase architecture")
        self.assertTrue(len(results) >= 1)
        self.assertIn("Unique secret codebase", results[0]["content"])

class TestMemoryServiceCachedSearch(unittest.TestCase):

    def test_memory_service_search_uses_word_cache(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            service = MemoryService(data_dir=tmp_dir)
            entry1 = service.add("Analysis of autonomous swarm intelligence and task routing")
            entry2 = service.add("Security audit of zero trust prompt firewall rules")

            # First search populates word cache
            res1 = service.search("swarm intelligence", limit=5)
            self.assertEqual(len(res1), 1)
            self.assertEqual(res1[0]["id"], entry1["id"])
            self.assertIn(entry1["id"], service._word_cache)
            self.assertIn(entry2["id"], service._word_cache)

            # Second search uses cached word sets
            res2 = service.search("zero trust security", limit=5)
            self.assertEqual(len(res2), 1)
            self.assertEqual(res2[0]["id"], entry2["id"])

    def test_search_returns_detached_copies_and_prevents_stale_cache(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            service = MemoryService(data_dir=tmp_dir)
            service.add("alpha")

            # Search returns detached object
            search_res = service.search("alpha")
            self.assertEqual(len(search_res), 1)
            self.assertEqual(search_res[0]["content"], "alpha")

            # Modifying returned search object does not mutate internal service state
            search_res[0]["content"] = "beta"

            # Subsequent search for alpha still matches internal state
            subsequent_alpha = service.search("alpha")
            self.assertEqual(len(subsequent_alpha), 1)
            self.assertEqual(subsequent_alpha[0]["content"], "alpha")

            # Search for beta yields no matches
            subsequent_beta = service.search("beta")
            self.assertEqual(len(subsequent_beta), 0)

if __name__ == "__main__":
    unittest.main()


class TestMemoryServiceDelete(unittest.TestCase):

    def test_delete_removes_memory_graph_timeline_cache_and_survives_reload(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            service = MemoryService(data_dir=tmp_dir)
            removed = service.add("alpha secret memory")
            retained = service.add("beta retained memory")
            service.search("alpha secret")
            self.assertIn(removed["id"], service._word_cache)

            with service.db.get_connection() as conn:
                row = conn.execute(
                    "SELECT value_json FROM runtime_state WHERE key='memory:graph'"
                ).fetchone()
                state = json.loads(row[0])
                state["graph"]["edges"] = [
                    {"source": removed["id"], "target": retained["id"]},
                    {"source": retained["id"], "target": removed["id"]},
                    {"source": retained["id"], "target": "unrelated"},
                ]
                conn.execute(
                    "UPDATE runtime_state SET value_json=?,updated_at=? WHERE key='memory:graph'",
                    (json.dumps(state), 1.0),
                )
                conn.commit()
            service._state = state

            self.assertTrue(service.delete(removed["id"]))
            self.assertNotIn(removed["id"], service._word_cache)
            self.assertEqual([e["id"] for e in service.entries()], [retained["id"]])
            graph = service.graph()
            self.assertEqual([n["id"] for n in graph["nodes"]], [retained["id"]])
            self.assertEqual(graph["edges"], [{"source": retained["id"], "target": "unrelated"}])
            self.assertTrue(all(t["entry_id"] != removed["id"] for t in service._state["timeline"]))

            reloaded = MemoryService(data_dir=tmp_dir)
            self.assertEqual([e["id"] for e in reloaded.entries()], [retained["id"]])
            self.assertNotIn(removed["id"], [n["id"] for n in reloaded.graph()["nodes"]])
            self.assertFalse(reloaded.search("alpha secret"))

    def test_delete_missing_entry_is_idempotently_false(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            service = MemoryService(data_dir=tmp_dir)
            self.assertFalse(service.delete("does-not-exist"))

    def test_delete_persistence_failure_rolls_back_database_state_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            service = MemoryService(data_dir=tmp_dir)
            entry = service.add("rollback sensitive memory")
            service.search("rollback sensitive")
            self.assertIn(entry["id"], service._word_cache)

            with service.db.get_connection() as conn:
                conn.execute(
                    "CREATE TRIGGER reject_memory_graph_update "
                    "BEFORE UPDATE ON runtime_state "
                    "WHEN OLD.key='memory:graph' "
                    "BEGIN SELECT RAISE(ABORT, 'injected delete persistence failure'); END"
                )
                conn.commit()

            with self.assertRaises(sqlite3.IntegrityError):
                service.delete(entry["id"])

            self.assertIn(entry["id"], [e["id"] for e in service.entries()])
            self.assertIn(entry["id"], service._word_cache)
            reloaded = MemoryService(data_dir=tmp_dir)
            self.assertIn(entry["id"], [e["id"] for e in reloaded.entries()])
