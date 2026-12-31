"""Guard the native backend smoke script cleanup behavior."""
import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_native_backend_smoke_script_parses_and_kills_windows_process_tree():
    script = ROOT / "scripts" / "smoke_native_backend.py"
    tree = ast.parse(script.read_text(encoding="utf-8"), filename=str(script))

    windows_cleanup = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.If)
            and ast.unparse(node.test) == "sys.platform == 'win32'"
        ),
        None,
    )
    assert windows_cleanup is not None, "Windows cleanup must be explicit"
    assert not any(
        isinstance(node, ast.Call) and ast.unparse(node.func) == "process.poll"
        for node in ast.walk(windows_cleanup.test)
    ), "Windows process-tree cleanup must not depend on the parent still running"

    taskkill = next(
        (
            node
            for node in ast.walk(windows_cleanup)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) == "subprocess.run"
            and node.args
            and isinstance(node.args[0], ast.List)
            and node.args[0].elts
            and isinstance(node.args[0].elts[0], ast.Constant)
            and node.args[0].elts[0].value == "taskkill"
        ),
        None,
    )
    assert taskkill is not None, "Windows cleanup must terminate the process tree"
    assert {elt.value for elt in taskkill.args[0].elts if isinstance(elt, ast.Constant)} >= {
        "taskkill", "/T", "/F"
    }


def test_native_backend_smoke_waits_for_listener_shutdown():
    script = ROOT / "scripts" / "smoke_native_backend.py"
    tree = ast.parse(script.read_text(encoding="utf-8"), filename=str(script))
    shutdown_loop = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.While)
            and ast.unparse(node.test) == "time.monotonic() < shutdown_deadline"
        ),
        None,
    )
    assert shutdown_loop is not None, "native smoke cleanup must poll the listener"
    assert shutdown_loop.orelse, "native smoke cleanup must fail if the listener stays open"
