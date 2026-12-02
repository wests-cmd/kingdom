import time
import json
from typing import Optional, Dict, Any, List, Union
from enum import Enum
from dataclasses import dataclass, field, asdict
from backend.storage.repository import knight_repo
from backend.events.event_bus import event_bus

class NodeState(str, Enum):
    DISCOVERED = "DISCOVERED"
    PAIRING = "PAIRING"
    VERIFYING = "VERIFYING"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    CONNECTED = "CONNECTED"
    DISCONNECTED = "DISCONNECTED"
    RECONNECTING = "RECONNECTING"
    REVOKED = "REVOKED"
    REJECTED = "REJECTED"
    QUARANTINED = "QUARANTINED"
    ACTIVE = "CONNECTED"
    DEGRADED = "DISCONNECTED"

# Alias NodeStatus to NodeState for backward compatibility
NodeStatus = NodeState

class NodeRole(str, Enum):
    COMMANDER = "commander"
    KNIGHT = "knight"
    KNIGHT_CAPTAIN = 'knight_captain'
    KNIGHT_APPRENTICE = 'knight_apprentice'
    WORKER = "worker"
    PLANNER = "planner"
    CODER = "coder"
    RESEARCHER = "researcher"
    SECURITY = "security"

@dataclass
class HardwareProfile:
    cpu_cores: int = 4
    ram_gb: int = 8
    vram_gb: int = 0
    vram_mb: int = 0

    def __post_init__(self):
        if self.vram_gb > 0 and self.vram_mb == 0:
            self.vram_mb = self.vram_gb * 1024
        elif self.vram_mb > 0 and self.vram_gb == 0:
            self.vram_gb = self.vram_mb // 1024

@dataclass
class NodeInfo:
    node_id: str
    hostname: str = "kingdom-node"
    role: Union[NodeRole, str] = NodeRole.KNIGHT
    status: str = "idle"
    node_state_val: Union[NodeState, str] = NodeState.CONNECTED
    hardware_profile: Union[HardwareProfile, Dict[str, Any]] = field(default_factory=HardwareProfile)
    trust_score: float = 1.0
    capabilities: List[str] = field(default_factory=list)
    granted_capabilities: List[str] = field(default_factory=list)
    health: str = "healthy"
    current_task: Optional[str] = None
    fingerprint: Optional[str] = None
    kingdom_id: Optional[str] = None
    public_identity: Optional[Dict[str, Any]] = None
    last_heartbeat: float = field(default_factory=time.time)
    software_version: str = "1.0.0"
    connection_metadata: Dict[str, Any] = field(default_factory=dict)
    is_local: bool = False
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    @property
    def node_state(self) -> str:
        return self.node_state_val.value if isinstance(self.node_state_val, NodeState) else str(self.node_state_val)

    def to_dict(self) -> Dict[str, Any]:
        hw = asdict(self.hardware_profile) if isinstance(self.hardware_profile, HardwareProfile) else self.hardware_profile
        role_val = self.role.value if isinstance(self.role, NodeRole) else self.role
        state_str = self.node_state
        return {
            "id": self.node_id,
            "node_id": self.node_id,
            "hostname": self.hostname,
            "role": role_val,
            "status": self.status,
            "node_state": state_str,
            "hardware_profile": hw,
            "trust_score": self.trust_score,
            "capabilities": self.capabilities,
            "granted_capabilities": self.granted_capabilities,
            "health": self.health,
            "current_task": self.current_task,
            "fingerprint": self.fingerprint,
            "kingdom_id": self.kingdom_id,
            "public_identity": self.public_identity,
            "last_heartbeat": self.last_heartbeat,
            "software_version": self.software_version,
            "connection_metadata": self.connection_metadata,
            "is_local": self.is_local,
            "created_at": self.created_at,
            "updated_at": self.updated_at
        }

# Allowed state transitions
VALID_TRANSITIONS = {
    NodeState.DISCOVERED: [NodeState.PAIRING, NodeState.REJECTED, NodeState.QUARANTINED],
    NodeState.PAIRING: [NodeState.VERIFYING, NodeState.REJECTED, NodeState.DISCOVERED],
    NodeState.VERIFYING: [NodeState.PENDING_APPROVAL, NodeState.REJECTED, NodeState.QUARANTINED],
    NodeState.PENDING_APPROVAL: [NodeState.APPROVED, NodeState.REJECTED, NodeState.REVOKED, NodeState.QUARANTINED],
    NodeState.APPROVED: [NodeState.CONNECTED, NodeState.DISCONNECTED, NodeState.REVOKED, NodeState.QUARANTINED],
    NodeState.CONNECTED: [NodeState.DISCONNECTED, NodeState.RECONNECTING, NodeState.REVOKED, NodeState.QUARANTINED],
    NodeState.DISCONNECTED: [NodeState.RECONNECTING, NodeState.CONNECTED, NodeState.REVOKED, NodeState.QUARANTINED],
    NodeState.RECONNECTING: [NodeState.CONNECTED, NodeState.DISCONNECTED, NodeState.REVOKED],
    NodeState.REVOKED: [],
    NodeState.REJECTED: [NodeState.PAIRING, NodeState.PENDING_APPROVAL],
    NodeState.QUARANTINED: [NodeState.REVOKED, NodeState.REJECTED]
}

class NodeRegistry:
    def __init__(self, repository=None):
        self.repo = repository or knight_repo
        self._init_default_knights()

    def _init_default_knights(self):
        default_roles = ["planner", "coder", "researcher", "security"]
        now = time.time()
        for role in default_roles:
            k_id = f"knight-{role}"
            existing = self.repo.get(k_id)
            if not existing:
                k = {
                    "id": k_id,
                    "role": role,
                    "status": "idle",
                    "node_state": NodeState.CONNECTED.value,
                    "capabilities": [f"{role}.execute", "model.inference", "memory.read", "compute"],
                    "granted_capabilities": [f"{role}.execute", "model.inference", "memory.read", "compute"],
                    "current_task": None,
                    "health": "healthy",
                    "is_local": True,
                    "last_heartbeat": now,
                    "public_identity": None,
                    "fingerprint": f"LOCAL:{role.upper()}",
                    "kingdom_id": "KG-MASTER-01"
                }
                self.repo.save(k)

    def register_node(self, node_input: Union[NodeInfo, Dict[str, Any]]) -> Dict[str, Any]:
        if isinstance(node_input, NodeInfo):
            node_data = node_input.to_dict()
        else:
            node_data = node_input
        return self.register_discovered_node(node_data)

    def register(self, knight_data: Dict[str, Any]) -> Dict[str, Any]:
        return self.register_discovered_node(knight_data)

    def register_discovered_node(self, node_data: Dict[str, Any]) -> Dict[str, Any]:
        node_id = node_data.get("id") or node_data.get("node_id")
        if not isinstance(node_id, str) or not node_id:
            raise ValueError("A non-empty node identity is required")
        now = time.time()
        existing = self.repo.get(node_id)
        node_state = node_data.get("node_state", NodeState.CONNECTED.value)
        if isinstance(node_state, NodeState):
            node_state = node_state.value
        granted = node_data.get("granted_capabilities", node_data.get("capabilities", []))
        if node_state in {NodeState.PENDING_APPROVAL.value, NodeState.REJECTED.value,
                          NodeState.REVOKED.value, NodeState.QUARANTINED.value}:
            granted = []

        node = {
            "id": node_id,
            "node_id": node_id,
            "hostname": node_data.get("hostname", "kingdom-node"),
            "role": node_data.get("role", "knight"),
            "status": node_data.get("status", node_state),
            "node_state": node_state,
            "capabilities": node_data.get("capabilities", []),
            "granted_capabilities": granted,
            "current_task": None,
            "health": node_data.get("health", "healthy"),
            "is_local": node_data.get("is_local", False),
            "last_heartbeat": node_data.get("last_heartbeat", now),
            "trust_score": node_data.get("trust_score", 1.0),
            "public_identity": node_data.get("public_identity"),
            "fingerprint": node_data.get("fingerprint"),
            "kingdom_id": node_data.get("kingdom_id"),
            "hardware_profile": node_data.get("hardware_profile", {"cpu_cores": 4, "vram_mb": 0}),
            "software_version": node_data.get("software_version", "1.0.0"),
            "cluster_membership": node_data.get("cluster_membership", "active_worker"),
            "connection_metadata": node_data.get("connection_metadata", {}),
            "created_at": existing.get("created_at", now) if existing else now,
        }

        if node_state == NodeState.PENDING_APPROVAL.value and hasattr(self.repo, "register_pending_node"):
            saved, changed = self.repo.register_pending_node(node)
            if changed:
                event_bus.publish("cluster.node_registered", saved, source="node_registry")
            return saved

        if existing and existing.get("node_state") in {
            NodeState.REVOKED.value, NodeState.QUARANTINED.value
        }:
            raise ValueError("Revoked or quarantined node identities cannot be overwritten")
        if node_state == NodeState.PENDING_APPROVAL.value and existing:
            allowed_retry = {NodeState.REJECTED.value, NodeState.DISCOVERED.value,
                             NodeState.PAIRING.value, NodeState.VERIFYING.value}
            if existing.get("node_state") not in allowed_retry:
                raise ValueError("Current node state does not permit a new pairing request")
            if existing.get("fingerprint") and node.get("fingerprint") and existing["fingerprint"] != node["fingerprint"]:
                raise ValueError("Pairing identity fingerprint changed; owner review is required")
            if existing.get("kingdom_id") and node.get("kingdom_id") and existing["kingdom_id"] != node["kingdom_id"]:
                raise ValueError("Pairing identity belongs to a different Kingdom")
        saved = self.repo.save(node)
        if saved is False:
            raise ValueError("Node state changed during registration; retry pairing with a fresh invitation")
        event_bus.publish("cluster.node_registered", node, source="node_registry")
        return node

    def retain_mesh_authority(self, identity, address, kingdom_id, *, allow_insert):
        """Commit a pinned join without UPSERT/reapproval of a concurrent row.

        Called after network I/O. SQLite serializes the authoritative identity /
        state read and insert; no process-local lock is held across an await.
        Existing rows are checked and never rewritten, including their grants.
        """
        import httpx
        from backend.cluster.identity import compute_fingerprint
        from backend.cluster.peer_endpoints import endpoint
        node_id = identity['node_id']
        if (identity.get('node_type') != 'commander' or node_id == kingdom_id
                or compute_fingerprint(bytes.fromhex(identity['public_key_hex'])) != identity['fingerprint']):
            raise ValueError('Invalid pinned mesh authority identity')
        normalized = str(httpx.URL(endpoint(address))).rstrip('/')
        inserted = False
        with self.repo.db.get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT * FROM knights WHERE id=?', (node_id,)).fetchone()
            if row:
                current = self.repo._row_to_dict(row)
                public = current.get('public_identity') or {}
                saved = str(httpx.URL(endpoint(current['connection_metadata'].get('kingdom_endpoint')))).rstrip('/')
                if (current['node_state'] not in {'APPROVED','CONNECTED','DISCONNECTED','RECONNECTING'}
                        or any(public.get(key) != identity.get(key) for key in
                               ('node_id','node_type','public_key_hex','fingerprint'))
                        or current['fingerprint'] != identity['fingerprint'] or saved != normalized):
                    raise ValueError('Current authority approval, identity or endpoint changed')
            elif not allow_insert:
                raise ValueError('Previously approved authority was removed; owner review required')
            else:
                now = time.time()
                conn.execute('''INSERT INTO knights
                    (id,role,status,node_state,capabilities_json,granted_capabilities_json,
                     health,is_local,last_heartbeat,public_identity_json,fingerprint,kingdom_id,
                     connection_metadata_json,hardware_profile_json,created_at,updated_at)
                    VALUES (?,?,?,'APPROVED','[]','[]','healthy',0,0,?,?,?,?,?,?,?)''',
                    (node_id,'knight','idle',json.dumps(identity),identity['fingerprint'],kingdom_id,
                     json.dumps({'kingdom_endpoint':normalized}),json.dumps({}),now,now))
                inserted = True
            conn.commit()
        if inserted:
            event_bus.publish('cluster.node_registered', self.repo.get(node_id), source='node_registry')
        return self.repo.get(node_id)

    def approve_pending_node(self, node_id: str, granted_capabilities: List[str]) -> Optional[Dict[str, Any]]:
        """Atomically approve only a currently pending, proof-of-possession pairing."""
        if hasattr(self.repo, "approve_pending_node"):
            updated = self.repo.approve_pending_node(node_id, granted_capabilities)
        else:
            node = self.repo.get(node_id)
            if not node:
                return None
            if node.get("node_state") != NodeState.PENDING_APPROVAL.value:
                raise ValueError("Only a fresh PENDING_APPROVAL pairing request can be approved")
            node["granted_capabilities"] = list(granted_capabilities)
            node["node_state"] = NodeState.APPROVED.value
            node["status"] = NodeState.APPROVED.value
            node["updated_at"] = time.time()
            if self.repo.save(node) is False:
                raise ValueError("Node state changed during approval; no capabilities were granted")
            updated = node
        if not updated:
            return None
        event_bus.publish("cluster.node_state_changed", {
            "node_id": node_id,
            "old_state": NodeState.PENDING_APPROVAL.value,
            "new_state": NodeState.APPROVED.value,
            "reason": "Owner approved the current pairing request",
            "admin_override": False,
            "actor": "owner",
        }, source="node_registry")
        return updated

    def update_granted_capabilities(self, node_id: str, granted_capabilities: List[str]) -> Optional[Dict[str, Any]]:
        valid_granted = [cap for cap in granted_capabilities if isinstance(cap, str)]
        held_task_ids = []
        if hasattr(self.repo, "update_granted_capabilities"):
            result = self.repo.update_granted_capabilities(node_id, valid_granted)
            if isinstance(result, tuple) and len(result) == 2:
                updated, held_task_ids = result
            else:
                updated = result
        else:
            # Keep the existing in-memory repository adapter used by isolated
            # tests and embedders. It has no durable task/lease tables to fence.
            updated = self.repo.get(node_id)
            if not updated:
                return None
            allowed = {
                NodeState.APPROVED.value, NodeState.CONNECTED.value,
                NodeState.DISCONNECTED.value, NodeState.RECONNECTING.value,
            }
            if updated.get("node_state") not in allowed:
                raise ValueError("Capabilities can only be changed for an approved node")
            updated["granted_capabilities"] = list(valid_granted)
            updated["updated_at"] = time.time()
            if self.repo.save(updated) is False:
                raise ValueError("Node state changed while capabilities were being updated")
        if not updated:
            return None
        for task_id in held_task_ids:
            event_bus.publish(
                "task.recovery_required",
                {"task_id": task_id, "node_id": node_id,
                 "reason": "Worker capability was removed during execution"},
                source="node_registry",
                task_id=task_id,
            )
        return updated

    def update_node_status(self, node_id: str, new_status: Union[NodeState, str], reason: str = "") -> Optional[Dict[str, Any]]:
        state_val = new_status if isinstance(new_status, NodeState) else NodeState(new_status)
        return self.update_node_state(node_id, state_val, reason)

    def update_node_state(
        self,
        node_id: str,
        new_state: NodeState,
        reason: str = "",
        admin_override: bool = False,
        actor: str = "system",
        *,
        persist_event: bool = True,
    ) -> Optional[Dict[str, Any]]:
        state_val = new_state if isinstance(new_state, NodeState) else NodeState(new_state)
        transitions = {
            state.value: {candidate.value for candidate in allowed}
            for state, allowed in VALID_TRANSITIONS.items()
        }
        held_task_ids = []
        if hasattr(self.repo, "transition_state"):
            transition = self.repo.transition_state(
                node_id, state_val.value, transitions, admin_override
            )
            if transition is None:
                return None
            if isinstance(transition, tuple) and len(transition) == 3:
                node, current_state_str, held_task_ids = transition
            else:
                node, current_state_str = transition
        else:
            # Preserve the in-memory repository adapter used by isolated tests.
            node = self.repo.get(node_id)
            if not node:
                return None
            current_state_str = node.get("node_state", NodeState.CONNECTED.value)
            if current_state_str not in transitions:
                raise ValueError(f"Unknown node state '{current_state_str}'; refusing transition")
            current_state = NodeState(current_state_str)
            if current_state == NodeState.REVOKED and state_val != NodeState.REVOKED:
                raise ValueError("Revoked node identities are terminal; use a new node ID and key")
            if (current_state == NodeState.QUARANTINED
                    and state_val.value not in transitions[current_state_str]):
                raise ValueError("Quarantined node identities cannot be reactivated; only reject or revoke")
            if state_val != current_state and state_val not in VALID_TRANSITIONS.get(current_state, []):
                if not admin_override:
                    raise ValueError(
                        f"Invalid node state transition from '{current_state.value}' to '{state_val.value}'."
                    )
            node["node_state"] = state_val.value
            node["status"] = state_val.value
            node["updated_at"] = time.time()
            if state_val in [NodeState.REVOKED, NodeState.QUARANTINED]:
                node["health"] = "unhealthy"
            if state_val in [NodeState.REVOKED, NodeState.QUARANTINED, NodeState.REJECTED]:
                node["granted_capabilities"] = []
            self.repo.save(node)

        event_bus.publish(
            "cluster.node_state_changed",
            {
                "node_id": node_id,
                "old_state": current_state_str,
                "new_state": state_val.value,
                "reason": reason,
                "admin_override": admin_override,
                "actor": actor,
            },
            source="node_registry",
            persist=persist_event,
        )
        for task_id in held_task_ids:
            event_bus.publish(
                "task.recovery_required",
                {"task_id": task_id, "node_id": node_id,
                 "reason": "Worker authorization was restricted during execution"},
                source="node_registry",
                task_id=task_id,
            )
        return node

    def get_node(self, node_id: str) -> Optional[NodeInfo]:
        data = self.repo.get(node_id)
        if not data:
            return None
        return NodeInfo(
            node_id=data.get("id", node_id),
            hostname=data.get("hostname", "kingdom-node"),
            role=data.get("role", "knight"),
            status=data.get("status", "idle"),
            node_state_val=data.get("node_state", NodeState.CONNECTED.value),
            hardware_profile=data.get("hardware_profile", {}),
            trust_score=data.get("trust_score", 1.0),
            capabilities=data.get("capabilities", []),
            granted_capabilities=data.get("granted_capabilities", []),
            health=data.get("health", "healthy"),
            current_task=data.get("current_task"),
            fingerprint=data.get("fingerprint"),
            kingdom_id=data.get("kingdom_id"),
            public_identity=data.get("public_identity"),
            last_heartbeat=data.get("last_heartbeat", time.time()),
            software_version=data.get("software_version", "1.0.0"),
            connection_metadata=data.get("connection_metadata", {}),
            is_local=data.get("is_local", False),
            created_at=data.get("created_at", time.time()),
            updated_at=data.get("updated_at", time.time())
        )

    def get_knight(self, knight_id: str) -> Optional[Dict[str, Any]]:
        return self.repo.get(knight_id)

    def list_nodes(self, state: Optional[NodeState] = None) -> List[NodeInfo]:
        self.check_stale_heartbeats()
        all_nodes = self.repo.list_all()
        result = []
        for n in all_nodes:
            if state and n.get("node_state") != state.value:
                continue
            result.append(NodeInfo(
                node_id=n.get("id", ""),
                hostname=n.get("hostname", "kingdom-node"),
                role=n.get("role", "knight"),
                status=n.get("status", "idle"),
                node_state_val=n.get("node_state", NodeState.CONNECTED.value),
                hardware_profile=n.get("hardware_profile", {}),
                trust_score=n.get("trust_score", 1.0),
                capabilities=n.get("capabilities", []),
                granted_capabilities=n.get("granted_capabilities", []),
                health=n.get("health", "healthy"),
                current_task=n.get("current_task"),
                fingerprint=n.get("fingerprint"),
                kingdom_id=n.get("kingdom_id"),
                public_identity=n.get("public_identity"),
                last_heartbeat=n.get("last_heartbeat", time.time()),
                software_version=n.get("software_version", "1.0.0"),
                connection_metadata=n.get("connection_metadata", {}),
                is_local=n.get("is_local", False),
                created_at=n.get("created_at", time.time()),
                updated_at=n.get("updated_at", time.time())
            ))
        return result

    def list_active_nodes(self) -> List[NodeInfo]:
        all_nodes = self.list_nodes()
        return [n for n in all_nodes if n.status not in [NodeState.QUARANTINED.value, NodeState.REVOKED.value, NodeState.DISCONNECTED.value]]

    def list_knights(self) -> List[Dict[str, Any]]:
        return self.repo.list_all()

    def heartbeat(self, node_id: str, health: str = "healthy") -> Optional[Dict[str, Any]]:
        # The repository performs a conditional SQL update. An old snapshot
        # cannot overwrite a concurrent owner revocation or a newer roster.
        if hasattr(self.repo, "record_heartbeat"):
            node = self.repo.record_heartbeat(node_id, health, time.time())
            if node:
                event_bus.publish("cluster.heartbeat", node, source="node_registry")
            return node
        # Custom in-memory repositories remain supported for unit tests.
        node = self.repo.get(node_id)
        if not node or node.get("node_state") not in {
            NodeState.APPROVED.value, NodeState.CONNECTED.value,
            NodeState.DISCONNECTED.value, NodeState.RECONNECTING.value,
        }:
            return None
        node["last_heartbeat"] = time.time()
        node["health"] = health
        if node.get("node_state") in [NodeState.DISCONNECTED.value, NodeState.RECONNECTING.value]:
            node["node_state"] = NodeState.CONNECTED.value
        if node.get("status") == "offline":
            node["status"] = "idle"
        self.repo.save(node)
        event_bus.publish("cluster.heartbeat", node, source="node_registry")
        return node

    def check_stale_heartbeats(self, timeout_seconds: float = 60.0):
        now = time.time()
        nodes = self.repo.list_all()
        for node in nodes:
            state = node.get("node_state", NodeState.CONNECTED.value)
            if state not in [NodeState.CONNECTED.value, NodeState.APPROVED.value]:
                continue
            if now - node.get("last_heartbeat", 0) <= timeout_seconds:
                continue
            if hasattr(self.repo, "mark_stale_heartbeat"):
                changed = self.repo.mark_stale_heartbeat(node["id"], now - timeout_seconds, now)
                if not changed:
                    continue
                active_task_id = changed.get("current_task")
                recorded = self.repo.get(node["id"])
            else:
                # Only custom non-SQL test repositories use the old in-memory
                # fallback. Installed SQLite nodes always get atomic fencing.
                node["node_state"] = NodeState.DISCONNECTED.value
                node["health"] = "unhealthy"
                active_task_id = node.get("current_task")
                node["current_task"] = None
                self.repo.save(node)
                recorded = node
            if active_task_id:
                event_bus.publish("cluster.task_reassignment_required", {
                    "node_id": node["id"],
                    "task_id": active_task_id
                }, source="node_registry")
            event_bus.publish("cluster.node_disconnected", recorded, source="node_registry")

node_registry = NodeRegistry()
