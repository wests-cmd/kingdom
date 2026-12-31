import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def test_stable_desktop_tar_override_matches_the_committed_lock():
    package = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((ROOT / "desktop" / "package-lock.json").read_text(encoding="utf-8"))

    expected_tar = package["overrides"]["tar"]
    locked_tar = lock["packages"]["node_modules/tar"]

    assert locked_tar["version"] == expected_tar
    assert _version_tuple(locked_tar["version"]) >= (8, 2, 2)
    assert locked_tar["resolved"] == (
        f"https://registry.npmjs.org/tar/-/tar-{expected_tar}.tgz"
    )
    assert locked_tar["integrity"]
    assert lock["packages"][""]["version"] == package["version"]
    assert lock["version"] == package["version"]
