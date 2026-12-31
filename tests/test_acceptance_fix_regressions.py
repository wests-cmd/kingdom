"""Regression coverage for acceptance fixes B-16 and H-79."""

from threading import RLock
from types import SimpleNamespace

import pytest

from backend.runtime.execution import _analyze
from backend.runtime.engine import RuntimeEngine


@pytest.mark.parametrize(
    ("sample", "expected_words"),
    [
        ("नमस्ते दुनिया", 2),
        ("नमस्ते, दुनिया!", 2),
        ("hello,world!", 2),
        ("alpha beta gamma", 3),
        ("Привет,мир!", 2),
        ("مرحبا بالعالم", 2),
        ("東京 大阪", 2),
        ("e\u0301lan café", 2),
        ("  !!! ... ", 0),
        ("👩‍💻 🐍", 0),
        ("state-of-the-art", 4),
    ],
)
def test_builtin_text_analysis_counts_unicode_words_without_losing_punctuation(sample, expected_words):
    result = _analyze({"text": sample})
    assert result["words"] == expected_words


@pytest.mark.parametrize(
    ("tool", "metrics"),
    [
        ("text.analyze@1.0.0", {"cpu_percent": 85, "memory_percent": 10}),
        ("code.python.analyze@1.0.0", {"cpu_percent": 10, "memory_percent": 85}),
        ("custom.review@1.0.0", {"cpu_percent": "high", "memory_percent": 10}),
        ("text.analyze@1.0.0", {"cpu_percent": 10}),
        ("code.python.analyze@1.0.0", {}),
        ("custom.review@1.0.0", None),
        ("text.analyze@1.0.0", {"cpu_percent": -1, "memory_percent": 10}),
        ("code.python.analyze@1.0.0", {"cpu_percent": float("nan"), "memory_percent": 10}),
        ("custom.review@1.0.0", {"cpu_percent": True, "memory_percent": 10}),
    ],
)
def test_remote_dispatch_fails_closed_for_unknown_or_overloaded_load_metrics(monkeypatch, tool, metrics):
    task = {
        "id": "acceptance-resource-gate",
        "status": "queued",
        "assigned_knight": None,
        "metadata": {"tool": tool},
    }
    published = []
    engine = RuntimeEngine.__new__(RuntimeEngine)
    engine.dispatch_lock = RLock()
    engine.tasks = SimpleNamespace(repo=SimpleNamespace(get=lambda task_id: task if task_id == task["id"] else None))
    engine.execution_policy = SimpleNamespace(get=lambda: {"level": 1})
    engine.events = SimpleNamespace(publish=lambda event_name, data: published.append((event_name, data)))
    engine.authorize_task = lambda *_args, **_kwargs: pytest.fail("resource gate must run before task authorization")

    node = SimpleNamespace(connection_metadata={"load_metrics": metrics})
    registry = SimpleNamespace(get_node=lambda _node_id: node)
    monkeypatch.setattr("backend.cluster.node_registry.node_registry", registry)

    result = engine.dispatch_remote_task("acceptance-resource-gate", "worker-1", "compute", object())

    assert result is None
    assert len(published) == 1
    event_name, payload = published[0]
    assert event_name == "task.waiting_resources"
    assert payload["task_id"] == "acceptance-resource-gate"
    assert payload["node_id"] == "worker-1"


def test_remote_dispatch_accepts_valid_metrics_below_limit(monkeypatch):
    task = {
        "id": "acceptance-resource-under-limit",
        "status": "queued",
        "assigned_knight": None,
        "metadata": {"tool": "custom.review@1.0.0"},
    }
    published = []
    engine = RuntimeEngine.__new__(RuntimeEngine)
    engine.dispatch_lock = RLock()
    engine.tasks = SimpleNamespace(repo=SimpleNamespace(get=lambda task_id: task if task_id == task["id"] else None))
    engine.execution_policy = SimpleNamespace(get=lambda: {"level": 1})
    engine.events = SimpleNamespace(publish=lambda event_name, data: published.append((event_name, data)))
    node = SimpleNamespace(connection_metadata={"load_metrics": {"cpu_percent": 84.9, "memory_percent": 84}})
    monkeypatch.setattr("backend.cluster.node_registry.node_registry", SimpleNamespace(get_node=lambda _node_id: node))
    monkeypatch.setattr("backend.cluster.power_policy.power_budget", lambda *_args, **_kwargs: {"allowed": False})

    assert engine.dispatch_remote_task("acceptance-resource-under-limit", "worker-1", "compute", object()) is None
    assert published == [("task.waiting_power", {"task_id": "acceptance-resource-under-limit", "node_id": "worker-1"})]
