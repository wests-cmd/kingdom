import pytest

from scripts.audit_known_compromises import npm_manifest_entries, risk


@pytest.mark.parametrize("version", [
    None, "7.5.21", "7.5.22", "7.5.23", "7.5.24",
    "8.0.0", "8.0.1", "8.0.2", "8.0.3",
])
def test_node_tar_versions_before_8_0_4_are_blocked(version):
    assert risk("tar", version, "npm")


@pytest.mark.parametrize("version", ["8.0.4", "8.0.5", "8.1.0", "9.0.0"])
def test_node_tar_8_0_4_and_newer_are_allowed(version):
    assert risk("tar", version, "npm") is None


def test_tar_override_is_checked_as_an_exact_manifest_pin():
    entries = list(npm_manifest_entries({"overrides": {"tar": "8.0.4"}}, "desktop/package.json"))
    assert entries == [("tar", "8.0.4", "desktop/package.json:overrides")]


def test_unpinned_tar_override_fails_closed():
    entries = list(npm_manifest_entries({"overrides": {"tar": "^8.0.4"}}, "desktop/package.json"))
    assert entries == [("tar", None, "desktop/package.json:overrides")]
    assert risk(*entries[0][:2], "npm")


def test_nested_tar_lock_entries_are_checked():
    from scripts.audit_known_compromises import npm_lock_entries

    lock = {
        "packages": {
            "node_modules/parent/node_modules/tar": {"version": "7.5.23"},
        },
        "dependencies": {
            "parent": {
                "version": "1.0.0",
                "dependencies": {"tar": {"version": "7.5.22"}},
            },
        },
    }
    entries = list(npm_lock_entries(lock, "desktop/package-lock.json"))
    vulnerable = [entry for entry in entries if entry[0] == "tar"]
    assert {entry[1] for entry in vulnerable} == {"7.5.22", "7.5.23"}
    assert all(risk(name, version, "npm") for name, version, _source in vulnerable)
