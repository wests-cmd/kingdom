import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
from backend.runtime.harnesses import HarnessConfig,HarnessService,run_harness
from backend.runtime.service_nodes import ServiceNode,ServiceNodes
from backend.storage.db import Database


def python_command():
    name = os.path.basename(sys.executable)
    assert shutil.which(name), f'{name} must be available on PATH for harness tests'
    return name


def install_test_ssh(monkeypatch, tmp_path):
    home = tmp_path / 'home'
    ssh_dir = home / '.ssh'
    ssh_dir.mkdir(parents=True)
    key = ssh_dir / 'id_ed25519'
    key.write_text('test identity file')
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('USERPROFILE', str(home))
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    executable = bindir / ('ssh.exe' if os.name == 'nt' else 'ssh')
    shutil.copy2(sys.executable, executable)
    monkeypatch.setenv('PATH', str(bindir) + os.pathsep + os.environ.get('PATH', ''))
    return key

def engine():
    return SimpleNamespace(events=SimpleNamespace(publish=lambda *a:None),submit_task=lambda prompt,metadata:{'prompt':prompt,'metadata':metadata})

def test_real_harness_output_no_shell_and_bounded_environment(tmp_path,monkeypatch):
    monkeypatch.setenv('KINGDOM_WORKSPACE',str(tmp_path))
    monkeypatch.setenv('KINGDOM_OWNER_TOKEN','must-not-leak')
    output=run_harness({'argv':[python_command(),'-c','import os,sys;print(sys.argv[1]);print(os.environ.get("KINGDOM_OWNER_TOKEN","absent"))','hello; $(ignored)'],
        'timeout_seconds':3,'environment':{}})
    assert output['exit_code']==0
    assert 'hello; $(ignored)' in output['output'] and 'absent' in output['output']
    assert 'must-not-leak' not in output['output']

def test_profile_edits_do_not_change_queued_exact_command(tmp_path,monkeypatch):
    monkeypatch.setenv('KINGDOM_WORKSPACE',str(tmp_path/'workspace'))
    service=HarnessService(engine(),Database(tmp_path/'profiles.db'))
    service.save('python',HarnessConfig(name='Example harness',argv=[python_command(),'-c','print("old")','{prompt}']))
    task=service.submit('python','literal input')
    service.save('python',HarnessConfig(name='Changed',argv=[python_command(),'-c','print("new")','{prompt}']))
    assert task['metadata']['tool']=='harness.run@1.0.0'
    assert task['metadata']['actor']=='owner'
    assert task['metadata']['tool_parameters']['argv'][-2:]==['print("old")','literal input']

def test_harness_configuration_rejects_secrets_and_bad_placeholder(tmp_path):
    service=HarnessService(engine(),Database(tmp_path/'profiles.db'))
    with pytest.raises(ValueError):service.save('bad',HarnessConfig(name='bad',argv=[python_command(),'prefix{prompt}']))
    with pytest.raises(ValueError):service.save('bad',HarnessConfig(name='bad',argv=[python_command(),'{prompt}'],environment={'API_KEY':'secret'}))

def test_laptop_service_actions_are_allowlisted_governed_tasks(tmp_path, monkeypatch):
    key=install_test_ssh(monkeypatch, tmp_path)
    service=ServiceNodes(engine(),Database(tmp_path/'services.db'))
    service.save('node',ServiceNode(name='Node',ssh_executable='ssh',identity_file='ed25519',destination='user@node.example',units=['example.service']))
    task=service.action('node','example.service','restart')
    assert task['metadata']['tool']=='process.run@1.0.0'
    assert task['metadata']['tool_parameters']['argv'][-1]=='systemctl --user restart example.service'
    with pytest.raises(ValueError):service.action('node','other.service','restart')
    with pytest.raises(ValueError):service.save('unsafe',ServiceNode(name='bad',ssh_executable='ssh',identity_file='ed25519',destination='user@node.example',units=['x.service;id']))

def test_new_tools_remain_high_risk():
    from backend.runtime.execution import native_tools
    from backend.runtime.computer_tools import TOOL_CAPABILITIES
    assert TOOL_CAPABILITIES['harness.run@1.0.0']=='process.execute'
    tools=native_tools()
    assert tools is not None


def test_harness_submission_never_creates_workspace_until_execution(tmp_path,monkeypatch):
    root=tmp_path/'new-workspace'
    monkeypatch.setenv('KINGDOM_WORKSPACE',str(root))
    service=HarnessService(engine(),Database(tmp_path/'profiles.db'))
    service.save('python',HarnessConfig(name='Fixture',argv=[python_command(),'-c','import os;print(os.getcwd())','{prompt}']))
    task=service.submit('python','literal input','projects/new')
    assert not root.exists(), 'Unapproved admission changed the filesystem'
    params=task['metadata']['tool_parameters']
    with pytest.raises(ValueError):
        run_harness({**params,'timeout_seconds':0})
    assert not root.exists(), 'Invalid execution created a working directory'
    output=run_harness(params)
    assert output['exit_code']==0
    assert (root/'projects'/'new').is_dir()
    assert str(root/'projects'/'new') in output['output']


def test_structured_harness_real_subprocess_creates_only_bounded_proposals(tmp_path,monkeypatch):
    import json
    monkeypatch.setenv('KINGDOM_WORKSPACE',str(tmp_path/'workspace'))
    events=[{'type':'progress','message':'Working'},{'type':'proposal','tool':'text.analyze@1.0.0','text':'literal input'},{'type':'answer','text':'Review this'}]
    program='import json; events='+repr(events)+'; [print(json.dumps(e)) for e in events]'
    result=run_harness({'argv':[python_command(),'-c',program],'cwd':'projects/fixture','timeout_seconds':5,'output_protocol':'kingdom_jsonl'})
    assert result['exit_code']==0 and result['structured']['answer']=='Review this'
    assert result['structured']['proposals']==[{'tool':events[1]['tool'],'text':events[1]['text']}]



def test_service_node_paths_are_canonical_and_destinations_are_bounded(tmp_path, monkeypatch):
    key = install_test_ssh(monkeypatch, tmp_path)
    service = ServiceNodes(engine(), Database(tmp_path / 'services.db'))
    node = ServiceNode(name='Node', ssh_executable='ssh',
                       identity_file='ed25519', destination='user@node.example',
                       units=['example.service'])
    saved = service.save('node', node)
    assert saved['ssh_executable'] == shutil.which('ssh')
    assert saved['identity_file'] == str(key)
    with pytest.raises(ValueError):
        service.save('bad-destination', ServiceNode(
            name='Bad', ssh_executable='ssh', identity_file='ed25519',
            destination='u@' + ('a' * 260), units=['example.service']))
    with pytest.raises(ValueError):
        service.save('bad-path', ServiceNode(
            name='Bad', ssh_executable='ssh', identity_file='../../outside-key',
            destination='user@node.example', units=['example.service']))


def test_harness_executable_is_resolved_from_path_not_a_user_path(tmp_path, monkeypatch):
    from backend.runtime.harnesses import validate_config

    executable_link = tmp_path / ('python-link.exe' if os.name == 'nt' else 'python-link')
    try:
        executable_link.symlink_to(shutil.which(python_command()))
    except (OSError, NotImplementedError):
        pytest.skip('Symlinks are unavailable on this platform')
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ.get('PATH', ''))
    config = HarnessConfig(name='Linked Python', argv=[executable_link.name, '-c', 'print(1)', '{prompt}'])
    validate_config(config)
    assert config.argv[0] == executable_link.name
    from backend.runtime.harnesses import _resolve_executable
    assert _resolve_executable(config.argv[0]) == shutil.which(executable_link.name)


def test_harness_rejects_path_fragments_and_unknown_commands():
    from backend.runtime.harnesses import validate_config

    for executable in ('../python', '/tmp/python', r'C:\\Windows\\python.exe', 'missing-command'):
        config = HarnessConfig(name='Untrusted', argv=[executable, '-c', 'print(1)', '{prompt}'])
        with pytest.raises(ValueError):
            validate_config(config)



def test_service_node_rejects_symlinked_identity_key(tmp_path, monkeypatch):
    key = install_test_ssh(monkeypatch, tmp_path)
    outside = tmp_path / 'outside-key'
    outside.write_text('not for ssh')
    key.unlink()
    try:
        key.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip('Symlinks are unavailable on this platform')
    service = ServiceNodes(engine(), Database(tmp_path / 'services.db'))
    with pytest.raises(ValueError, match='~/.ssh'):
        service.save('node', ServiceNode(name='Node', ssh_executable='ssh',
            identity_file='ed25519', destination='user@node.example', units=['example.service']))
