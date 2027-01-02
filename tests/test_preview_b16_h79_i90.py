"""Regression tests for preview acceptance fixes B-16, H-79, and I-90."""
import json, sqlite3, tempfile
from threading import RLock
from types import SimpleNamespace
import pytest
from backend.runtime.execution import _analyze
from backend.runtime.engine import RuntimeEngine
from backend.memory.service import MemoryService

@pytest.mark.parametrize(("sample", "expected"), [
    ("नमस्ते दुनिया", 2), ("नमस्ते, दुनिया!", 2), ("hello,world!", 2),
    ("Привет,мир!", 2), ("مرحبا بالعالم", 2), ("東京 大阪", 2),
    ("e\\u0301lan café", 2), ("👩‍💻 🐍", 0), ("state-of-the-art", 4), ("  !!! ... ", 0),
])
def test_builtin_analysis_counts_unicode_words(sample, expected):
    assert _analyze({"text": sample})["words"] == expected

@pytest.mark.parametrize("metrics", [
    None, {}, {"cpu_percent": 20}, {"memory_percent": 20},
    {"cpu_percent": 85, "memory_percent": 20}, {"cpu_percent": 20, "memory_percent": 85},
    {"cpu_percent": "high", "memory_percent": 20}, {"cpu_percent": float("nan"), "memory_percent": 20},
    {"cpu_percent": True, "memory_percent": 20},
])
def test_remote_dispatch_rejects_invalid_metrics_before_authorization(monkeypatch, metrics):
    task={"id":"resource-gate","status":"queued","assigned_knight":None,"metadata":{"tool":"text.analyze@1.0.0"}}
    events=[]
    engine=RuntimeEngine.__new__(RuntimeEngine)
    engine.dispatch_lock=RLock()
    engine.tasks=SimpleNamespace(repo=SimpleNamespace(get=lambda _id:task))
    engine.execution_policy=SimpleNamespace(get=lambda:{"level":1})
    engine.events=SimpleNamespace(publish=lambda name,payload:events.append((name,payload)))
    engine.authorize_task=lambda *_a,**_k:pytest.fail("resource admission must precede authorization")
    node=SimpleNamespace(connection_metadata={"load_metrics":metrics})
    monkeypatch.setattr("backend.cluster.node_registry.node_registry",SimpleNamespace(get_node=lambda _id:node))
    assert engine.dispatch_remote_task("resource-gate","worker-1","compute",object()) is None
    assert len(events)==1 and events[0][0]=="task.waiting_resources"

def test_memory_delete_is_durable_and_cleans_graph_timeline_and_cache():
    with tempfile.TemporaryDirectory() as directory:
        service=MemoryService(data_dir=directory)
        deleted=service.add("private alpha memory")
        retained=service.add("public beta memory")
        service.search("private alpha")
        with service.db.get_connection() as conn:
            row=conn.execute("SELECT value_json FROM runtime_state WHERE key='memory:graph'").fetchone()
            state=json.loads(row[0])
            state["graph"]["edges"]=[{"source":deleted["id"],"target":retained["id"]},
                {"source":retained["id"],"target":deleted["id"]},{"source":retained["id"],"target":"other"}]
            conn.execute("UPDATE runtime_state SET value_json=?,updated_at=? WHERE key='memory:graph'",
                         (json.dumps(state),1.0))
            conn.commit()
        service._state=state
        assert service.delete(deleted["id"]) is True
        assert deleted["id"] not in service._word_cache
        assert [x["id"] for x in service.entries()]==[retained["id"]]
        assert service.graph()["edges"]==[{"source":retained["id"],"target":"other"}]
        assert all(x["entry_id"]!=deleted["id"] for x in service._state["timeline"])
        reloaded=MemoryService(data_dir=directory)
        assert [x["id"] for x in reloaded.entries()]==[retained["id"]]
        assert not reloaded.search("private alpha")

def test_memory_delete_missing_returns_false():
    with tempfile.TemporaryDirectory() as directory:
        assert MemoryService(data_dir=directory).delete("missing") is False

def test_memory_delete_storage_failure_preserves_state_and_cache():
    with tempfile.TemporaryDirectory() as directory:
        service=MemoryService(data_dir=directory)
        entry=service.add("rollback protected memory")
        service.search("rollback protected")
        with service.db.get_connection() as conn:
            conn.execute("CREATE TRIGGER reject_memory_delete BEFORE UPDATE ON runtime_state "
                         "WHEN OLD.key='memory:graph' BEGIN SELECT RAISE(ABORT, 'injected failure'); END")
            conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            service.delete(entry["id"])
        assert entry["id"] in [x["id"] for x in service.entries()]
        assert entry["id"] in service._word_cache
        assert entry["id"] in [x["id"] for x in MemoryService(data_dir=directory).entries()]


def test_remote_dispatch_accepts_valid_metrics_and_reaches_approval_boundary(monkeypatch):
    task={"id":"resource-valid","status":"queued","assigned_knight":None,
          "metadata":{"tool":"custom.review@1.0.0"},"version":7}
    events=[]
    claimed={"task_id":"resource-valid","leased":True}
    engine=RuntimeEngine.__new__(RuntimeEngine)
    engine.dispatch_lock=RLock()
    engine.tasks=SimpleNamespace(
        repo=SimpleNamespace(get=lambda _id:task),
        claim_remote_atomically=lambda *args,**kwargs:claimed,
    )
    engine.execution_policy=SimpleNamespace(get=lambda:{"level":1})
    engine.events=SimpleNamespace(publish=lambda name,payload:events.append((name,payload)))
    engine.authorize_task=lambda *_a,**_k:{"authorized":True}
    node=SimpleNamespace(connection_metadata={"load_metrics":{"cpu_percent":84.9,"memory_percent":84.0,"power":None}})
    monkeypatch.setattr("backend.cluster.node_registry.node_registry",SimpleNamespace(get_node=lambda _id:node))
    monkeypatch.setattr("backend.cluster.power_policy.power_budget",lambda *_a,**_k:{"allowed":True})
    assert engine.dispatch_remote_task("resource-valid","worker-1","compute",object()) is claimed
    assert events==[]
