"""Owner-only API for durable cross-provider coding teams."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.security.http_auth import require_owner
from backend.runtime.agent_team import AgentTeamService

router = APIRouter(prefix="/agent-teams", dependencies=[Depends(require_owner)])
_service = None


def service():
    global _service
    if _service is None:
        from backend.api import engine
        from backend.storage.db import db
        _service = AgentTeamService(db, engine)
    return _service


class CreateTeam(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,100}$")
    objective: str = Field(min_length=1, max_length=1800)
    cwd: str = Field(default="projects/default", min_length=1, max_length=300)
    implementer_id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    reviewer_id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    max_attempts: int = Field(default=1, ge=1, le=3)
    usage_confirmed: bool


def boundary(operation):
    try:
        return operation()
    except KeyError:
        raise HTTPException(404, "Agent team run not found") from None
    except (ValueError, TypeError) as error:
        raise HTTPException(409, str(error)) from None


@router.get("")
def listing():
    return {"runs": service().list()}


@router.post("", status_code=201)
def create(request: CreateTeam, principal=Depends(require_owner)):
    if request.usage_confirmed is not True:
        raise HTTPException(400, "Confirm that both CLIs use existing included account usage; Kingdom will not purchase credits.")
    values = request.model_dump(exclude={"usage_confirmed"})
    return boundary(lambda: service().create(**values, usage_confirmed=True, owner_id=principal.identity_id))


@router.post("/{ident}/cancel")
def cancel(ident: str):
    return boundary(lambda: service().cancel(ident))
