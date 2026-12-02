#!/usr/bin/env python3
"""Create a new local probe-only mailbox enrollment; never starts or edits services."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys

spec=importlib.util.spec_from_file_location('chat_worker_mailbox',Path(__file__).with_name('chat-worker-mailbox.py'))
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--worker-id',default='DT1')
    p.add_argument('--owner-id',required=True,type=int)
    p.add_argument('--queue-repo',required=True)
    p.add_argument('--project',required=True)
    p.add_argument('--revision',required=True)
    p.add_argument('--kingdom-port',required=True,type=int)
    p.add_argument('--github-token-file',required=True,type=Path)
    p.add_argument('--kingdom-token-file',required=True,type=Path)
    p.add_argument('--config-dir',type=Path,default=Path.home()/'.config/kingdom-chat-worker')
    a=p.parse_args()
    os.umask(0o077)
    # Validate existing credentials without printing or copying their values.
    gh=m.private_file(a.github_token_file).strip()
    owner=m.private_file(a.kingdom_token_file).strip()
    if not gh or len(owner)<32:
        raise SystemExit('HOLD: missing or invalid local credential')
    cfg=m.validate_policy(dict(owner_id=a.owner_id,queue_repo=a.queue_repo,
        worker_id=a.worker_id,hostname=socket.gethostname(),kingdom_port=a.kingdom_port,
        github_token_file=str(a.github_token_file.absolute()),
        kingdom_token_file=str(a.kingdom_token_file.absolute()),
        projects={a.project:dict(revision=a.revision,checkout=None,recipes={})}))
    github=m.API('https://api.github.com',gh)
    meta=github.call('GET','/repos/'+a.queue_repo)
    if meta.get('private') is not True or meta.get('owner',{}).get('id')!=a.owner_id or meta.get('full_name','').lower()!=a.queue_repo.lower():
        raise SystemExit('HOLD: queue must be verified private and owner controlled')
    kingdom=m.API('http://127.0.0.1:'+str(a.kingdom_port),owner)
    summary=kingdom.call('GET','/model-lab')
    if not isinstance(summary.get('hardware'),dict):
        raise SystemExit('HOLD: local Model Lab API is unavailable or incompatible')
    a.config_dir.mkdir(mode=0o700,parents=True,exist_ok=False)
    state=a.config_dir/'state'
    state.mkdir(mode=0o700)
    path=a.config_dir/'policy.json'
    with path.open('x',encoding='utf-8') as f:
        json.dump(cfg,f,indent=2)
        f.write('\n')
    # The operator or the existing trusted supervisor starts the actual relay.
    print('Local enrollment created; no task dispatched or service started.')
    print('Run this pinned script under the existing supervisor:')
    print(sys.executable,Path(__file__).with_name('chat-worker-mailbox.py').resolve(),
          '--policy',path.absolute(),'--state-dir',state.absolute())

if __name__=='__main__':
    main()
