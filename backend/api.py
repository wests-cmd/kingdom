import os
import time
from enum import Enum
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from backend.security.http_auth import owner_auth, require_owner
from backend.runtime.direct_admission import AdmissionConflict, AdmissionKey, DirectAdmission
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ConfigDict

from backend.runtime.engine import RuntimeEngine
from backend.security.capabilities import ALL_CAPABILITIES, DEFAULT_KNIGHT_CAPABILITIES, PRIVILEGED_CAPABILITIES
from backend.security.risk import CAPABILITY_RISK_MAP
from backend.security.zero_trust import ZeroTrust
from backend.skills.models import Skill, SkillTrustLevel, SkillLifecycleState, SkillDependency, SkillRequirement
from backend.skills.lifecycle import SkillLifecycleManager, SkillLifecycleError
from backend.skills.bundles import SkillBundle, SkillBundleManager
from backend.learning.collector import LearningCollector
from backend.learning.evaluator import LearningEvaluator
from backend.learning.experiment import LearningExperimentRunner

from backend.cluster.identity import KingdomIdentity, KnightIdentity
from backend.cluster.node_registry import node_registry, NodeState
from backend.cluster.pairing import pairing_manager
from backend.cluster.capabilities import capability_authorizer
from backend.cluster.heartbeat import heartbeat_manager
from backend.cluster.audit import audit_logger
from backend.cluster.mobile_pairing import mobile_pairing_manager
from backend.cluster.transport import RPCSecureTransport, RPCMessage
from backend.cluster.task_leasing import TaskLeaseManager, task_lease_manager
from backend.memory.ingestion import knowledge_ingestor
from backend.memory.knowledge_domains import knowledge_domain_manager
from backend.skills.learning_engine import SkillLearningEngine
from backend.integrations.financial import financial_engine
from backend.storage.db import db
from backend.state import STATE
from backend.cluster.release_status import build_revision, release_channel
from backend.system.compatibility import (
    CENTIPEDE_API_CONTRACT_VERSION,
    CENTIPEDE_PROTOCOL,
    KINGDOM_PRODUCT_VERSION,
)

router = APIRouter(dependencies=[Depends(require_owner)])
engine = RuntimeEngine()
zero_trust = engine.security
engine.lease_manager = task_lease_manager

lifecycle_manager = SkillLifecycleManager(
    available_tools=["text.analyze", "code.python.analyze"],
    available_capabilities=["compute"],
    available_models=[],
    granted_permissions=[]
)
# Learning drafts and runtime discovery must share the same existing catalog.
skill_learning_engine = SkillLearningEngine(lifecycle_manager)

bundle_manager = SkillBundleManager(available_skills=[])
learning_collector = LearningCollector()
learning_evaluator = LearningEvaluator(learning_collector)
learning_runner = LearningExperimentRunner(learning_collector, lifecycle_manager=lifecycle_manager)

# Attach skills_manager to runtime engine for MCP server discovery
engine.skills_manager = lifecycle_manager

@router.post("/auth/session")
def establish_owner_session(request: Request, response: Response):
    response.set_cookie("kingdom_session", owner_auth.token, httponly=True,
                        samesite="strict", secure=request.url.scheme == "https", path="/")
    return {"identity": "owner", "identity_type": "human_user"}


# Request Models
class TaskRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=500_000)
    metadata: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: AdmissionKey | None = None

class ModeRequest(BaseModel):
    mode: str

class AutonomyRequest(BaseModel):
    level: int = Field(ge=0, le=5, strict=True)


class EmergencyStopRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    reason: str = Field(min_length=1, max_length=500, pattern=r'\S')


class EmergencyResetRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    stop_id: str = Field(pattern=r'^[a-f0-9]{32}$')

class ModelRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=500_000)
    model: str | None = None
    provider: str | None = None

class MemoryRequest(BaseModel):
    content: str = Field(min_length=1, max_length=10_000)
    metadata: dict[str, Any] = Field(default_factory=dict)
    weight: float = Field(default=1.0, ge=0)

class MapRequest(BaseModel):
    graph: dict[str, Any]

class SecurityAuthorizeRequest(BaseModel):
    actor_id: str = "owner"
    capability: str
    operation: str
    prompt: str | None = None
    token: str | None = None
    approval_id: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)

class SecurityApprovalCreateRequest(BaseModel):
    capability: str
    operation: str
    reason: str = ""
    requesting_actor: str = "owner"
    risk_level: str = "HIGH"
    parameters: dict[str, Any] = Field(default_factory=dict)

class SecurityApprovalDecisionRequest(BaseModel):
    reason: str = "Administrator decision"
    approver: str = "admin"

class PromoteProposalRequest(BaseModel):
    experiment_id: str

class RollbackSkillRequest(BaseModel):
    from_version: str
    to_version: str
    reason: str = "Administrator requested rollback"

class NodePairRequest(BaseModel):
    code: str
    knight_public_identity: dict[str, Any]
    requested_capabilities: list[str] = Field(default_factory=list)
    signature: str | None = None
    is_local: bool = False
    mesh_endpoint: str | None = Field(default=None, max_length=500)

class NodeApproveRequest(BaseModel):
    granted_capabilities: list[str] = Field(default_factory=list)

class NodeRejectRequest(BaseModel):
    reason: str = "Rejected by administrator"

class NodeCapabilitiesRequest(BaseModel):
    granted_capabilities: list[str]

class MobilePairRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    device_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    device_name: str = Field(min_length=1, max_length=100)
    device_public_key_hex: str = Field(min_length=64, max_length=64, pattern=r"^[a-fA-F0-9]+$")
    signature: str = Field(min_length=128, max_length=128, pattern=r"^[a-fA-F0-9]+$")

class TeachSkillRequest(BaseModel):
    name: str
    description: str
    examples: list[str] = Field(default_factory=list)
    department: str = "Workflows"

class UploadKnowledgeRequest(BaseModel):
    content: str
    filename: str = "input.txt"
    domain: str = "General"
    is_source_of_truth: bool = False

class FinancialConnectRequest(BaseModel):
    provider: str
    oauth_token: str

class FinancialOrderRequest(BaseModel):
    symbol: str
    action: str
    shares: int = Field(ge=1)
    limit_price: float = Field(gt=0)

class RPCMessageRequest(BaseModel):
    protocol_version: str
    msg_id: str
    sender_id: str
    target_id: str
    msg_type: str
    payload: dict[str, Any]
    timestamp: float
    signature: str

# --- SYSTEM VERSION & COMPATIBILITY ENDPOINTS ---

@router.get("/api/system/version")
def get_system_version():
    import platform
    mode = os.getenv("KINGDOM_MODE", STATE.get("mode", "production"))
    return {
        "name": "Kingdom",
        "version": STATE.get("version", "unknown"),
        "mode": mode,
        "release_channel": release_channel(),
        "environment": mode,
        "python_version": platform.python_version(),
        "architecture": platform.machine(),
        "os": platform.system(),
        "build_revision": build_revision()
    }

@router.get("/api/system/compatibility")
def get_system_compatibility():
    return {
        "kingdom_version": STATE.get("version", "1.0.0"),
        "version": KINGDOM_PRODUCT_VERSION,
        "release_version": STATE.get("version", "1.0.0"),
        "release_channel": release_channel(),
        "build_revision": build_revision(),
        "contract_version": CENTIPEDE_API_CONTRACT_VERSION,
        "protocol": dict(CENTIPEDE_PROTOCOL),
        "capabilities": sorted(ALL_CAPABILITIES),
        "api_version": "v1",
        "protocol_version": "kingdom.cluster.v1",
        "event_schema_version": "1.0",
        "capability_schema_version": "1.0",
        "auth_version": "zero_trust.v1",
        "minimum_client_version": "1.0.0",
        "minimum_knight_version": "1.0.0",
        "supported_capabilities": sorted(list(ALL_CAPABILITIES)),
        "required_capabilities": sorted(list(DEFAULT_KNIGHT_CAPABILITIES)),
        "feature_flags": {
            "signed_rpc": True,
            "task_fencing": True,
            "durable_tasks": True,
            "zero_trust": True
        }
    }

# --- HEALTH, READINESS & DIAGNOSTICS ENDPOINTS ---

@router.get("/health/live")
def health_liveness():
    return {
        "status": "alive",
        "timestamp": time.time()
    }

@router.get("/health/ready")
def health_readiness():
    # Anonymous readiness only advertises booleans, not internal service names,
    # exception contents, credentials, or the owner-only fleet topology.
    try:
        with db.get_connection() as conn:
            db_ok = conn.execute("SELECT 1").fetchone() is not None
    except Exception:
        db_ok = False
    sec_ok = (zero_trust is not None and
              getattr(zero_trust, "nodes", None) is not None and
              getattr(zero_trust, "approvals", None) is not None)
    try:
        node_registry.list_nodes()
        nodes_ok = True
    except Exception:
        nodes_ok = False
    from backend.main import application_supervisor
    supervision = application_supervisor.status()
    # When app lifespan is not entered (for direct unit-test clients), services
    # are intentionally stopped. A failed/degraded active lifecycle is not ready.
    service_ok = supervision["state"] in {"running", "stopped"}
    runtime_ok = not STATE.get("running") or (
        engine.scheduler.running and engine.scheduler.health()["status"] != "degraded"
    )
    ready = db_ok and sec_ok and nodes_ok and service_ok and runtime_ok
    if not ready:
        raise HTTPException(status_code=503, detail={
            "status": "not_ready", "database": db_ok,
            "security_engine": sec_ok, "node_registry": nodes_ok,
            "service_supervisor": service_ok, "runtime_scheduler": runtime_ok,
        })
    return {
        "status": "ready", "database": "healthy", "security_engine": "healthy",
        "node_registry": "healthy", "service_supervisor": "healthy",
        "timestamp": time.time(),
    }

def _system_metrics():
    """Return measured host values; unavailable observations remain unknown."""
    import shutil
    try:
        import psutil
        memory = psutil.virtual_memory()
    except Exception:
        # Diagnostics must report unknown instead of failing or fabricating a value.
        memory = None

    try:
        disk = shutil.disk_usage("/")
    except Exception:
        disk = None

    total = getattr(memory, "total", None)
    available = getattr(memory, "available", None)
    free = getattr(disk, "free", None)
    return {
        "cpu_cores": os.cpu_count(),
        "memory_total_gb": round(total / (1024**3), 2)
            if type(total) is int and total > 0 else None,
        "memory_available_gb": round(available / (1024**3), 2)
            if type(available) is int and available >= 0 and (type(total) is not int or available <= total) else None,
        "disk_free_gb": round(free / (1024**3), 2)
            if type(free) is int and free >= 0 else None,
    }


def _runtime_ready():
    """Use the existing readiness authority; diagnostic failure is never healthy."""
    try:
        snapshot = health_readiness()
        return isinstance(snapshot, dict) and snapshot.get("status") == "ready"
    except Exception:
        return False


@router.get("/system/check")
def system_check():
    import platform

    metrics = _system_metrics()
    return {
        "os": platform.system(),
        "arch": platform.machine(),
        "python_version": platform.python_version(),
        **metrics,
        "runtime_running": STATE.get("running") is True,
        "runtime_ready": _runtime_ready(),
    }


@router.get("/diagnostics/full-scan")
def run_full_system_diagnostic_scan():
    checks = []
    metrics = _system_metrics()
    cpu_count = metrics["cpu_cores"]
    mem_avail_gb = metrics["memory_available_gb"]
    disk_free_gb = metrics["disk_free_gb"]
    measurements_known = mem_avail_gb is not None and disk_free_gb is not None

    # 1. System Hardware & Storage Check
    sys_status = ("PASS" if measurements_known and disk_free_gb > 1.0 and mem_avail_gb > 0.5
                  else "WARNING")
    if measurements_known:
        message = (f"System has {cpu_count if cpu_count is not None else 'unknown'} CPU cores, "
                   f"{mem_avail_gb}GB available RAM, and {disk_free_gb}GB free disk space.")
    else:
        message = "One or more host resource measurements are unavailable; unknown values are not healthy."
    checks.append({
        "id": "sys.hardware",
        "category": "system",
        "status": sys_status,
        "severity": "HIGH" if sys_status != "PASS" else "INFO",
        "title": "Hardware & Storage Resources",
        "plain_language_message": message,
        "technical_message": f"CPUs={cpu_count}, RAM_Avail_GB={mem_avail_gb}, Disk_Free_GB={disk_free_gb}",
        "evidence": {
            "cpu_cores": cpu_count,
            "mem_avail_gb": mem_avail_gb,
            "disk_free_gb": disk_free_gb,
            "measurements_known": measurements_known,
        },
        "fix_available": False,
        "fix_action": None,
        "requires_permission": False
    })

    # 2. Database Check
    db_ok = False
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM tasks")
            task_cnt = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM knights")
            knight_cnt = cursor.fetchone()[0]
            db_ok = True
    except Exception:
        task_cnt = 0
        knight_cnt = 0
        db_ok = False

    db_status = "PASS" if db_ok else "FAIL"
    checks.append({
        "id": "db.integrity",
        "category": "database",
        "status": db_status,
        "severity": "CRITICAL" if not db_ok else "INFO",
        "title": "SQLite Storage Integrity",
        "plain_language_message": "Kingdom database storage is operational and responsive." if db_ok else "Database storage is unavailable.",
        "technical_message": f"DB_Path={db.db_path}, Tasks_Count={task_cnt}, Knights_Count={knight_cnt}",
        "evidence": {"db_ok": db_ok, "task_cnt": task_cnt, "knight_cnt": knight_cnt},
        "fix_available": not db_ok,
        "fix_action": "init_db",
        "requires_permission": False
    })

    # 3. Security Engine Check
    sec_ok = zero_trust is not None
    pending_approvals = len(zero_trust.approvals.list_requests(status="pending")) if sec_ok else 0
    checks.append({
        "id": "sec.zero_trust",
        "category": "security",
        "status": "PASS" if sec_ok else "FAIL",
        "severity": "CRITICAL" if not sec_ok else "INFO",
        "title": "Zero-Trust Security Engine",
        "plain_language_message": f"Zero-trust prompt firewall and capability authorizations active. {pending_approvals} pending approvals.",
        "technical_message": f"ZeroTrust_Active={sec_ok}, Pending_Approvals={pending_approvals}",
        "evidence": {"zero_trust_active": sec_ok, "pending_approvals": pending_approvals},
        "fix_available": False,
        "fix_action": None,
        "requires_permission": False
    })

    # 4. Runtime readiness uses the same health contract as /health/ready.
    runtime_ready = _runtime_ready()
    checks.append({
        "id": "runtime.readiness",
        "category": "runtime",
        "status": "PASS" if runtime_ready else "FAIL",
        "severity": "INFO" if runtime_ready else "HIGH",
        "title": "Runtime Readiness",
        "plain_language_message": "The existing health check confirms readiness." if runtime_ready else "Runtime readiness could not be confirmed; inspect health and service status.",
        "technical_message": f"Readiness source=/health/ready, ready={runtime_ready}",
        "evidence": {"ready": runtime_ready, "source": "/health/ready"},
        "fix_available": False,
        "fix_action": None,
        "requires_permission": False
    })

    # 5. Node liveness comes from authoritative state plus a fresh heartbeat,
    # never the independent presentation/status label such as idle or busy.
    registry_ok = True
    try:
        node_list = node_registry.list_nodes()
        if not isinstance(node_list, (list, tuple)):
            raise TypeError("Node registry returned an invalid snapshot")
    except Exception:
        node_list = []
        registry_ok = False

    observed_at = time.time()
    heartbeat_window_seconds = 60
    connected_nodes = []
    for node in node_list:
        if isinstance(node, dict):
            node_state = node.get("node_state")
            heartbeat = node.get("last_heartbeat")
        else:
            node_state = getattr(node, "node_state", None)
            heartbeat = getattr(node, "last_heartbeat", None)
        if isinstance(node_state, Enum):
            node_state = node_state.value
        fresh_heartbeat = (
            type(heartbeat) in (int, float)
            and heartbeat <= observed_at
            and observed_at - heartbeat <= heartbeat_window_seconds
        )
        if node_state == NodeState.CONNECTED.value and fresh_heartbeat:
            connected_nodes.append(node)

    if not registry_ok:
        node_status = "FAIL"
        node_message = "The node registry could not be read."
    elif connected_nodes:
        node_status = "PASS"
        node_message = (f"{len(connected_nodes)} node(s) have connected state and a heartbeat "
                        f"within the last {heartbeat_window_seconds} seconds.")
    else:
        node_status = "WARNING"
        node_message = (f"No node has connected state and a heartbeat within the last "
                        f"{heartbeat_window_seconds} seconds.")

    checks.append({
        "id": "cluster.nodes",
        "category": "cluster",
        "status": node_status,
        "severity": "CRITICAL" if not registry_ok else ("INFO" if connected_nodes else "MEDIUM"),
        "title": "Distributed Node Registry",
        "plain_language_message": node_message,
        "technical_message": (f"Registry_Ready={registry_ok}, Total_Nodes={len(node_list)}, "
                              f"Fresh_Connected_Nodes={len(connected_nodes)}, "
                              f"Heartbeat_Window_Seconds={heartbeat_window_seconds}"),
        "evidence": {
            "registry_ready": registry_ok,
            "total_nodes": len(node_list),
            "connected_nodes": len(connected_nodes),
            "heartbeat_window_seconds": heartbeat_window_seconds,
        },
        "fix_available": registry_ok and len(node_list) == 0,
        "fix_action": "register_local_knights" if registry_ok and len(node_list) == 0 else None,
        "requires_permission": False
    })

    overall_status = "PASS"
    if any(c["status"] == "FAIL" for c in checks):
        overall_status = "FAIL"
    elif any(c["status"] == "WARNING" for c in checks):
        overall_status = "WARNING"

    return {
        "status": overall_status,
        "timestamp": observed_at,
        "kingdom_version": STATE.get("version", "1.0.0"),
        "checks": checks
    }


@router.get("/diagnostics/export")
def export_diagnostics():
    import platform
    k_identity = KingdomIdentity.get_or_create()

    # Sanitized diagnostic payload (NO PRIVATE KEYS, SECRET TOKENS OR RAW SESSIONS)
    nodes = node_registry.list_nodes()
    sanitized_nodes = [
        {
            "id": n.node_id,
            "role": n.role.value if isinstance(n.role, Enum) else str(n.role),
            "node_state": n.status.value if isinstance(n.status, Enum) else str(n.status),
            "fingerprint": n.fingerprint,
            "health": n.health,
            "granted_capabilities": n.granted_capabilities or []
        }
        for n in nodes
    ]

    return {
        "kingdom_version": STATE.get("version", "1.0.0"),
        "timestamp": time.time(),
        "system": {
            "os": platform.system(),
            "arch": platform.machine(),
            "python_version": platform.python_version()
        },
        "commander_identity": {
            "node_id": k_identity.node_id,
            "fingerprint": k_identity.fingerprint
        },
        "node_summary": {
            "total_nodes": len(sanitized_nodes),
            "nodes": sanitized_nodes
        },
        "security_status": {
            "mode": "zero_trust",
            "capabilities_count": len(ALL_CAPABILITIES)
        }
    }

# --- RUNTIME ENDPOINTS ---

@router.get("/status")
def runtime_status():
    return engine.status()

@router.post("/start")
async def start():
    return await engine.start()

@router.post("/stop")
async def stop():
    return await engine.stop()


@router.post('/runtime/emergency-stop')
def emergency_stop(request: EmergencyStopRequest):
    return engine.emergency_stop('owner', request.reason)


@router.get('/runtime/emergency-stop')
def emergency_status():
    state = engine.lease_manager.emergency_status()
    return {'latched': state is not None, 'stop': state}


@router.post('/runtime/emergency-stop/reset')
def emergency_reset(request: EmergencyResetRequest):
    try:
        return engine.reset_emergency_stop('owner', request.stop_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error

@router.get("/mode")
def mode():
    return {"mode": engine.get_mode()}

@router.get("/runtime/policy")
def get_execution_policy():
    return engine.execution_policy.get()

@router.put("/runtime/policy")
def update_execution_policy(request: AutonomyRequest):
    try:
        return engine.set_autonomy(request.level)
    except PermissionError as error:
        raise HTTPException(409, str(error)) from error

@router.put("/mode")
def set_mode(request: ModeRequest):
    try:
        return engine.set_mode(request.mode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@router.post("/tasks", status_code=status.HTTP_201_CREATED)
def create_task(request: TaskRequest, principal=Depends(require_owner)):
    if any(key.startswith('_mission') or key == 'mission_id' for key in request.metadata):
        raise HTTPException(400, 'Mission control fields belong to the reviewed mission planner')
    if request.metadata.get("actor_id", "owner") != "owner" or request.metadata.get("actor", "owner") != "owner":
        raise HTTPException(status_code=403, detail="Task actor must be the authenticated owner")
    metadata = dict(request.metadata)
    if {'request_origin', 'conversation_request_id'} & metadata.keys():
        raise HTTPException(400, 'Internal request lineage cannot be supplied as task metadata')
    metadata["actor_id"] = "owner"
    metadata["actor"] = "owner"
    admission = None
    if request.idempotency_key is not None:
        try:
            admission = DirectAdmission.bind(principal.identity_id, "task",
                                             request.idempotency_key, prompt=request.prompt, metadata=metadata)
            retained = engine.tasks.retained_admission(admission)
        except AdmissionConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, "Task parameters must be valid JSON values") from exc
        if retained is not None:
            return retained
    if 'project_test' in metadata:
        from backend.runtime.project_tests import validate_metadata
        try:
            validate_metadata(metadata)
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc
    attachments = metadata.get('attachment_ids', [])
    if not isinstance(attachments, list) or len(attachments) > 20 or not all(isinstance(item, str) for item in attachments):
        raise HTTPException(400, 'Use at most 20 valid attachment identifiers')
    if attachments:
        from backend.runtime.attachments import AttachmentStore
        try:
            for ident in attachments: AttachmentStore(db).get(ident)
        except (KeyError, ValueError) as error: raise HTTPException(400, 'Attachment not found') from error
    try:
        if admission is not None:
            return engine.submit_task(request.prompt, metadata, admission=admission)
        return engine.submit_task(request.prompt, metadata)
    except AdmissionConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get("/tasks")
def list_tasks(task_status: str | None = Query(default=None, alias="status")):
    return engine.tasks.list(task_status)


@router.get('/tasks/{task_id}/build-artifacts/{name:path}')
def download_build_artifact(task_id: str, name: str):
    import base64
    from pathlib import PurePosixPath
    from urllib.parse import quote
    from backend.runtime.remote_build import TOOL, relative_name, verify
    task=engine.tasks.get(task_id)
    if not task or task.get('metadata',{}).get('tool')!=TOOL:
        raise HTTPException(404,'Build artifact not found')
    result=task.get('result') or {}
    if (task.get('status','').lower()!='completed' or result.get('verification',{}).get('state')!='VERIFIED'
            or not result.get('executed_by') or result['executed_by']!=task.get('assigned_knight')):
        raise HTTPException(409,'Build completion has not been verified')
    try:
        relative_name(name)
        outcome=result['output']
        if outcome.get('kind')!='native_tool' or outcome.get('tool')!=TOOL:
            raise ValueError('Mismatched build outcome')
        output=outcome['output']
        verify(task,output)  # Recheck source/lease binding and every actual artifact byte.
    except (ValueError,TypeError,KeyError,AttributeError) as error:
        raise HTTPException(409,'Build evidence changed or could not be verified') from error
    if name not in output['artifacts']:
        raise HTTPException(404,'Build artifact not found')
    content=base64.b64decode(output['artifacts'][name]['base64'],validate=True)
    return Response(content,media_type='application/octet-stream',headers={
        'Content-Disposition':"attachment; filename*=UTF-8''"+quote(PurePosixPath(name).name,safe=''),
        'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
        'X-Artifact-SHA256':output['artifacts'][name]['sha256']})

@router.get('/tasks/{task_id}/test-report')
def project_test_report(task_id: str):
    task = engine.tasks.get(task_id)
    if task is None or 'project_test' not in task.get('metadata', {}):
        raise HTTPException(404, 'Project test task not found')
    from backend.runtime.project_tests import report
    try:
        return report(task)
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(409, 'Persisted project test descriptor is invalid') from exc


@router.get("/tasks/{task_id}/timeline")
def task_timeline(task_id: str, limit: int = Query(default=60, ge=1, le=100)):
    """Read-only, owner-authenticated, persisted task events without event payloads."""
    task = engine.tasks.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    from backend.storage.repository import event_repo
    try:
        # Repository returns newest-first. Never expose payload, prompt, secrets,
        # stack traces, arbitrary source strings or worker-generated text here.
        rows = event_repo.query(task_id=task_id, limit=limit + 1)
    except Exception:
        raise HTTPException(status_code=503, detail="Task timeline unavailable") from None
    events = []
    for row in reversed(rows[:limit]):
        if row.get("task_id") != task_id:
            continue
        events.append({
            "event_id": row.get("event_id"),
            "event_type": row.get("event_type"),
            "timestamp": row.get("timestamp"),
        })
    return {
        "task_id": task_id,
        "events": events,
        "truncated": len(rows) > limit,
        "notice": "These are persisted event records, not proof of external side effects or a complete execution trace.",
    }


@router.get("/tasks/{task_id}")
def get_task(task_id: str):
    task = engine.tasks.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task

class TaskResultRequest(BaseModel):
    task_id: str
    executed_by: str
    output: Any
    timestamp: float = Field(default_factory=time.time)

@router.post("/tasks/{task_id}/result")
def submit_task_result(task_id: str, request: TaskResultRequest):
    raise HTTPException(status_code=410, detail="Unsigned results are disabled; submit an identity-bound signed task_result RPC with the active lease.")

@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str):
    try:
        return engine.cancel_task(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@router.get("/events")
def event_history(limit: int = Query(default=50, ge=1, le=200), event_type: str | None = None):
    events = engine.events.history(200 if event_type else limit)
    return [event for event in events if not event_type or event["event_type"] == event_type][-limit:]

@router.get("/notifications")
def notification_history(limit: int = Query(default=50, ge=1, le=100)):
    """Durable, owner-only recent events for the UI: never expose payload contents."""
    from backend.storage.repository import event_repo
    allowed = {
        "task.failed", "task.completed", "task.cancelled", "task.recovery_required",
        "governance.approval_required", "runtime.scheduler_tick_error",
    }
    try:
        rows = event_repo.query(limit=300)  # Newest first, bounded database read.
    except Exception:
        raise HTTPException(status_code=503, detail="Notification history unavailable") from None
    messages = []
    for event in rows:
        if event.get("event_type") not in allowed:
            continue
        messages.append({
            "event_id": event.get("event_id"),
            "event_type": event.get("event_type"),
            "timestamp": event.get("timestamp"),
            "task_id": event.get("task_id"),
        })
        if len(messages) >= limit:
            break
    return list(reversed(messages))


@router.get("/knights")
def knights():
    return engine.swarm.status()

@router.get("/models")
async def model_health():
    return await engine.models.health()

@router.post("/models/generate")
async def generate(request: ModelRequest):
    from backend.runtime.agent_activity import AgentRejection
    try:
        return await engine.models.generate(request.prompt, request.model, request.provider)
    except AgentRejection as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=503, detail="The model computer is busy; retry when it is available") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/models/stream")
async def stream(request: ModelRequest):
    from backend.runtime.agent_activity import AgentRejection
    from starlette.background import BackgroundTask

    provider = request.provider or engine.models.default_provider
    if provider != "ollama":
        raise HTTPException(status_code=503, detail="Streaming currently requires the Ollama provider")
    admission = engine.models.legacy_ollama_admission()
    try:
        await admission.__aenter__()
    except AgentRejection as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=503, detail="The model computer is busy; retry when it is available") from exc

    released = False

    async def release_admission():
        nonlocal released
        if not released:
            released = True
            await admission.__aexit__(None, None, None)

    async def events():
        try:
            async for token in engine.models._stream_admitted(request.prompt, request.model, provider):
                yield f"data: {token}\n\n"
        finally:
            await release_admission()

    try:
        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            background=BackgroundTask(release_admission),
        )
    except BaseException:
        await release_admission()
        raise


@router.get("/memory")
def memory_entries(limit: int = Query(default=100, ge=1, le=500)):
    return engine.memory.entries(limit)

@router.post("/memory", status_code=status.HTTP_201_CREATED)
def add_memory(request: MemoryRequest):
    entry = engine.memory.add(request.content, request.metadata, request.weight)
    engine.events.publish("memory.recorded", {"entry_id": entry["id"]})
    return entry

@router.get("/memory/search")
def search_memory(query: str = Query(min_length=1), limit: int = Query(default=5, ge=1, le=50)):
    return engine.memory.search(query, limit)

@router.get("/memory/graph")
def memory_graph():
    return engine.memory.graph()

@router.post("/memory/snapshot", status_code=status.HTTP_201_CREATED)
def memory_snapshot():
    return {"path": engine.memory.snapshot()}

@router.get("/maps")
def list_maps():
    return engine.maps.list()

@router.post("/maps/{name}", status_code=status.HTTP_201_CREATED)
def export_map(name: str, request: MapRequest):
    try:
        return {"path": engine.maps.export(name, request.graph)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@router.get("/maps/{name}")
def import_map(name: str):
    try:
        return engine.maps.load(name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

# --- SKILLS API ENDPOINTS ---

@router.get("/skills")
def list_skills():
    return [s.model_dump() for s in lifecycle_manager.skills.values()]

@router.get("/skills/map")
def get_skill_map():
    return lifecycle_manager.skill_map.get_map_structure()

@router.get("/skills/{skill_id}/readiness")
def check_skill_readiness(skill_id: str):
    skill = lifecycle_manager.skills.get(skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail=f"Skill '{skill_id}' not found.")
    return lifecycle_manager.skill_map.check_readiness(
        skill=skill,
        available_tools=lifecycle_manager.available_tools,
        available_capabilities=lifecycle_manager.available_capabilities,
        available_models=lifecycle_manager.available_models,
        granted_permissions=lifecycle_manager.granted_permissions
    )

@router.post("/skills", status_code=status.HTTP_201_CREATED)
def save_skill(skill: Skill):
    return lifecycle_manager.save(skill).model_dump()

@router.post("/skills/{skill_id}/install")
def install_skill(skill_id: str):
    try:
        return lifecycle_manager.install(skill_id).model_dump()
    except SkillLifecycleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/skills/{skill_id}/activate")
def activate_skill(skill_id: str, approval_id: str | None = None):
    if not approval_id or not engine.security.approvals.consume(approval_id, actor_id="owner", capability="system.admin", operation="activate_skill", parameters={"skill_id": skill_id}):
        raise HTTPException(status_code=403, detail="An exact, unused human approval is required to activate this skill")
    try:
        return lifecycle_manager.activate(skill_id, governance_approved=True).model_dump()
    except SkillLifecycleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/skills/{skill_id}/deactivate")
def deactivate_skill(skill_id: str):
    try:
        return lifecycle_manager.deactivate(skill_id).model_dump()
    except SkillLifecycleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.delete("/skills/{skill_id}")
def remove_skill(skill_id: str):
    try:
        return lifecycle_manager.remove(skill_id).model_dump()
    except SkillLifecycleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

# --- LEARNING API ENDPOINTS ---

@router.get("/learning/activity")
def get_learning_activity():
    return {
        "proposals": [p.model_dump() for p in learning_evaluator.proposals],
        "experiments": [e.model_dump() for e in learning_runner.experiments.values()],
        "promotions": [p.model_dump() for p in learning_runner.promotions],
        "rollbacks": [r.model_dump() for r in learning_runner.rollbacks]
    }

@router.post("/learning/proposals/{proposal_id}/promote")
def promote_learning_proposal(proposal_id: str, request: PromoteProposalRequest):
    proposal = next((p for p in learning_evaluator.proposals if p.id == proposal_id), None)
    if not proposal:
        raise HTTPException(status_code=404, detail="Improvement proposal not found")
    try:
        rec = learning_runner.promote_candidate(
            experiment_id=request.experiment_id,
            proposal=proposal,
            promoter="admin",
            governance_level=3
        )
        return rec.model_dump()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/learning/skills/{skill_id}/rollback")
def rollback_skill(skill_id: str, request: RollbackSkillRequest):
    rec = learning_runner.trigger_rollback(
        skill_id=skill_id,
        from_version=request.from_version,
        to_version=request.to_version,
        reason=request.reason
    )
    return rec.model_dump()

# --- SECURITY API ENDPOINTS ---

@router.get("/security/status")
def security_status():
    pending_approvals = engine.security.approvals.list_requests(status="pending")
    return {
        "enabled": True,
        "zero_trust": True,
        "deny_by_default": True,
        "capabilities_count": len(ALL_CAPABILITIES),
        "mode": "zero_trust",
        "registered_nodes": len(engine.security.nodes.list_nodes()),
        "pending_approvals_count": len(pending_approvals),
        "audit_logs_count": len(engine.security.audit.history(limit=1000)),
    }

@router.get("/security/policies")
def security_policies():
    return {
        "all_capabilities": sorted(list(ALL_CAPABILITIES)),
        "default_knight_capabilities": sorted(list(DEFAULT_KNIGHT_CAPABILITIES)),
        "privileged_capabilities": sorted(list(PRIVILEGED_CAPABILITIES)),
        "risk_mapping": {cap: risk.value for cap, risk in CAPABILITY_RISK_MAP.items()},
    }

@router.get("/security/permissions")
def security_permissions():
    nodes = engine.security.nodes.list_nodes()
    return {"nodes": nodes}

@router.post("/security/authorize")
def security_authorize(request: SecurityAuthorizeRequest):
    if request.actor_id != "owner":
        raise HTTPException(status_code=403, detail="Actor impersonation is forbidden")
    return engine.security.authorize(
        actor_id="owner",
        capability=request.capability,
        operation=request.operation,
        prompt=request.prompt,
        token=owner_auth.token,
        parameters=request.parameters,
        approval_id=request.approval_id,
    )

@router.get("/security/approvals")
def security_list_approvals(approval_status: str | None = Query(default=None, alias="status")):
    return engine.security.approvals.list_requests(status=approval_status)

@router.post("/security/approvals", status_code=status.HTTP_201_CREATED)
def security_create_approval(request: SecurityApprovalCreateRequest):
    if request.requesting_actor != "owner":
        raise HTTPException(status_code=403, detail="Approval actor must be the authenticated owner")
    return engine.security.approvals.create_request(
        capability=request.capability,
        operation=request.operation,
        reason=request.reason,
        requesting_actor=request.requesting_actor,
        risk_level=request.risk_level,
        parameters=request.parameters,
    )

@router.post("/security/approvals/{approval_id}/approve")
def security_approve(approval_id: str, request: SecurityApprovalDecisionRequest | None = None):
    approver = "owner"
    try:
        req = engine.security.approvals.approve(approval_id, approver=approver)
        for task in engine.tasks.list("WAITING_APPROVAL"):
            if task.get("metadata", {}).get("approval_id") == approval_id:
                engine.tasks.transition_task(task["id"], "queued")
        engine.security.audit.record(
            actor=approver,
            operation="approve",
            capability=req["capability"],
            decision="ALLOWED",
            reason="Human approval granted",
            approval_id=approval_id,
        )
        return req
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/security/approvals/{approval_id}/deny")
def security_deny(approval_id: str, request: SecurityApprovalDecisionRequest | None = None):
    denier = "owner"
    reason = request.reason if request else "Denied by administrator"
    try:
        req = engine.security.approvals.deny(approval_id, reason=reason, denier=denier)
        for task in engine.tasks.list("WAITING_APPROVAL"):
            if task.get("metadata", {}).get("approval_id") == approval_id:
                cancelled = engine.tasks.transition_task(task["id"], "cancelled", {"error": reason})
                engine.events.publish("task.cancelled", cancelled)
        engine.security.audit.record(
            actor=denier,
            operation="deny",
            capability=req["capability"],
            decision="DENIED",
            reason=f"Human approval denied: {reason}",
            approval_id=approval_id,
        )
        return req
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get("/security/audit")
def security_audit(
    limit: int = Query(default=100, ge=1, le=1000),
    actor: str | None = Query(default=None),
    decision: str | None = Query(default=None),
    capability: str | None = Query(default=None),
):
    return engine.security.audit.history(limit=limit, actor=actor, decision=decision, capability=capability)

# --- CLUSTER / MULTI-NODE ENDPOINTS ---

@router.get("/nodes/identity")
def get_kingdom_identity():
    k_identity = KingdomIdentity.get_or_create()
    return k_identity.get_public_identity()

@router.get("/nodes")
def list_cluster_nodes(node_state: str | None = Query(default=None)):
    state_filter = NodeState(node_state) if node_state else None
    nodes = node_registry.list_nodes(state=state_filter)
    return [n.to_dict() for n in nodes]

@router.get("/nodes/pending")
def list_pending_nodes():
    nodes = node_registry.list_nodes(state=NodeState.PENDING_APPROVAL)
    return [n.to_dict() for n in nodes]

@router.get("/nodes/{node_id}/status")
def public_node_status(node_id: str):
    node = node_registry.get_node(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    return {"node_state": node.node_state, "granted_capabilities": node.granted_capabilities}


@router.get("/nodes/{node_id}")
def get_cluster_node(node_id: str):
    node = node_registry.get_node(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found in cluster registry")
    return node.to_dict()

@router.post("/nodes/rpc")
def handle_cluster_rpc(request: RPCMessageRequest):
    k_identity = KingdomIdentity.get_or_create()
    transport = RPCSecureTransport(k_identity)

    msg_dict = request.model_dump()
    verified = transport.verify_and_unwrap_message(msg_dict, expected_target_id=k_identity.node_id)
    if not verified.get("valid"):
        raise HTTPException(status_code=403, detail=verified.get("error"))

    sender_id = verified["sender_id"]
    msg_type = verified["msg_type"]
    payload = verified["payload"]
    if msg_type=='mesh_group_request':
        from backend.cluster.shared_groups import configured
        try:result=configured().receive(sender_id,payload)
        except PermissionError as error:raise HTTPException(403,str(error)) from error
        except (ValueError,KeyError,TypeError) as error:raise HTTPException(409,'Shared group edit was rejected; refresh the current layout') from error
        return transport.create_signed_message(sender_id,'mesh_group_result',result)
    if msg_type in {'mesh_roster_request', 'mesh_roster_response'}:
        from backend.cluster.mesh_api import membership
        try:
            mesh = membership()
            if msg_type == 'mesh_roster_request':
                return transport.create_signed_message(sender_id, 'mesh_roster_response', mesh.export(sender_id))
            return mesh.receive(sender_id, payload)
        except (ValueError, KeyError, TypeError) as error:
            raise HTTPException(403, 'Membership synchronization rejected') from error
    if payload.get("node_id", sender_id) != sender_id:
        raise HTTPException(status_code=403, detail="RPC payload identity differs from authenticated sender")

    if msg_type == 'knight_management':
        from backend.runtime.knight_management import dispatch
        try:
            result = dispatch(sender_id, payload.get('operation'), payload.get('arguments', {}))
        except PermissionError as error:
            raise HTTPException(403, str(error)) from error
        except (ValueError, KeyError) as error:
            raise HTTPException(400, str(error)) from error
        return transport.create_signed_message(sender_id, 'knight_management_result', {
            'request_id': msg_dict['msg_id'], 'operation': payload.get('operation'), 'result': result})

    if msg_type == 'vault_sync_push':
        from backend.memory.vault_sync_api import receive_verified
        return receive_verified(sender_id,payload,transport)

    if msg_type in {"heartbeat", "inventory_snapshot"}:
        metrics = payload.get('load_metrics', {})
        if not isinstance(metrics, dict) or any(type(metrics.get(key)) not in (int, float) or not 0 <= metrics[key] <= 100 for key in metrics if key in {'cpu_percent', 'memory_percent'}):
            raise HTTPException(400, 'Invalid load measurements')
        try:
            measured={key: metrics[key] for key in ('cpu_percent', 'memory_percent') if key in metrics}
            if 'power' in metrics:
                from backend.cluster.power_policy import validate_power
                measured['power']=validate_power(metrics['power'])
            res = heartbeat_manager.ping(sender_id, load_metrics=measured, apprentice_inventory=payload.get('apprentice_inventory'),
                                         native_analysis_return=payload.get('native_analysis_return') is True)
        except ValueError as error: raise HTTPException(400, str(error)) from error
        if not res.get('success'): raise HTTPException(403, res.get('error', 'Peer report denied'))
        result = {"status": "ok", "ping": res}
        if msg_type == 'heartbeat':
            from backend.cluster.apprentice_inventory import local_inventory
            from backend.cluster.local_load import local_load_metrics
            result['inventory_proof'] = transport.create_signed_message(sender_id, 'inventory_snapshot', {'node_id': k_identity.node_id, 'request_id': msg_dict['msg_id'], 'apprentice_inventory': local_inventory(), 'load_metrics': local_load_metrics(), 'native_analysis_return': True})
        return result

    elif msg_type == 'group_task_assign':
        from backend.cluster.hierarchy_api import hierarchy
        with engine.dispatch_lock:
            task = engine.tasks.repo.get(payload.get('task_id', ''))
            if not task or task['status'] != 'queued':
                raise HTTPException(409, 'Only queued group work can be assigned')
            group_id = task.get('metadata', {}).get('group_id')
            try:
                hierarchy.authorize_assignment(sender_id, group_id, payload.get('target_node'))
            except PermissionError as error:
                raise HTTPException(403, str(error)) from error
            try:
                updated=engine.tasks.assign_queued_group_task(task['id'],task['version'],group_id,payload['target_node'])
            except ValueError as error:
                raise HTTPException(409, 'Group task changed or is not eligible for assignment') from error
        return {'status':'ok','task_id':updated['id']}

    elif msg_type == 'native_analysis_execute':
        from backend.cluster.federation_api import configured_analysis_worker
        from backend.cluster.peer_analysis_return import AnalysisReturn
        try:
            result = AnalysisReturn(configured_analysis_worker()).receive(sender_id, payload)
        except PermissionError as error:
            raise HTTPException(403, 'Native analysis is held by current authority, capacity or lease') from error
        except (ValueError, KeyError, TypeError) as error:
            raise HTTPException(400, 'Invalid bounded native analysis offer') from error
        return transport.create_signed_message(sender_id, 'task_result', {**result, 'request_id': msg_dict['msg_id']})

    elif msg_type == "task_poll":
        if payload.get('require_running') is True and not engine.status()['running']:
            return {'status':'ok','tasks':[]}
        supported_tools = payload.get("supported_tools")
        if supported_tools is not None:
            analysis_tools = {"text.analyze@1.0.0", "code.python.analyze@1.0.0"}
            if (not isinstance(supported_tools, list) or not supported_tools
                    or len(supported_tools) > len(analysis_tools)
                    or any(not isinstance(tool, str) or tool not in analysis_tools for tool in supported_tools)
                    or len(set(supported_tools)) != len(supported_tools)):
                raise HTTPException(400, "supported_tools must list distinct native analysis tools")
        if engine.execution_policy.get()["level"] == 0:
            return {"status": "ok", "tasks": []}
        tasks = engine.tasks.list("queued")
        assigned_tasks = []
        for t in tasks:
            meta = t.get("metadata", {})
            if supported_tools is not None and meta.get("tool") not in supported_tools:
                continue  # Filter before claiming: unsupported tasks retain their original queue/lease state.
            assigned_k = t.get("assigned_knight") or meta.get("assigned_knight")
            is_remote = meta.get("execution_target") == "remote" or (assigned_k and assigned_k not in engine.swarm.registry._knights)
            required_capability = meta.get("capability", "compute")
            if is_remote and (assigned_k == sender_id or assigned_k is None) and capability_authorizer.is_capability_granted(sender_id, required_capability):
                task_id = t["id"]
                claimed = engine.dispatch_remote_task(task_id, sender_id, required_capability, task_lease_manager)
                if claimed:
                    assigned_tasks.append(claimed)
                    break
        result = {"status": "ok", "tasks": assigned_tasks}
        if assigned_tasks and supported_tools is not None:
            result['analysis_lease'] = task_lease_manager.leases[assigned_tasks[0]['id']].model_dump()
        return result

    elif msg_type == "task_result":
        with engine.dispatch_lock:
            task_id = payload.get("task_id")
            executed_by = payload.get("executed_by") or sender_id
            if executed_by != sender_id:
                raise HTTPException(status_code=403, detail="Result identity differs from authenticated sender")
            # Never substitute the first lease sequence for an omitted token.
            # The durable lease manager enforces exact integer type and equality.
            fencing_token = payload.get("fencing_token")
            output = payload.get("output")
            # Read the current durable task version; the cache is only a projection.
            task = engine.tasks.repo.get(task_id)
            if not task or task["status"].lower() != "leased" or payload.get("lease_id") != task.get("lease_id"):
                raise HTTPException(status_code=403, detail="Result must refer to the exact active task lease")
            required_capability = task.get("metadata", {}).get("capability", "compute")
            if not capability_authorizer.is_capability_granted(sender_id, required_capability):
                raise HTTPException(status_code=403, detail="Worker no longer holds the task capability")

            node = node_registry.get_node(executed_by)
            if not node:
                raise HTTPException(status_code=403, detail=f"Executing node '{executed_by}' is not registered.")

            state_val = node.node_state
            if state_val in [NodeState.REVOKED.value, NodeState.REJECTED.value, NodeState.QUARANTINED.value, NodeState.PENDING_APPROVAL.value]:
                raise HTTPException(status_code=403, detail=f"Executing node '{executed_by}' is in restricted state: {state_val}.")
            if task.get("assigned_knight") != executed_by:
                raise HTTPException(status_code=403, detail="Result sender is not the current task assignee")

            try:
                # Reject stale/expired generations before validating an untrusted result.
                # This read is only an early filter: accept_leased_result rechecks every
                # authority input atomically with the durable terminal transition.
                task_lease_manager.validate_lease_execution(task_id, executed_by, fencing_token)
                if payload.get("status") == "failed":
                    failed = engine.tasks.accept_leased_result(
                        task_lease_manager, task_id, executed_by, payload.get("lease_id"),
                        fencing_token, task["version"],
                        error="Remote operation failed: " + str(payload.get("error", "No verified outcome"))[:500],
                    )
                    engine.events.publish("task.failed", failed)
                    return {"status": "ok", "failed": failed}

                from backend.runtime.execution import verify_request_result
                try:
                    verification = verify_request_result(task, output, allow_local_model=False)
                except Exception as exc:
                    raise HTTPException(status_code=422, detail="Independent result verification failed") from exc
                completed = engine.tasks.accept_leased_result(
                    task_lease_manager, task_id, executed_by, payload.get("lease_id"),
                    fencing_token, task["version"],
                    result={"output": output, "executed_by": sender_id, "verification": verification},
                )
            except PermissionError as exc:
                raise HTTPException(
                    status_code=403,
                    detail="Task lease, node state, or capability changed before result acceptance",
                ) from exc
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail="Task result could not be durably accepted") from exc
            engine.memory.record_task(completed)
            engine.events.publish("task.completed", {"task_id": task_id, "executed_by": executed_by})
            return {"status": "ok", "completed": completed}

    else:
        return {"status": "ok", "message": f"RPC msg_type '{msg_type}' processed."}

@router.post("/nodes/invitation", status_code=status.HTTP_201_CREATED)
def create_pairing_invitation(ttl_seconds: int = Query(default=600, ge=60, le=3600)):
    return pairing_manager.create_invitation(ttl_seconds=ttl_seconds)

@router.post("/nodes/pair")
def process_node_pairing(request: NodePairRequest):
    k_identity = KingdomIdentity.get_or_create()
    req_payload = {
        "code": request.code,
        "expected_kingdom_id": k_identity.node_id,
        "knight_public_identity": request.knight_public_identity,
        "requested_capabilities": request.requested_capabilities,
        "signature": request.signature,
        "mesh_endpoint": request.mesh_endpoint,
        "is_local": request.is_local
    }
    res = pairing_manager.process_pairing_request(req_payload)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    audit_logger.log_event("pairing_requested", res["node_id"], k_identity.node_id, req_payload)
    return res

@router.post("/nodes/{node_id}/approve")
def approve_cluster_node(node_id: str, request: NodeApproveRequest):
    k_identity = KingdomIdentity.get_or_create()
    try:
        node = capability_authorizer.approve_node_and_capabilities(node_id, request.granted_capabilities)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    audit_logger.log_event("node_approved", node_id, k_identity.node_id, {"granted": request.granted_capabilities})
    return node

@router.post("/nodes/{node_id}/reject")
def reject_cluster_node(node_id: str, request: NodeRejectRequest):
    k_identity = KingdomIdentity.get_or_create()
    try:
        node = node_registry.update_node_state(node_id, NodeState.REJECTED, reason=request.reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    audit_logger.log_event("node_rejected", node_id, k_identity.node_id, {"reason": request.reason})
    return node

@router.post("/nodes/{node_id}/revoke")
def revoke_cluster_node(node_id: str, reason: str = Query(default="Administrator revoked node")):
    k_identity = KingdomIdentity.get_or_create()
    try:
        node = capability_authorizer.revoke_node(node_id, reason=reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    audit_logger.log_event("node_revoked", node_id, k_identity.node_id, {"reason": reason})
    return node

@router.post("/nodes/{node_id}/reconnect")
def reconnect_cluster_node(node_id: str):
    node = node_registry.get_node(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    res = heartbeat_manager.ping(node_id)
    return res

@router.get("/nodes/{node_id}/health")
def check_node_health(node_id: str):
    node = node_registry.get_node(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    state_val = node.status.value if isinstance(node.status, Enum) else str(node.status)
    return {
        "id": node_id,
        "health": node.health,
        "node_state": state_val,
        "last_heartbeat": node.last_heartbeat
    }

@router.get("/nodes/{node_id}/capabilities")
def get_node_capabilities(node_id: str):
    node = node_registry.get_node(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    return {
        "requested_capabilities": node.capabilities or [],
        "granted_capabilities": node.granted_capabilities or []
    }

@router.post("/nodes/{node_id}/capabilities")
def update_node_capabilities(node_id: str, request: NodeCapabilitiesRequest):
    try:
        node = capability_authorizer.update_capabilities(node_id, request.granted_capabilities)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    return node

# --- MOBILE GATEWAY ENDPOINTS ---

@router.post("/mobile/challenge", status_code=status.HTTP_201_CREATED)
def create_mobile_pairing_challenge(ttl_seconds: int = Query(default=300, ge=60, le=1800)):
    return mobile_pairing_manager.create_pairing_challenge(ttl_seconds=ttl_seconds)

@router.post("/mobile/pair")
def process_mobile_pairing(request: MobilePairRequest):
    res = mobile_pairing_manager.process_mobile_pairing(request.model_dump())
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    return res

@router.post("/mobile/session/status")
def mobile_session_status(request: Request):
    authorization = request.headers.get("Authorization", "")
    token = authorization[7:] if authorization.startswith("Bearer ") else ""
    result = mobile_pairing_manager.session_status(token)
    if not result.get("success"):
        raise HTTPException(status_code=401, detail=result.get("error"))
    return result

# --- GOVERNED FINANCIAL ENDPOINTS ---

@router.post("/financial/connect")
def connect_broker(request: FinancialConnectRequest):
    return financial_engine.connect_broker_account(request.provider, request.oauth_token)

@router.get("/financial/research")
def research_financial_market(query: str = Query(min_length=1)):
    return financial_engine.research_market_and_dividends(query)

@router.post("/financial/order/draft")
def draft_financial_order(request: FinancialOrderRequest):
    res = financial_engine.draft_order_preview(request.symbol, request.action, request.shares, request.limit_price)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    return res

@router.post("/financial/order/{approval_id}/execute")
def execute_financial_order(approval_id: str):
    res = financial_engine.execute_approved_order(approval_id)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    return res

@router.post("/mobile/{device_id}/approve")
def approve_mobile_device(device_id: str):
    success = mobile_pairing_manager.approve_mobile_device(device_id)
    if not success:
        raise HTTPException(status_code=404, detail="Device not found")
    return {"status": "approved", "device_id": device_id}

@router.post("/mobile/{device_id}/revoke")
def revoke_mobile_device(device_id: str, reason: str = Query(default="Remote user revocation")):
    success = mobile_pairing_manager.revoke_mobile_device(device_id, reason=reason)
    if not success:
        raise HTTPException(status_code=404, detail="Device not found")
    return {"status": "revoked", "device_id": device_id, "reason": reason}

# --- KNOWLEDGE & SKILL TEACHING ENDPOINTS ---

@router.post("/knowledge/upload", status_code=status.HTTP_201_CREATED)
def upload_knowledge(request: UploadKnowledgeRequest):
    extracted = knowledge_ingestor.process_file_or_text(
        raw_content=request.content,
        filename=request.filename,
        source="user_upload"
    )
    res = knowledge_domain_manager.add_knowledge_item({
        "content": extracted["full_text"],
        "domain": request.domain or extracted["intent"]["domain"],
        "is_source_of_truth": request.is_source_of_truth or extracted["intent"]["is_source_of_truth"],
        "provenance": request.filename
    })
    return {"extracted": extracted, "saved_knowledge": res}

@router.post("/skills/teach", status_code=status.HTTP_201_CREATED)
def teach_new_skill(request: TeachSkillRequest):
    res = skill_learning_engine.learn_skill_from_examples(
        skill_name=request.name,
        description=request.description,
        example_texts=request.examples,
        department=request.department
    )
    return res

@router.post("/skills/{skill_id}/promote")
def promote_learned_skill(skill_id: str, approval_id: str | None = None):
    # Reject missing or untestable candidates before consuming a single-use approval.
    if skill_id not in skill_learning_engine.lifecycle_manager.skills:
        raise HTTPException(status_code=404, detail="Skill not found")
    blocker = skill_learning_engine.promotion_blocker(skill_id)
    if blocker:
        raise HTTPException(status_code=409, detail=blocker)
    if not approval_id or not engine.security.approvals.consume(approval_id, actor_id="owner", capability="system.admin", operation="promote_skill", parameters={"skill_id": skill_id}):
        raise HTTPException(status_code=403, detail="An exact, unused human approval is required to promote this skill")
    res = skill_learning_engine.test_and_promote_skill(skill_id, governance_approved=True)
    if not res.get("success"):
        raise HTTPException(status_code=409, detail=res.get("error"))
    return res
