"""Guard the native backend smoke script against broken cleanup syntax."""
import ast
from pathlib import Path


def test_native_backend_smoke_script_parses_and_checks_listener_shutdown():
    script = Path(__file__).resolve().parents[1] / "scripts" / "smoke_native_backend.py"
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
