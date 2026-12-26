from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from backend.security.http_auth import require_owner
from backend.runtime.direct_admission import AdmissionConflict, AdmissionKey, DirectAdmission
from backend.runtime.harnesses import HarnessConfig, HarnessService

router = APIRouter(prefix='/harnesses', dependencies=[Depends(require_owner)])


@router.get('/discovery')
def discovery():
    import shutil
    presets = [
        {'id': 'hermes', 'adapter': 'hermes', 'execution_mode': 'custom',
         'name': 'Hermes CLI', 'executable': shutil.which('hermes'),
         'arguments': ['chat', '-q', '{prompt}'],
         'documentation': 'https://hermes-agent.nousresearch.com/docs/user-guide/cli'},
        {'id': 'codex-review', 'adapter': 'codex', 'execution_mode': 'read_only',
         'name': 'Codex · read-only reviewer', 'executable': shutil.which('codex'),
         'arguments': ['exec', '--sandbox', 'read-only', '--ask-for-approval', 'never', '{prompt}'],
         'documentation': 'https://developers.openai.com/codex/noninteractive/'},
        {'id': 'codex-work', 'adapter': 'codex', 'execution_mode': 'workspace_write',
         'name': 'Codex · workspace implementer', 'executable': shutil.which('codex'),
         'arguments': ['exec', '--sandbox', 'workspace-write', '--ask-for-approval', 'never', '{prompt}'],
         'documentation': 'https://developers.openai.com/codex/noninteractive/'},
        {'id': 'claude-review', 'adapter': 'claude', 'execution_mode': 'read_only',
         'name': 'Claude Code · plan reviewer', 'executable': shutil.which('claude'),
         'arguments': ['-p', '--permission-mode', 'plan', '{prompt}'],
         'documentation': 'https://code.claude.com/docs/en/headless'},
        {'id': 'claude-work', 'adapter': 'claude', 'execution_mode': 'workspace_write',
         'name': 'Claude Code · edit worker', 'executable': shutil.which('claude'),
         'arguments': ['-p', '--permission-mode', 'acceptEdits', '{prompt}'],
         'documentation': 'https://code.claude.com/docs/en/headless'},
    ]
    return {
        'presets': presets,
        'notice': ('Discovery checks this Kingdom host only. Installed does not mean authenticated or inference-tested. '
                   'Profiles use the selected CLI account and its existing limits. No API key is copied into Kingdom. '
                   'Provider permission modes are not an operating-system sandbox.'),
    }

def service():
    from backend.api import engine
    from backend.storage.db import db
    return HarnessService(engine, db)

class JobRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    cwd: str = Field(default='.', max_length=300)
    idempotency_key: AdmissionKey | None = None

@router.get('')
def profiles():
    return {'profiles': service().list(), 'notice': 'Connect an installed CLI with an explicit argument template. Jobs use existing task permissions and exact process approval. No CLI is downloaded or granted authority automatically.'}

@router.put('/{ident}')
def save(ident: str, request: HarnessConfig):
    try: return service().save(ident, request)
    except ValueError as error: raise HTTPException(400, str(error)) from error

@router.post('/{ident}/jobs', status_code=201)
def submit(ident: str, request: JobRequest, principal=Depends(require_owner)):
    try:
        if request.idempotency_key is None:
            return service().submit(ident, request.prompt, request.cwd)
        admission = DirectAdmission.bind(principal.identity_id, "harness",
                                         request.idempotency_key, harness=ident,
                                         prompt=request.prompt, cwd=request.cwd)
        return service().submit(ident, request.prompt, request.cwd, admission=admission)
    except AdmissionConflict as error: raise HTTPException(409, str(error)) from error
    except ValueError as error: raise HTTPException(400, str(error)) from error
