import sys
from types import SimpleNamespace
import pytest
from backend.runtime.harnesses import HarnessConfig,HarnessService,run_harness
from backend.runtime.service_nodes import ServiceNode,ServiceNodes
from backend.storage.db import Database

def engine():
    return SimpleNamespace(events=SimpleNamespace(publish=lambda *a:None),submit_task=lambda prompt,metadata:{'prompt':prompt,'metadata':metadata})

def test_real_harness_output_no_shell_and_bounded_environment(tmp_path,monkeypatch):
    monkeypatch.setenv('KINGDOM_WORKSPACE',str(tmp_path))
    monkeypatch.setenv('KINGDOM_OWNER_TOKEN','must-not-leak')
    output=run_harness({'argv':[sys.executable,'-c','import os,sys;print(sys.argv[1]);print(os.environ.get("KINGDOM_OWNER_TOKEN","absent"))','hello; $(ignored)'],
        'timeout_seconds':3,'environment':{}})
    assert output['exit_code']==0
    assert 'hello; $(ignored)' in output['output'] and 'absent' in output['output']
    assert 'must-not-leak' not in output['output']

def test_profile_edits_do_not_change_queued_exact_command(tmp_path,monkeypatch):
    monkeypatch.setenv('KINGDOM_WORKSPACE',str(tmp_path/'workspace'))
    service=HarnessService(engine(),Database(tmp_path/'profiles.db'))
    service.save('python',HarnessConfig(name='Example harness',argv=[sys.executable,'-c','print("old")','{prompt}']))
    prompt='first line\nsecond line'
    task=service.submit('python',prompt)
    service.save('python',HarnessConfig(name='Changed',argv=[sys.executable,'-c','print("new")','{prompt}']))
    assert task['metadata']['tool']=='harness.run@1.0.0'
    assert task['metadata']['actor']=='owner'
    assert 'subtasks' not in task['metadata']
    assert task['metadata']['tool_parameters']['argv'][-1]==prompt

def test_harness_configuration_rejects_secrets_and_bad_placeholder(tmp_path):
    service=HarnessService(engine(),Database(tmp_path/'profiles.db'))
    with pytest.raises(ValueError):service.save('bad',HarnessConfig(name='bad',argv=[sys.executable,'prefix{prompt}']))
    with pytest.raises(ValueError):service.save('bad',HarnessConfig(name='bad',argv=[sys.executable,'{prompt}'],environment={'API_KEY':'secret'}))

def test_laptop_service_actions_are_allowlisted_governed_tasks(tmp_path):
    key=tmp_path/'key';key.write_text('test identity file')
    service=ServiceNodes(engine(),Database(tmp_path/'services.db'))
    service.save('node',ServiceNode(name='Node',ssh_executable=sys.executable,identity_file=str(key),destination='user@node.example',units=['example.service']))
    task=service.action('node','example.service','restart')
    assert task['metadata']['tool']=='process.run@1.0.0'
    assert task['metadata']['tool_parameters']['argv'][-1]=='systemctl --user restart example.service'
    with pytest.raises(ValueError):service.action('node','other.service','restart')
    with pytest.raises(ValueError):service.save('unsafe',ServiceNode(name='bad',ssh_executable=sys.executable,identity_file=str(key),destination='user@node.example',units=['x.service;id']))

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
    service.save('python',HarnessConfig(name='Fixture',argv=[sys.executable,'-c','import os;print(os.getcwd())','{prompt}']))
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
    result=run_harness({'argv':[sys.executable,'-c',program],'cwd':'projects/fixture','timeout_seconds':5,'output_protocol':'kingdom_jsonl'})
    assert result['exit_code']==0 and result['structured']['answer']=='Review this'
    assert result['structured']['proposals']==[{'tool':events[1]['tool'],'text':events[1]['text']}]



def test_multiline_harness_prompt_is_one_atomic_swarm_task():
    from backend.swarm.manager import SwarmManager

    manager = SwarmManager(lambda *_: None)
    prompt = "first line\nsecond line"
    task = {"prompt": prompt, "metadata": {"tool": "harness.run@1.0.0"}}
    assert manager._task_subtasks(task) == [prompt]
