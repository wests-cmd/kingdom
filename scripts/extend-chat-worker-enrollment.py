#!/usr/bin/env python3
"""Safely extend one existing local mailbox policy with reviewed project pins.

This tool is local-only. It never reads credential contents, contacts GitHub or
Kingdom, starts a service, or changes the worker journal/state directory.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile

spec = importlib.util.spec_from_file_location(
    'chat_worker_mailbox', Path(__file__).with_name('chat-worker-mailbox.py'))
mailbox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mailbox)

MAX_PRIVATE_FILE = 131072
EXISTING_PROBE_PROJECT = 'wests-cmd/R3cur-models'
APPROVED_ADDITIONAL_PROJECTS = frozenset({
    'wests-cmd/kingdom',
    'wests-cmd/Centipede-os',
    'wests-cmd/autonomous-workshop',
    'wests-cmd/discord-bot',
    'wests-cmd/SentinelTrade',
    'wests-cmd/AI-Run-Business',
})
APPROVED_PROJECTS = APPROVED_ADDITIONAL_PROJECTS | {EXISTING_PROBE_PROJECT}


def require_posix():
    required = ('getuid', 'O_NOFOLLOW', 'O_DIRECTORY')
    if os.name != 'posix' or any(not hasattr(os, name) for name in required):
        raise OSError('Local enrollment updates require POSIX owner, mode and no-follow checks')


def read_private(path):
    require_posix()
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('Use an absolute local file path')
    parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parent_info = os.fstat(parent_fd)
        if (not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != os.getuid()
                or parent_info.st_mode & 0o077):
            raise ValueError('Policy and manifest parent directories must be worker-owned mode-0700 directories')
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_fd)
        with os.fdopen(fd, 'rb') as handle:
            info = os.fstat(handle.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise ValueError('Policy and manifest must be regular, singly linked, worker-owned mode-0600 files')
            raw = handle.read(MAX_PRIVATE_FILE + 1)
            if len(raw) > MAX_PRIVATE_FILE:
                raise ValueError('Policy or manifest exceeds the 128 KiB limit')
            identity = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size, info.st_mode)
        return raw, identity
    finally:
        os.close(parent_fd)


def validate_manifest(value):
    if not isinstance(value, dict) or set(value) != {'projects'}:
        raise ValueError('Manifest must contain only a projects object')
    projects = value['projects']
    if not isinstance(projects, dict) or set(projects) != APPROVED_ADDITIONAL_PROJECTS:
        raise ValueError('Manifest must contain exactly the six approved additional projects')
    return projects


def merge_projects(existing_policy, manifest):
    mailbox.validate_policy(existing_policy)
    projects = validate_manifest(manifest)
    candidate = json.loads(json.dumps(existing_policy))
    existing_names = set(candidate['projects'])
    if existing_names - APPROVED_PROJECTS:
        raise ValueError('Existing policy contains a project outside the approved seven-project scope')
    if EXISTING_PROBE_PROJECT not in existing_names:
        raise ValueError('Existing R3cur probe enrollment must be preserved')
    existing_probe = candidate['projects'][EXISTING_PROBE_PROJECT]
    if existing_probe['checkout'] is not None or existing_probe['recipes'] != {}:
        raise ValueError('Existing R3cur enrollment is not probe-only; separate owner review is required')

    added = []
    for repo, project in projects.items():
        if (not isinstance(project, dict) or set(project) != {'revision', 'checkout', 'recipes'}
                or project.get('checkout') is not None or project.get('recipes') != {}):
            raise ValueError('New project enrollment must remain probe-only with checkout null and empty recipes')
        if repo in candidate['projects']:
            if candidate['projects'][repo] != project:
                raise ValueError('Existing project enrollment is immutable; review a separate replacement operation')
            continue
        candidate['projects'][repo] = project
        added.append(repo)

    if set(candidate['projects']) != APPROVED_PROJECTS:
        raise ValueError('Enrollment must resolve to exactly the approved seven-project set')
    mailbox.validate_policy(candidate)
    return candidate, sorted(added)

def write_policy_atomic(policy_path, policy_before, policy_identity,
                        manifest_path, manifest_before, manifest_identity, candidate):
    policy_path = Path(policy_path)
    manifest_path = Path(manifest_path)
    current_policy, current_policy_identity = read_private(policy_path)
    current_manifest, current_manifest_identity = read_private(manifest_path)
    if current_policy != policy_before or current_policy_identity != policy_identity:
        raise RuntimeError('Local policy changed after review; rerun dry-run')
    if current_manifest != manifest_before or current_manifest_identity != manifest_identity:
        raise RuntimeError('Manifest changed after review; rerun dry-run')

    mailbox.validate_policy(candidate)
    payload = (json.dumps(candidate, sort_keys=True, indent=2) + '\n').encode('utf-8')
    fd, temporary = tempfile.mkstemp(prefix='.' + policy_path.name + '.', dir=str(policy_path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, policy_path)
        directory_fd = os.open(policy_path.parent, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

    verified, _ = read_private(policy_path)
    if mailbox.parse(verified.decode('utf-8')) != candidate:
        raise RuntimeError('Atomic policy read-back mismatch')
    return hashlib.sha256(verified).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', required=True, type=Path)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--apply', action='store_true',
                        help='atomically write the reviewed additions; default is dry-run')
    parser.add_argument('--expected-policy-sha256')
    parser.add_argument('--expected-manifest-sha256')
    args = parser.parse_args()

    if args.policy.absolute() == args.manifest.absolute():
        raise SystemExit('HOLD: policy and manifest must be separate files')
    if args.apply and (not args.expected_policy_sha256 or not args.expected_manifest_sha256):
        raise SystemExit('HOLD: --apply requires both hashes printed by a prior dry-run')
    if not args.apply and (args.expected_policy_sha256 or args.expected_manifest_sha256):
        raise SystemExit('HOLD: expected hashes are only accepted with --apply')

    policy_raw, policy_identity = read_private(args.policy)
    manifest_raw, manifest_identity = read_private(args.manifest)
    policy_sha = hashlib.sha256(policy_raw).hexdigest()
    manifest_sha = hashlib.sha256(manifest_raw).hexdigest()
    if args.apply and (policy_sha != args.expected_policy_sha256
                       or manifest_sha != args.expected_manifest_sha256):
        raise SystemExit('HOLD: reviewed policy or manifest hash changed')

    existing = mailbox.validate_policy(mailbox.parse(policy_raw.decode('utf-8')))
    manifest = mailbox.parse(manifest_raw.decode('utf-8'))
    candidate, added = merge_projects(existing, manifest)

    print('policy_sha256=' + policy_sha)
    print('manifest_sha256=' + manifest_sha)
    print('existing_projects=' + str(len(existing['projects'])))
    print('validated_projects=' + str(len(candidate['projects'])))
    print('new_projects=' + str(len(added)))
    for repo in sorted(candidate['projects']):
        project = candidate['projects'][repo]
        mode = 'probe-only' if project['checkout'] is None and not project['recipes'] else 'locally-recipe-enrolled'
        print('project=' + repo + ' revision=' + project['revision'] + ' mode=' + mode)

    if not args.apply:
        print('DRY RUN: no file, journal, credential, service or task was changed')
        return
    if not added:
        print('No new entries; policy and journal left unchanged')
        return

    new_sha = write_policy_atomic(args.policy, policy_raw, policy_identity,
                                  args.manifest, manifest_raw, manifest_identity, candidate)
    print('APPLIED: added ' + str(len(added)) + ' project entries; policy_sha256=' + new_sha)
    print('Worker journal/state and running services were not changed; no task was dispatched')


if __name__ == '__main__':
    main()
