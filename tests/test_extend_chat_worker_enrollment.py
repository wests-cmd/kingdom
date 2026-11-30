import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/extend-chat-worker-enrollment.py'
spec = importlib.util.spec_from_file_location('extend_enrollment', SCRIPT)
enrollment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(enrollment)

EXISTING = 'wests-cmd/R3cur-models'
SIX_PROJECTS = {
    'wests-cmd/kingdom': 'b',
    'wests-cmd/Centipede-os': 'c',
    'wests-cmd/autonomous-workshop': 'd',
    'wests-cmd/discord-bot': 'e',
    'wests-cmd/SentinelTrade': 'f',
    'wests-cmd/AI-Run-Business': '0',
}


def base_policy():
    return {
        'owner_id': 272609750,
        'queue_repo': 'wests-cmd/autonomous-workshop',
        'worker_id': 'DT1',
        'hostname': 'centipede-server',
        'kingdom_port': 8012,
        'github_token_file': '/private/github.token',
        'kingdom_token_file': '/private/kingdom.token',
        'projects': {
            EXISTING: {'revision': 'a' * 40, 'checkout': None, 'recipes': {}},
        },
    }


def six_project_manifest():
    return {'projects': {
        repo: {'revision': letter * 40, 'checkout': None, 'recipes': {}}
        for repo, letter in SIX_PROJECTS.items()
    }}


class EnrollmentSchemaTests(unittest.TestCase):
    def test_adds_six_projects_without_changing_existing_probe_enrollment(self):
        original = base_policy()
        merged, added = enrollment.merge_projects(original, six_project_manifest())
        self.assertEqual(len(merged['projects']), 7)
        self.assertEqual(len(added), 6)
        self.assertEqual(merged['projects'][EXISTING], original['projects'][EXISTING])
        self.assertEqual(original['projects'].keys(), {EXISTING})
        self.assertTrue(all(project['checkout'] is None and not project['recipes']
                            for project in merged['projects'].values()))

    def test_existing_project_entry_is_immutable(self):
        original = base_policy()
        original['projects']['wests-cmd/kingdom'] = {
            'revision': 'c' * 40, 'checkout': None, 'recipes': {},
        }
        with self.assertRaisesRegex(ValueError, 'immutable'):
            enrollment.merge_projects(original, six_project_manifest())

    def test_identical_full_enrollment_is_idempotent(self):
        manifest = six_project_manifest()
        merged, added = enrollment.merge_projects(base_policy(), manifest)
        self.assertEqual(len(added), 6)
        repeated, added_again = enrollment.merge_projects(merged, manifest)
        self.assertEqual(added_again, [])
        self.assertEqual(repeated, merged)

    def test_manifest_rejects_unapproved_or_incomplete_project_set(self):
        unapproved = six_project_manifest()
        unapproved['projects']['wests-cmd/unapproved'] = {
            'revision': '1' * 40, 'checkout': None, 'recipes': {},
        }
        with self.assertRaisesRegex(ValueError, 'six approved'):
            enrollment.validate_manifest(unapproved)
        incomplete = six_project_manifest()
        incomplete['projects'].pop('wests-cmd/kingdom')
        with self.assertRaisesRegex(ValueError, 'six approved'):
            enrollment.validate_manifest(incomplete)

    def test_manifest_rejects_unknown_fields(self):
        with self.assertRaisesRegex(ValueError, 'only a projects object'):
            enrollment.validate_manifest({'projects': {}, 'owner_id': 272609750})

    def test_invalid_project_revision_is_rejected(self):
        manifest = six_project_manifest()
        manifest['projects']['wests-cmd/kingdom']['revision'] = 'short'
        with self.assertRaises(ValueError):
            enrollment.merge_projects(base_policy(), manifest)

    def test_dispatch_recipe_or_checkout_is_rejected_during_probe_enrollment(self):
        with_checkout = six_project_manifest()
        with_checkout['projects']['wests-cmd/kingdom']['checkout'] = '/opt/kingdom'
        with self.assertRaisesRegex(ValueError, 'probe-only'):
            enrollment.merge_projects(base_policy(), with_checkout)
        with_recipe = six_project_manifest()
        with_recipe['projects']['wests-cmd/kingdom']['recipes'] = {
            'smoke': {'kind': 'model_lab', 'job_id': 'job-1',
                      'request_sha256': 'c' * 64},
        }
        with self.assertRaisesRegex(ValueError, 'probe-only'):
            enrollment.merge_projects(base_policy(), with_recipe)


@unittest.skipIf(os.name == 'nt', 'local policy owner/mode checks require POSIX')
class PrivatePolicyFileTests(unittest.TestCase):
    def _write_private(self, path, data, mode=0o600):
        path.write_bytes(data)
        path.chmod(mode)
        return path

    def test_atomic_apply_preserves_policy_and_worker_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy_path = self._write_private(root / 'policy.json',
                json.dumps(base_policy(), sort_keys=True).encode())
            manifest_path = self._write_private(root / 'manifest.json',
                json.dumps(six_project_manifest(), sort_keys=True).encode())
            state = root / 'state'
            state.mkdir(mode=0o700)
            journal_marker = state / 'jobs.sqlite'
            journal_marker.write_bytes(b'preserve-existing-journal')
            original_journal = hashlib.sha256(journal_marker.read_bytes()).hexdigest()

            policy_before, policy_identity = enrollment.read_private(policy_path)
            manifest_before, manifest_identity = enrollment.read_private(manifest_path)
            candidate, added = enrollment.merge_projects(
                enrollment.mailbox.validate_policy(enrollment.mailbox.parse(policy_before.decode())),
                enrollment.mailbox.parse(manifest_before.decode()))
            self.assertEqual(len(added), 6)

            new_sha = enrollment.write_policy_atomic(
                policy_path, policy_before, policy_identity,
                manifest_path, manifest_before, manifest_identity, candidate)

            written, _ = enrollment.read_private(policy_path)
            actual = enrollment.mailbox.validate_policy(enrollment.mailbox.parse(written.decode()))
            self.assertEqual(len(actual['projects']), 7)
            self.assertEqual(actual['projects'][EXISTING], base_policy()['projects'][EXISTING])
            self.assertEqual(hashlib.sha256(written).hexdigest(), new_sha)
            self.assertEqual(policy_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(hashlib.sha256(journal_marker.read_bytes()).hexdigest(), original_journal)

    def test_changed_policy_after_dry_run_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy_path = self._write_private(root / 'policy.json',
                json.dumps(base_policy(), sort_keys=True).encode())
            manifest_path = self._write_private(root / 'manifest.json',
                json.dumps(six_project_manifest(), sort_keys=True).encode())
            policy_before, policy_identity = enrollment.read_private(policy_path)
            manifest_before, manifest_identity = enrollment.read_private(manifest_path)
            candidate, _ = enrollment.merge_projects(
                enrollment.mailbox.parse(policy_before.decode()),
                enrollment.mailbox.parse(manifest_before.decode()))
            policy_path.write_bytes(b'{}')
            policy_path.chmod(0o600)
            with self.assertRaisesRegex(RuntimeError, 'policy changed'):
                enrollment.write_policy_atomic(
                    policy_path, policy_before, policy_identity,
                    manifest_path, manifest_before, manifest_identity, candidate)
            self.assertEqual(policy_path.read_bytes(), b'{}')

    def test_manifest_must_be_private(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'manifest.json'
            self._write_private(path, json.dumps(six_project_manifest()).encode(), mode=0o644)
            with self.assertRaisesRegex(ValueError, 'mode-0600'):
                enrollment.read_private(path)

    def test_parent_directory_must_be_private(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self._write_private(root / 'policy.json', json.dumps(base_policy()).encode())
            root.chmod(0o755)
            with self.assertRaisesRegex(ValueError, 'parent directories'):
                enrollment.read_private(path)

    def test_symlink_parent_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real_dir = root / 'private'
            real_dir.mkdir(mode=0o700)
            self._write_private(real_dir / 'policy.json', json.dumps(base_policy()).encode())
            alias = root / 'alias'
            alias.symlink_to(real_dir, target_is_directory=True)
            with self.assertRaises(OSError):
                enrollment.read_private(alias / 'policy.json')

    def test_symlink_policy_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = self._write_private(root / 'policy.json', json.dumps(base_policy()).encode())
            link = root / 'policy-link.json'
            link.symlink_to(real)
            with self.assertRaises(OSError):
                enrollment.read_private(link)


if __name__ == '__main__':
    unittest.main()
