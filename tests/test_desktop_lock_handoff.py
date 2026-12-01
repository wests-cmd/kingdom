"""Keep every desktop package build on an audited lockfile."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def job_block(text: str, name: str) -> str:
    match = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, f"missing workflow job: {name}"
    return match.group(1)


def test_native_matrix_downloads_the_exact_audited_lock_before_npm_ci():
    workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    refresh = job_block(workflow, "refresh-desktop-lockfile")
    identity = job_block(workflow, "identity")
    native = job_block(workflow, "native-build")
    assert "name: kingdom-desktop-lock-refresh" in refresh
    assert "desktop/package-lock.json" in refresh
    upload = refresh[refresh.index("actions/upload-artifact@v4"):]
    assert "path: desktop/package-lock.json" in upload
    assert "desktop-audit.json" not in upload
    assert "desktop-lock-refresh.txt" not in upload
    assert "desktop-dependency-tree.txt" not in upload
    assert "name: kingdom-desktop-lock-refresh" in identity
    download = native.index("actions/download-artifact@v4")
    assert "name: kingdom-desktop-lock-refresh" in native[download:download + 300]
    assert "path: desktop" in native[download:download + 300]
    assert download < native.index("npm --prefix desktop ci")


def test_legacy_ci_desktop_package_refreshes_and_audits_before_clean_install():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    package = job_block(workflow, "build-desktop-release")
    refresh = package.index("npm install --package-lock-only")
    audit_fix = package.index("npm audit fix --package-lock-only")
    audit = package.index("npm audit --audit-level=moderate")
    clean_install = package.index("npm ci", audit)
    assert refresh < audit_fix < audit < clean_install
