"""Owner-configured CLI adapters, executed as exact approved host-process tasks."""
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

ENVIRONMENT_KEYS = {'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'HERMES_HOME',
                    'HERMES_PROFILE', 'OLLAMA_HOST', 'ANTHROPIC_BASE_URL'}

class HarnessConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=100)
    kind: str = Field(default='custom-cli', pattern=r'^[a-z][a-z0-9_-]{0,40}

def validate_environment(environment):
    if not isinstance(environment, dict) or not set(environment) <= ENVIRONMENT_KEYS:
        raise ValueError('Use supported configuration paths; keep API keys in the harness credential store')
    if any(not isinstance(value, str) or len(value) > 2000 or '\x00' in value for value in environment.values()):
        raise ValueError('Invalid harness environment')

class HarnessService:
    def __init__(self, engine, database):
        self.engine, self.db = engine, database
        with self.db.get_connection() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS harness_profiles(id TEXT PRIMARY KEY,config_json TEXT NOT NULL)')
            conn.commit()

    def list(self):
        with self.db.get_connection() as conn:
            rows = conn.execute('SELECT id,config_json FROM harness_profiles ORDER BY id').fetchall()
        return [{'id': row[0], **json.loads(row[1])} for row in rows]

    def get(self, ident):
        return next((item for item in self.list() if item['id'] == ident), None)

    def save(self, ident, config):
        if not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', ident): raise ValueError('Use a short connection name')
        validate_config(config)
        data = config.model_dump()
        data['revision'] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        with self.db.get_connection() as conn:
            conn.execute('INSERT INTO harness_profiles VALUES(?,?) ON CONFLICT(id) DO UPDATE SET config_json=excluded.config_json', (ident, json.dumps(data)))
            conn.commit()
        self.engine.events.publish('harness.saved', {'id': ident, 'revision': data['revision']})
        return {'id': ident, **data}

    def submit(self, ident, prompt, cwd='.', *, expected_revision=None, request_id=None, origin=None,
               admission=None):
        from backend.runtime.computer_tools import workspace_path
        if admission is not None:
            if request_id is not None or origin is not None:
                raise ValueError("Direct admission cannot bind a conversation request")
            retained = self.engine.tasks.retained_admission(admission)
            if retained is not None:
                return retained
        profile = self.get(ident)
        if not profile: raise ValueError('Harness connection not found')
        if expected_revision is not None and profile['revision'] != expected_revision:
            raise ValueError('Harness changed since request creation; review a new request')
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000 or '\x00' in prompt:
            raise ValueError('Describe the job in 1–4000 characters')
        config = validate_config(HarnessConfig.model_validate({key: value for key, value in profile.items() if key not in {'id', 'revision'}}))
        if origin is not None:
            from backend.runtime.request_origin import validate_origin
            origin=validate_origin(self.db,origin,'harness',workspace=cwd)
            if origin['request_id']!=request_id:raise ValueError('Harness request identity mismatch')
        work = workspace_path(cwd, create_root=False)
        argv = [prompt if arg == '{prompt}' else str(work) if arg == '{workspace}' else arg for arg in config.argv]
        metadata = {'actor': 'owner', 'tool': 'harness.run@1.0.0',
            'harness_id': ident, 'harness_revision': profile['revision'],
            'harness_kind': config.kind, 'harness_execution_mode': config.execution_mode,
            'tool_parameters': {'argv': argv, 'cwd': cwd, 'timeout_seconds': config.timeout_seconds, 'environment': config.environment, 'output_protocol': config.output_protocol},
            'required_capabilities': ['process.execute'], 'source': 'owner_harness_connection',
            **({'project_scope': cwd, 'conversation_request_id': request_id} if request_id else {}),
            **({'request_origin':origin} if origin is not None else {})}
        if admission is not None:
            return self.engine.submit_task(prompt, metadata, admission=admission)
        return self.engine.submit_task(prompt, metadata)

def run_harness(params):
    from backend.runtime.computer_tools import run_process
    environment = params.get('environment', {})
    validate_environment(environment)
    inherited = {key: os.environ[key] for key in ('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA') if key in os.environ}
    protocol=params.get('output_protocol','text')
    if protocol not in {'text','kingdom_jsonl'}:raise ValueError('Unknown harness output protocol')
    options={}
    if params.get('_receipt_id'):
        from backend.events.event_bus import event_bus
        def progress(byte_count,elapsed):
            event_bus.publish('task.harness_progress',{'bytes':byte_count,'elapsed_seconds':round(elapsed,2)},
                task_id=params['_receipt_id'],source='harness')
        options['progress']=progress
    result = run_process(params, max_timeout=1800, environment={**inherited, **environment}, create_cwd=True, **options)
    if protocol=='kingdom_jsonl' and result['exit_code']==0:
        if result.get('output_truncated'):raise ValueError('Structured output exceeded retained budget')
        from backend.runtime.harness_protocol import decode
        result['structured']=decode(result['output'])

    return {**result, 'scope': 'External harness host process. Its own tools and credentials remain governed by that harness; working directory is not an OS sandbox.',
            'verification_scope': 'Process exit and captured output only; repository changes require separate tests and review.'}
)
    execution_mode: Literal['custom', 'read_only', 'workspace_write'] = 'custom'
    argv: list[str] = Field(min_length=2, max_length=40)
    environment: dict[str, str] = Field(default_factory=dict)
    timeout_seconds: int = Field(default=600, ge=1, le=1800)
    output_protocol: Literal['text','kingdom_jsonl'] = 'text'


def _contains_sequence(values, sequence):
    return any(values[index:index + len(sequence)] == sequence
               for index in range(len(values) - len(sequence) + 1))


def validate_config(config):
    if not Path(config.argv[0]).is_absolute() or not Path(config.argv[0]).is_file():
        raise ValueError('Choose an installed executable by absolute path')
    if sum(arg == '{prompt}' for arg in config.argv) != 1:
        raise ValueError('Include exactly one standalone {prompt} argument')
    for arg in config.argv:
        if not arg or len(arg) > 4000 or '\x00' in arg: raise ValueError('Invalid command argument')
        if any(token in arg and arg != token for token in ('{prompt}', '{workspace}')):
            raise ValueError('Placeholders must occupy a complete argument')

    # Team-capable adapters must declare and retain their provider-native
    # permission mode. This validates the command contract; it is not an OS sandbox.
    if config.kind == 'codex':
        expected = {
            'read_only': ['exec', '--sandbox', 'read-only', '--ask-for-approval', 'never'],
            'workspace_write': ['exec', '--sandbox', 'workspace-write', '--ask-for-approval', 'never'],
        }
        if config.execution_mode not in expected or not _contains_sequence(config.argv[1:], expected[config.execution_mode]):
            raise ValueError('Codex profiles require an explicit read-only or workspace-write sandbox and noninteractive approval policy')
    elif config.kind == 'claude':
        expected = {
            'read_only': ['-p', '--permission-mode', 'plan'],
            'workspace_write': ['-p', '--permission-mode', 'acceptEdits'],
        }
        if config.execution_mode not in expected or not _contains_sequence(config.argv[1:], expected[config.execution_mode]):
            raise ValueError('Claude profiles require an explicit plan or acceptEdits permission mode')
    elif config.execution_mode != 'custom':
        raise ValueError('Only Codex and Claude profiles support declared team permission modes')

    if any(flag in config.argv for flag in ('--dangerously-bypass-approvals-and-sandbox', '--yolo', 'danger-full-access')):
        raise ValueError('Dangerous full-access CLI modes are not supported by Kingdom team profiles')
    validate_environment(config.environment)
    return config

def validate_environment(environment):
    if not isinstance(environment, dict) or not set(environment) <= ENVIRONMENT_KEYS:
        raise ValueError('Use supported configuration paths; keep API keys in the harness credential store')
    if any(not isinstance(value, str) or len(value) > 2000 or '\x00' in value for value in environment.values()):
        raise ValueError('Invalid harness environment')

class HarnessService:
    def __init__(self, engine, database):
        self.engine, self.db = engine, database
        with self.db.get_connection() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS harness_profiles(id TEXT PRIMARY KEY,config_json TEXT NOT NULL)')
            conn.commit()

    def list(self):
        with self.db.get_connection() as conn:
            rows = conn.execute('SELECT id,config_json FROM harness_profiles ORDER BY id').fetchall()
        return [{'id': row[0], **json.loads(row[1])} for row in rows]

    def get(self, ident):
        return next((item for item in self.list() if item['id'] == ident), None)

    def save(self, ident, config):
        if not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', ident): raise ValueError('Use a short connection name')
        validate_config(config)
        data = config.model_dump()
        data['revision'] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        with self.db.get_connection() as conn:
            conn.execute('INSERT INTO harness_profiles VALUES(?,?) ON CONFLICT(id) DO UPDATE SET config_json=excluded.config_json', (ident, json.dumps(data)))
            conn.commit()
        self.engine.events.publish('harness.saved', {'id': ident, 'revision': data['revision']})
        return {'id': ident, **data}

    def submit(self, ident, prompt, cwd='.', *, expected_revision=None, request_id=None, origin=None,
               admission=None):
        from backend.runtime.computer_tools import workspace_path
        if admission is not None:
            if expected_revision is not None or request_id is not None or origin is not None:
                raise ValueError("Direct admission cannot bind a conversation request")
            retained = self.engine.tasks.retained_admission(admission)
            if retained is not None:
                return retained
        profile = self.get(ident)
        if not profile: raise ValueError('Harness connection not found')
        if expected_revision is not None and profile['revision'] != expected_revision:
            raise ValueError('Harness changed since request creation; review a new request')
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000 or '\x00' in prompt:
            raise ValueError('Describe the job in 1–4000 characters')
        config = validate_config(HarnessConfig.model_validate({key: value for key, value in profile.items() if key not in {'id', 'revision'}}))
        if origin is not None:
            from backend.runtime.request_origin import validate_origin
            origin=validate_origin(self.db,origin,'harness',workspace=cwd)
            if origin['request_id']!=request_id:raise ValueError('Harness request identity mismatch')
        work = workspace_path(cwd, create_root=False)
        argv = [prompt if arg == '{prompt}' else str(work) if arg == '{workspace}' else arg for arg in config.argv]
        metadata = {'actor': 'owner', 'tool': 'harness.run@1.0.0',
            'harness_id': ident, 'harness_revision': profile['revision'],
            'tool_parameters': {'argv': argv, 'cwd': cwd, 'timeout_seconds': config.timeout_seconds, 'environment': config.environment, 'output_protocol': config.output_protocol},
            'required_capabilities': ['process.execute'], 'source': 'owner_harness_connection',
            **({'project_scope': cwd, 'conversation_request_id': request_id} if request_id else {}),
            **({'request_origin':origin} if origin is not None else {})}
        if admission is not None:
            return self.engine.submit_task(prompt, metadata, admission=admission)
        return self.engine.submit_task(prompt, metadata)

def run_harness(params):
    from backend.runtime.computer_tools import run_process
    environment = params.get('environment', {})
    validate_environment(environment)
    inherited = {key: os.environ[key] for key in ('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA') if key in os.environ}
    protocol=params.get('output_protocol','text')
    if protocol not in {'text','kingdom_jsonl'}:raise ValueError('Unknown harness output protocol')
    options={}
    if params.get('_receipt_id'):
        from backend.events.event_bus import event_bus
        def progress(byte_count,elapsed):
            event_bus.publish('task.harness_progress',{'bytes':byte_count,'elapsed_seconds':round(elapsed,2)},
                task_id=params['_receipt_id'],source='harness')
        options['progress']=progress
    result = run_process(params, max_timeout=1800, environment={**inherited, **environment}, create_cwd=True, **options)
    if protocol=='kingdom_jsonl' and result['exit_code']==0:
        if result.get('output_truncated'):raise ValueError('Structured output exceeded retained budget')
        from backend.runtime.harness_protocol import decode
        result['structured']=decode(result['output'])

    return {**result, 'scope': 'External harness host process. Its own tools and credentials remain governed by that harness; working directory is not an OS sandbox.',
            'verification_scope': 'Process exit and captured output only; repository changes require separate tests and review.'}
