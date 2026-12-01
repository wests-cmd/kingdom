#!/usr/bin/env python3
"""Refresh, audit, and safely hand off the native desktop npm lockfile."""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DESKTOP = ROOT / "desktop"
DEFAULT_ARTIFACT = ROOT / "desktop-lock-refresh"


def _run_npm(args: list[str], desktop_dir: Path, *, npm_binary: str = "npm",
             check: bool = True) -> subprocess.CompletedProcess[str]:
    command = [npm_binary, *args]
    print("+ " + " ".join(command), flush=True)
    result = subprocess.run(
        command, cwd=desktop_dir, text=True, capture_output=True, check=False
    )
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")
    if check and result.returncode:
        raise RuntimeError(
            f"npm {' '.join(args)} failed with exit code {result.returncode}"
        )
    return result


def _read_lock_metadata(desktop_dir: Path) -> tuple[bytes, str, str, str]:
    package_path = desktop_dir / "package.json"
    lock_path = desktop_dir / "package-lock.json"
    if not package_path.is_file() or not lock_path.is_file():
        raise RuntimeError("Desktop package.json and package-lock.json are required.")

    package = json.loads(package_path.read_text(encoding="utf-8"))
    lock_bytes = lock_path.read_bytes()
    lock = json.loads(lock_bytes)
    if package.get("name") != lock.get("name") or package.get("version") != lock.get("version"):
        raise RuntimeError("Desktop package and lock name/version do not match.")

    packages = lock.get("packages")
    if not isinstance(packages, dict):
        raise RuntimeError("Desktop lockfile has no package inventory.")

    tree_lines: list[str] = []
    for name in ("tar", "yallist", "minimatch", "glob", "uuid"):
        root_path = f"node_modules/{name}"
        matches = sorted(
            (path, entry.get("version"))
            for path, entry in packages.items()
            if path == root_path or path.endswith(f"/{name}")
        )
        if not matches:
            tree_lines.append(f"{name}: absent")
        else:
            tree_lines.extend(f"{path}: {version or 'unknown'}" for path, version in matches)

    return (
        lock_bytes,
        hashlib.sha256(lock_bytes).hexdigest(),
        "\n".join(tree_lines) + "\n",
        str(package.get("version", "")),
    )


def refresh(
    desktop_dir: Path = DEFAULT_DESKTOP,
    artifact_dir: Path = DEFAULT_ARTIFACT,
    *,
    npm_binary: str = "npm",
) -> str:
    """Resolve and audit the lock in-place, then create a run-scoped handoff."""
    desktop_dir = Path(desktop_dir).resolve()
    artifact_dir = Path(artifact_dir).resolve()
    if artifact_dir == desktop_dir or desktop_dir in artifact_dir.parents:
        raise RuntimeError("Desktop lock artifact directory must be outside desktop/.")

    if artifact_dir.exists():
        shutil.rmtree(artifact_dir)
    artifact_dir.mkdir(parents=True)

    _run_npm(
        ["install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"],
        desktop_dir,
        npm_binary=npm_binary,
    )
    audit_fix = _run_npm(
        ["audit", "fix", "--package-lock-only", "--ignore-scripts", "--no-fund"],
        desktop_dir,
        npm_binary=npm_binary,
        check=False,
    )
    audit = _run_npm(
        ["audit", "--audit-level=moderate", "--json"],
        desktop_dir,
        npm_binary=npm_binary,
        check=False,
    )

    (artifact_dir / "desktop-audit.json").write_text(
        audit.stdout or "{}", encoding="utf-8"
    )
    lock_bytes, digest, dependency_tree, _ = _read_lock_metadata(desktop_dir)
    (artifact_dir / "package-lock.json").write_bytes(lock_bytes)
    (artifact_dir / "desktop-lock-refresh.txt").write_text(
        f"npm_audit_fix_exit={audit_fix.returncode}\n{digest}  package-lock.json\n",
        encoding="utf-8",
    )
    (artifact_dir / "desktop-dependency-tree.txt").write_text(
        dependency_tree, encoding="utf-8"
    )

    if audit.returncode:
        raise RuntimeError(
            "Desktop npm audit failed at the moderate threshold; inspect "
            "desktop-lock-refresh/desktop-audit.json."
        )
    return digest


def apply(
    desktop_dir: Path = DEFAULT_DESKTOP,
    artifact_dir: Path = DEFAULT_ARTIFACT,
) -> str:
    """Verify the run-scoped lock artifact and copy only package-lock.json."""
    desktop_dir = Path(desktop_dir).resolve()
    artifact_dir = Path(artifact_dir).resolve()
    lock_path = artifact_dir / "package-lock.json"
    report_path = artifact_dir / "desktop-lock-refresh.txt"
    if not lock_path.is_file() or not report_path.is_file():
        raise RuntimeError("Audited desktop lock artifact is incomplete.")

    expected = None
    for line in report_path.read_text(encoding="utf-8").splitlines():
        fields = line.split()
        if (
            len(fields) == 2
            and fields[1] == "package-lock.json"
            and len(fields[0]) == 64
            and all(char in "0123456789abcdef" for char in fields[0])
        ):
            expected = fields[0]
            break
    if expected is None:
        raise RuntimeError("Audited desktop lock checksum record is missing.")

    lock_bytes = lock_path.read_bytes()
    actual = hashlib.sha256(lock_bytes).hexdigest()
    if actual != expected:
        raise RuntimeError("Audited desktop lock checksum mismatch.")

    package = json.loads((desktop_dir / "package.json").read_text(encoding="utf-8"))
    lock = json.loads(lock_bytes)
    if package.get("name") != lock.get("name") or package.get("version") != lock.get("version"):
        raise RuntimeError("Audited desktop lock does not match package.json.")

    (desktop_dir / "package-lock.json").write_bytes(lock_bytes)
    return actual


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("refresh", "apply"))
    parser.add_argument("--desktop-dir", type=Path, default=DEFAULT_DESKTOP)
    parser.add_argument("--artifact-dir", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--npm-binary", default="npm")
    args = parser.parse_args()
    if args.action == "refresh":
        digest = refresh(args.desktop_dir, args.artifact_dir, npm_binary=args.npm_binary)
        print(f"Audited desktop lock SHA-256: {digest}")
    else:
        digest = apply(args.desktop_dir, args.artifact_dir)
        print(f"Applied audited desktop lock SHA-256: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
