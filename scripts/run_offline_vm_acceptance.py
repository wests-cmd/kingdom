#!/usr/bin/env python3
"""Run the packaged Kingdom offline acceptance slice inside a disconnected Linux VM.

The VM, repository checkout, dependencies, and release artifacts must be prepared
before the VM's virtual network adapter is disabled. This script will not fetch
packages, models, dependencies, or other resources from the network.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from typing import Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
PYTEST_FILES = [
    "tests/test_api.py",
    "tests/test_installation_lifecycle.py",
    "tests/test_local_startup_access.py",
    "tests/test_runtime_start_intent.py",
    "tests/test_builtin_offline_analysis.py",
    "tests/test_execution_policy.py",
    "tests/test_auto_model_selection.py",
    "tests/test_native_peer_analysis.py",
    "tests/test_cluster_missions.py",
    "tests/test_cluster_recovery.py",
    "tests/test_peer_endpoints_security.py",
    "tests/test_mesh_destination_policy.py",
    "tests/test_atomic_mesh_heartbeat.py",
    "tests/test_heartbeat_reconnect_state.py",
    "tests/test_sqlite_wal_concurrency.py",
    "tests/test_system_updater_and_migrations.py",
    "tests/test_release_installation_contract.py",
    "tests/test_release_artifact_integrity.py",
    "tests/test_desktop_packaging_and_supervision.py",
    "tests/test_task_timeline_visibility.py",
    "tests/test_model_offloading.py",
    "tests/test_web_app_install.py",
    "tests/test_completion_evidence.py",
    "tests/unit/test_tasks.py",
    "tests/unit/test_memory.py",
    "tests/unit/test_tool_engine.py",
]


def validate_offline_preconditions(
    links: Sequence[Mapping[str, object]],
    ipv4_default_routes: str,
    ipv6_default_routes: str,
    environ: Mapping[str, str],
) -> list[str]:
    """Return violations; loopback is allowed, every other interface must be down."""
    errors: list[str] = []
    names = {str(link.get("ifname", "")) for link in links}
    if "lo" not in names:
        errors.append("loopback interface 'lo' was not found")
    for link in links:
        name = str(link.get("ifname", ""))
        if name == "lo":
            continue
        flags = {str(flag).upper() for flag in link.get("flags", [])}  # type: ignore[arg-type]
        operstate = str(link.get("operstate", "")).upper()
        if "UP" in flags or operstate == "UP":
            errors.append(f"non-loopback interface is active: {name or '<unnamed>'}")
    if any(line.strip().startswith("default ") or line.strip() == "default"
           for line in ipv4_default_routes.splitlines() if line.strip()):
        errors.append("IPv4 default route exists")
    if any(line.strip().startswith("default ") or line.strip() == "default"
           for line in ipv6_default_routes.splitlines() if line.strip()):
        errors.append("IPv6 default route exists")
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                "http_proxy", "https_proxy", "all_proxy"):
        if environ.get(key, "").strip():
            errors.append(f"proxy environment variable is set: {key}")
    return errors


def _run(command: Sequence[str], *, cwd: Path, timeout: int) -> dict[str, object]:
    result = subprocess.run(
        list(command), cwd=cwd, text=True, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, timeout=timeout, check=False,
    )
    return {
        "command": list(command),
        "returncode": result.returncode,
        "status": "PASS" if result.returncode == 0 else "FAIL",
        "output": result.stdout,
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _memory_total_bytes() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _preflight(root: Path, expected_commit: str | None) -> tuple[list[str], dict[str, object]]:
    errors: list[str] = []
    facts: dict[str, object] = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "memory_total_bytes": _memory_total_bytes(),
    }
    if platform.system() != "Linux":
        errors.append("the offline VM acceptance runner supports Linux guests only")
    if Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        errors.append("container detected; this gate requires a real VM, not Docker")
    detector = shutil.which("systemd-detect-virt")
    if not detector:
        errors.append("systemd-detect-virt is required to confirm the guest is virtualized")
    else:
        virt = subprocess.run([detector, "--vm"], text=True, capture_output=True, check=False)
        facts["virtualization"] = virt.stdout.strip() or "unknown"
        if virt.returncode != 0 or not virt.stdout.strip() or virt.stdout.strip() == "none":
            errors.append("systemd-detect-virt did not identify a VM guest")
    ip = shutil.which("ip")
    if not ip:
        errors.append("iproute2 'ip' command is required")
    else:
        links_result = subprocess.run([ip, "-json", "link", "show"], text=True,
                                      capture_output=True, check=False)
        v4_result = subprocess.run([ip, "-4", "route", "show", "default"], text=True,
                                   capture_output=True, check=False)
        v6_result = subprocess.run([ip, "-6", "route", "show", "default"], text=True,
                                   capture_output=True, check=False)
        if links_result.returncode != 0 or v4_result.returncode != 0 or v6_result.returncode != 0:
            errors.append("could not inspect all network interfaces and default routes")
        else:
            try:
                links = json.loads(links_result.stdout)
                if not isinstance(links, list):
                    raise ValueError("link inventory is not a list")
                facts["non_loopback_interface_count"] = sum(
                    1 for link in links if link.get("ifname") != "lo"
                )
                errors.extend(validate_offline_preconditions(
                    links, v4_result.stdout, v6_result.stdout, os.environ
                ))
            except (json.JSONDecodeError, ValueError, AttributeError) as error:
                errors.append(f"could not parse network isolation state: {error}")
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, text=True,
                                capture_output=True, check=True).stdout.strip()
        facts["source_sha"] = commit
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=normal"],
                               cwd=root, text=True, capture_output=True, check=True).stdout
        if dirty.strip():
            errors.append("working tree is not clean; use a clean checkout for attributable evidence")
        if expected_commit and commit != expected_commit:
            errors.append(f"source SHA mismatch: expected {expected_commit}, got {commit}")
    except (OSError, subprocess.CalledProcessError) as error:
        errors.append(f"could not establish exact source revision: {error}")
    return errors, facts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-commit", help="Optional exact 40-character source SHA")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence" / "offline-vm-acceptance.json")
    args = parser.parse_args(argv)

    output = args.output if args.output.is_absolute() else (ROOT / args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    log_path = output.with_suffix(".log")
    report: dict[str, object] = {
        "plan_id": "KINGDOM-OFFLINE-LINUX-VM",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "BLOCKED",
        "scope": "single disconnected Linux VM; packaged AppImage smoke plus focused offline pytest set",
        "steps": [],
    }

    errors, facts = _preflight(ROOT, args.expected_commit)
    report["environment"] = facts
    report["preflight_errors"] = errors
    if errors:
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        log_path.write_text("BLOCKED: offline VM preflight failed\n" +
                            "\n".join(f"- {error}" for error in errors) + "\n", encoding="utf-8")
        print("OFFLINE VM ACCEPTANCE BLOCKED: " + "; ".join(errors), file=sys.stderr)
        print(f"Report: {output}")
        return 2

    try:
        version_run = _run([sys.executable, "scripts/validate_version.py", "--print-version"],
                           cwd=ROOT, timeout=30)
        report["steps"].append({"name": "resolve release version", **version_run})
        if version_run["returncode"] != 0:
            raise RuntimeError("could not resolve Kingdom release version")
        version = str(version_run["output"]).strip().splitlines()[-1]
        appimage = ROOT / "desktop" / "dist" / f"Kingdom-{version}.AppImage"
        deb = ROOT / "desktop" / "dist" / f"kingdom-desktop_{version}_amd64.deb"
        required_tools = ("xvfb-run", "dpkg-deb")
        for tool in required_tools:
            if not shutil.which(tool):
                errors.append(f"required offline VM tool is missing: {tool}")
        for artifact in (appimage, deb):
            if not artifact.is_file():
                errors.append(f"pre-staged release artifact is missing: {artifact.relative_to(ROOT)}")
        if errors:
            report["status"] = "BLOCKED"
            report["preflight_errors"] = errors
            report["finished_at"] = datetime.now(timezone.utc).isoformat()
            output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            log_path.write_text("BLOCKED: release artifacts/tools unavailable\n" +
                                "\n".join(f"- {error}" for error in errors) + "\n", encoding="utf-8")
            print("OFFLINE VM ACCEPTANCE BLOCKED: " + "; ".join(errors), file=sys.stderr)
            print(f"Report: {output}")
            return 2
        report["artifacts"] = [
            {"path": str(path.relative_to(ROOT)), "size_bytes": path.stat().st_size,
             "sha256": _sha256(path)}
            for path in (appimage, deb)
        ]
        (ROOT / "evidence").mkdir(exist_ok=True)
        steps: list[dict[str, object]] = report["steps"]  # type: ignore[assignment]
        smoke = _run([sys.executable, "scripts/smoke_native_installer.py", "linux"],
                     cwd=ROOT, timeout=360)
        smoke["name"] = "run packaged Linux AppImage/DEB smoke"
        steps.append(smoke)

        pytest_command = [sys.executable, "-m", "pytest", "-q", *PYTEST_FILES]
        tests = _run(pytest_command, cwd=ROOT, timeout=1200)
        tests["name"] = "run focused offline regression suite"
        steps.append(tests)

        log_text = []
        for step in steps:
            log_text.append(f"## {step.get('name')}\n$ " +
                            " ".join(str(part) for part in step.get("command", [])) +
                            f"\n{step.get('output', '')}\n")
        log_path.write_text("\n".join(log_text), encoding="utf-8")
        report["log_sha256"] = _sha256(log_path)
        report["status"] = "PASS" if all(step.get("returncode") == 0 for step in steps) else "FAIL"
    except (OSError, subprocess.TimeoutExpired, RuntimeError, IndexError) as error:
        report["status"] = "FAIL"
        report["runner_error"] = str(error)
        log_path.write_text(f"RUNNER ERROR: {error}\n", encoding="utf-8")
        report["log_sha256"] = _sha256(log_path)

    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"OFFLINE VM ACCEPTANCE {report['status']}: {output}")
    print(f"Detailed log: {log_path}")
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
