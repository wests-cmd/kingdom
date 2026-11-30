import time
import json
import secrets
from typing import Dict, Any, Optional
from backend.cluster.identity import BaseNodeIdentity, KingdomIdentity, KnightIdentity
from backend.cluster.node_registry import node_registry, NodeState
from backend.events.event_bus import event_bus

PROTOCOL_VERSION = "kingdom.cluster.v1"
MAX_TIME_SKEW_SECONDS = 300.0  # 5 minutes

class RPCMessage:
    def __init__(self, sender_id: str, target_id: str, msg_type: str, payload: Dict[str, Any], msg_id: Optional[str] = None, timestamp: Optional[float] = None):
        self.protocol_version = PROTOCOL_VERSION
        self.msg_id = msg_id or secrets.token_hex(8)
        self.sender_id = sender_id
        self.target_id = target_id
        self.msg_type = msg_type
        self.payload = payload
        self.timestamp = timestamp or time.time()

    def get_canonical_bytes(self) -> bytes:
        data = {
            "protocol_version": self.protocol_version,
            "msg_id": self.msg_id,
            "sender_id": self.sender_id,
            "target_id": self.target_id,
            "msg_type": self.msg_type,
            "payload": self.payload,
            "timestamp": self.timestamp
        }
        return json.dumps(data, sort_keys=True).encode("utf-8")

    def to_dict(self, signature: Optional[str] = None) -> Dict[str, Any]:
        return {
            "protocol_version": self.protocol_version,
            "msg_id": self.msg_id,
            "sender_id": self.sender_id,
            "target_id": self.target_id,
            "msg_type": self.msg_type,
            "payload": self.payload,
            "timestamp": self.timestamp,
            "signature": signature
        }


class RPCSecureTransport:
    def __init__(self, node_identity: BaseNodeIdentity):
        self.identity = node_identity
        self._processed_msg_ids: set = set()

    def _record_processed_msg_id(self, msg_id: str, sender_id: str, timestamp: float) -> Optional[bool]:
        # The unique durable insert is the replay authority. A separate SELECT
        # before it adds a read/close cycle, permits races, and lets unauthenticated
        # message IDs probe the replay ledger before their signature is checked.
        # False means a confirmed duplicate; None means durable admission failed.
        if msg_id in self._processed_msg_ids:
            return False
        try:
            from backend.storage.db import db
            with db.get_connection() as conn:
                inserted = conn.execute(
                    "INSERT INTO rpc_replay(msg_id,sender_id,timestamp,expires_at) "
                    "VALUES(?,?,?,?) ON CONFLICT(msg_id) DO NOTHING",
                    (msg_id, sender_id, timestamp, timestamp + MAX_TIME_SKEW_SECONDS),
                )
                conn.commit()
                if inserted.rowcount != 1:
                    return False
            self._processed_msg_ids.add(msg_id)
            if len(self._processed_msg_ids) > 10000:
                self._processed_msg_ids.clear()
            return True
        except Exception:
            return None

    def create_signed_message(self, target_id: str, msg_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        msg = RPCMessage(sender_id=self.identity.node_id, target_id=target_id, msg_type=msg_type, payload=payload)
        canonical = msg.get_canonical_bytes()
        sig = self.identity.sign_message(canonical)
        return msg.to_dict(signature=sig.hex())

    def verify_and_unwrap_message(self, message_dict: Any, expected_target_id: Optional[str] = None) -> Dict[str, Any]:
        if not isinstance(message_dict, dict):
            return {"valid": False, "error": f"Invalid message format: expected dict, got {type(message_dict).__name__}"}

        # Protocol version validation
        if message_dict.get("protocol_version") != PROTOCOL_VERSION:
            return {"valid": False, "error": f"Protocol mismatch. Expected {PROTOCOL_VERSION}, got {message_dict.get('protocol_version')}"}

        msg_type = message_dict.get("msg_type")
        payload = message_dict.get("payload")
        if msg_type is None or payload is None or not isinstance(payload, dict):
            return {"valid": False, "error": "Malformed message: missing or invalid msg_type/payload."}

        msg_id = message_dict.get("msg_id")
        sender_id = message_dict.get("sender_id", "")
        timestamp = message_dict.get("timestamp", 0)

        if not isinstance(msg_id, str) or not msg_id or len(msg_id) > 128 or not isinstance(sender_id, str) or not sender_id:
            return {"valid": False, "error": "Malformed RPC message identity."}
        if type(timestamp) not in (int, float):
            return {"valid": False, "error": "Malformed RPC message timestamp."}
        import math
        if not math.isfinite(timestamp):
            return {"valid": False, "error": "Malformed RPC message timestamp."}
        now = time.time()
        if abs(now - timestamp) > MAX_TIME_SKEW_SECONDS:
            return {"valid": False, "error": f"Message timestamp expired or clock skew too large. Timestamp: {timestamp}, Now: {now}"}

        target_id = message_dict.get("target_id")
        check_target = expected_target_id or self.identity.node_id
        if target_id != check_target:
            return {"valid": False, "error": f"Message addressed to wrong target node {target_id}. Expected {check_target}."}

        sender_id = message_dict.get("sender_id")

        # Check if sender is registered in node registry OR matches target's known public identity
        sender_node = node_registry.get_node(sender_id)
        if not sender_node and sender_id == self.identity.node_id:
            pub_identity = self.identity.get_public_identity()
            pub_key_hex = pub_identity.get("public_key_hex")
        elif sender_node:
            deadline = (sender_node.connection_metadata or {}).get('membership_expires_at')
            import math
            if deadline is not None and (type(deadline) not in (int, float) or not math.isfinite(deadline) or deadline <= now):
                return {'valid': False, 'error': 'Temporary Knight membership expired'}
            # Enforce Kingdom identity matching: Node must belong to this specific Kingdom
            target_k_id = sender_node.kingdom_id
            if target_k_id and target_k_id != self.identity.node_id:
                return {"valid": False, "error": f"Cross-Kingdom RPC blocked: Sender node {sender_id} belongs to Kingdom {target_k_id}, not {self.identity.node_id}."}

            state_val = sender_node.node_state
            if state_val in [NodeState.REVOKED.value, NodeState.REJECTED.value, NodeState.QUARANTINED.value, NodeState.PENDING_APPROVAL.value]:
                return {"valid": False, "error": f"Sender node {sender_id} is in revoked or restricted state: {state_val}."}
            pub_identity = sender_node.public_identity or {}
            pub_key_hex = pub_identity.get("public_key_hex") if isinstance(pub_identity, dict) else None
        else:
            pub_key_hex = None

        if not pub_key_hex:
            return {"valid": False, "error": f"Unknown or unauthenticated sender node {sender_id}. Public identity missing."}

        sig_hex = message_dict.get("signature")
        if not isinstance(sig_hex, str) or not sig_hex:
            return {"valid": False, "error": "Missing signature or invalid signature in RPC message."}

        try:
            sig_bytes = bytes.fromhex(sig_hex)
        except ValueError:
            return {"valid": False, "error": "Invalid signature hex format."}

        # Construct canonical RPCMessage
        try:
            msg = RPCMessage(
                sender_id=sender_id,
                target_id=target_id,
                msg_type=msg_type,
                payload=payload,
                msg_id=msg_id,
                timestamp=timestamp
            )
        except Exception as e:
            return {"valid": False, "error": f"Failed to parse RPC message structure: {str(e)}"}
        canonical = msg.get_canonical_bytes()

        valid_sig = BaseNodeIdentity.verify_signature(pub_key_hex, canonical, sig_bytes)
        if not valid_sig:
            event_bus.publish("security.rpc_invalid_signature", {"sender_id": sender_id, "msg_id": msg_id}, source="rpc_transport")
            return {"valid": False, "error": "Invalid cryptographic signature."}

        # Persist replay admission only after the sender's identity and signature
        # have been verified. The insert's primary-key constraint arbitrates
        # concurrent duplicates across independent controller processes.
        replay_admitted = self._record_processed_msg_id(msg_id, sender_id, timestamp)
        if replay_admitted is False:
            return {"valid": False, "error": "Replay attack detected: duplicate message ID."}
        if replay_admitted is None:
            return {"valid": False, "error": "Durable replay ledger unavailable; RPC rejected."}

        return {
            "valid": True,
            "sender_id": sender_id,
            "target_id": target_id,
            "msg_type": message_dict["msg_type"],
            "payload": message_dict["payload"],
            "msg_id": msg_id
        }
