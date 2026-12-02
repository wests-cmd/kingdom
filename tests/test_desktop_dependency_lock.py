import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_stable_desktop_tar_override_matches_the_committed_lock():
    package = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((ROOT / "desktop" / "package-lock.json").read_text(encoding="utf-8"))

    assert package["overrides"]["tar"] == "8.0.4"
    assert lock["packages"]["node_modules/tar"]["version"] == "8.0.4"
    assert lock["packages"][""]["version"] == package["version"]
    assert lock["version"] == package["version"]
    assert lock["packages"]["node_modules/tar"]["resolved"] == "https://registry.npmjs.org/tar/-/tar-8.0.4.tgz"
    assert lock["packages"]["node_modules/tar"]["integrity"]
