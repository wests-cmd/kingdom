from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from backend.security.http_auth import require_owner
from backend.runtime.direct_admission import AdmissionConflict, AdmissionKey, DirectAdmission
from backend.runtime.harnesses import HarnessConfig, HarnessService

router = APIRouter(prefix='/harnesses', dependencies=[Depends(require_owner)])


@router.get('/discovery')
def discovery():
    import shutil
    presets=[('hermes','Hermes',['chat','-q','{prompt}'],'https://hermes-agent.nousresearch.com/docs/user-guide/cli'),
             ('claude','Claude Code',['-p','{prompt}'],'https://code.claude.com/docs/en/headless'),
             ('codex','Codex CLI',['exec','--sandbox','read-only','--','{prompt}'],'https://developers.openai.com/codex/noninteractive/')]
    return {'presets':[{'kind':kind,'name':name,'executable':shutil.which(kind),'arguments':args,'documentation':url} for kind,name,args,url in presets],
            'notice':'Discovery checks this Kingdom host only. Installed does not mean signed in or tested. Credentials stay in the selected harness. No program is started or permission changed.'}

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
