"""Acceptance tests for deterministic, model-free text analysis.

These run Kingdom's real native tool/runtime path. They fail if the task falls
through to model inference or if its output differs from an independent oracle.
"""
import asyncio
import hashlib
import re

import pytest

from backend.models.service import ModelService
from backend.runtime.engine import RuntimeEngine
from backend.runtime.execution import execute_request, verify_request_result


def _forbid_model(*_args, **_kwargs):
    raise AssertionError("Built-in text analysis must not call model inference")


async def _wait_for_task(engine, task_id, timeout=5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        current = engine.tasks.get(task_id)
        if current and current.get("status") in {"completed", "failed", "cancelled"}:
            return current
        await asyncio.sleep(0.01)
    raise TimeoutError(f"Task {task_id} did not finish within {timeout}s")


@pytest.mark.asyncio
async def test_builtin_text_analysis_runs_without_model_provider(monkeypatch):
    monkeypatch.setattr(ModelService, "generate", _forbid_model)
    engine = RuntimeEngine()
    engine.tasks.clear()
    text = "Kingdom offline analysis: café 東京\nsecond line"
    task = engine.submit_task(
        "Analyze this supplied text",
        {
            "source": "acceptance-test",
            "tool": "text.analyze@1.0.0",
            "tool_parameters": {"text": text},
        },
    )
    await engine.start()
    try:
        completed = await _wait_for_task(engine, task["id"])
        assert completed["status"] == "completed"
        result = completed["result"]["results"][0]
        assert result["verification"]["state"] == "VERIFIED"
        assert result["outcome"]["output"]["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    finally:
        await engine.stop()


def test_builtin_text_analysis_matches_independent_reference(monkeypatch):
    monkeypatch.setattr(ModelService, "generate", _forbid_model)
    text = "alpha βeta 東京\nline two\n"
    task = {
        "id": "acceptance-unicode-text-analysis",
        "prompt": "Analyze supplied text",
        "metadata": {
            "tool": "text.analyze@1.0.0",
            "tool_parameters": {"text": text},
        },
    }
    result = execute_request(task, ["compute"])
    verification = verify_request_result(task, result, allow_local_model=False)

    # Independent oracle: stdlib functions, not Kingdom's private _analyze handler.
    expected = {
        "characters": len(text),
        "words": len(re.findall(r"\\w+", text)),
        "lines": len(text.splitlines()),
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }
    assert result["kind"] == "native_tool"
    assert result["output"] == expected
    assert verification["state"] == "VERIFIED"
