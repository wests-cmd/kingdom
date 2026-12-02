import json
from typing import List, Dict, Any, Optional
from backend.cluster.node_registry import node_registry, NodeState
from backend.events.event_bus import event_bus

SUPPORTED_CAPABILITIES = [
    "compute",
    "gpu",
    "storage_read",
    "storage_write",
    "network",
    "tool_execution",
    "memory_access",
    "ai_map_access"
]


def task_required_capabilities(metadata):
    """Return every declared execution capability, or None for malformed metadata.

    The primary capability preserves the existing task/lease scope. Additional
    required_capabilities are conjunctive requirements, not advisory labels.
    """
    if not isinstance(metadata, dict):
        return None
    primary = metadata.get("capability", "compute")
    additional = metadata.get("required_capabilities", [])
    if not isinstance(primary, str) or not primary:
        return None
    if (not isinstance(additional, (list, tuple))
            or any(not isinstance(value, str) or not value for value in additional)):
        return None
    return tuple(dict.fromkeys([primary, *additional]))

class CapabilityAuthorizer:
    @staticmethod
    def approve_node_and_capabilities(node_id: str, granted_capabilities: List[str]) -> Optional[Dict[str, Any]]:
        valid_granted = [cap for cap in granted_capabilities if isinstance(cap, str) and
                         (cap in SUPPORTED_CAPABILITIES or cap.endswith(".execute"))]
        updated = node_registry.approve_pending_node(node_id, valid_granted)
        if not updated:
            return None

        event_bus.publish("cluster.node_approved", {
            "node_id": node_id,
            "granted_capabilities": valid_granted
        }, source="capability_authorizer")
        return updated

    @staticmethod
    def is_capability_granted(node_id: str, capability: str) -> bool:
        node = node_registry.get_node(node_id)
        if not node:
            return False

        state = node.node_state
        if state not in [NodeState.APPROVED.value, NodeState.CONNECTED.value]:
            return False

        granted = node.granted_capabilities or []
        return capability in granted

    @staticmethod
    def is_capability_granted_in_transaction(conn, node_id: str, capability: str) -> bool:
        """Read current node state and grants inside the caller's write transaction."""
        if not isinstance(capability, str) or not capability:
            return False
        row = conn.execute(
            "SELECT node_state, granted_capabilities_json FROM knights WHERE id=?",
            (node_id,),
        ).fetchone()
        if not row or row["node_state"] not in {NodeState.APPROVED.value, NodeState.CONNECTED.value}:
            return False
        try:
            grants = json.loads(row["granted_capabilities_json"] or "[]")
        except (TypeError, ValueError):
            return False
        return isinstance(grants, list) and capability in grants

    @staticmethod
    def revoke_node(node_id: str, reason: str = "Admin revocation") -> Optional[Dict[str, Any]]:
        # State and grants are cleared in one SQLite transaction. Dispatch the
        # state-change notification to live clients, then persist one durable
        # revocation event rather than opening multiple event-store writes.
        updated = node_registry.update_node_state(
            node_id, NodeState.REVOKED, reason=reason, persist_event=False
        )
        if not updated:
            return None
        event_bus.publish("cluster.node_revoked", {
            "node_id": node_id,
            "reason": reason
        }, source="capability_authorizer")
        return updated

    @staticmethod
    def update_capabilities(node_id: str, granted_capabilities: List[str]) -> Optional[Dict[str, Any]]:
        valid_granted = [cap for cap in granted_capabilities if isinstance(cap, str) and
                         (cap in SUPPORTED_CAPABILITIES or cap.endswith(".execute"))]
        updated = node_registry.update_granted_capabilities(node_id, valid_granted)
        if not updated:
            return None

        event_bus.publish("cluster.capabilities_updated", {
            "node_id": node_id,
            "granted_capabilities": valid_granted
        }, source="capability_authorizer")
        return updated

capability_authorizer = CapabilityAuthorizer()
