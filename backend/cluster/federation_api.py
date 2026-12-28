"""Owner-managed links between independent Kingdoms, with mutual pairing."""
from backend.cluster.peer_endpoints import endpoint
import asyncio
import threading
import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict
from backend.security.http_auth import require_owner
from backend.cluster.identity import KingdomIdentity
from backend.cluster.node_registry import node_registry, NodeState
from backend.cluster.transport import RPCSecureTransport
from backend.cluster.heartbeat import heartbeat_manager
from backend.cluster.local_load import local_load_metrics

router=APIRouter(prefix='/federation', dependencies=[Depends(require_owner)])

def check_identity(peer,expected,local):
    if peer.get('node_type')!='commander' or peer.get('node_id')==local.node_id:
        raise ValueError('Expected a different Kingdom with its own unique identity')
    if any(peer.get(k)!=expected.get(k) for k in ('node_id','fingerprint','public_key_hex')):
        raise ValueError('Other Kingdom identity differs from the pinned invitation or pairing')

class ConnectRequest(BaseModel):
    endpoint: str=Field(max_length=500)
    invitation: dict
    capabilities: list[str]=Field(default_factory=lambda:['compute'],max_length=32)

class EndpointRequest(BaseModel):
    endpoint: str=Field(max_length=500)

class PairingProofRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    invitation: dict
    capabilities: list[str]=Field(default_factory=lambda:['compute'],max_length=32)

def pairing_proof(invitation,capabilities,local=None):
    import json
    import re
    from backend.cluster.identity import compute_fingerprint
    local=local or KingdomIdentity.get_or_create()
    if len(json.dumps(invitation))>16000 or any(not isinstance(c,str) or len(c)>100 for c in capabilities):
        raise ValueError('Pairing request exceeds its bounded invitation or capability budget')
    code=invitation.get('code')
    target=invitation.get('kingdom_id')
    key=invitation.get('kingdom_public_key_hex')
    if (not isinstance(code,str) or not 1<=len(code)<=200 or not isinstance(target,str)
            or not 1<=len(target)<=100 or target==local.node_id or not isinstance(key,str)
            or not re.fullmatch(r'[0-9a-fA-F]{64}',key)
            or compute_fingerprint(bytes.fromhex(key))!=invitation.get('kingdom_fingerprint')):
        raise ValueError('Supply a bounded invitation for a distinct Kingdom with a consistent public key and fingerprint')
    signature=local.sign_message(f'{code}:{local.node_id}:{target}'.encode()).hex()
    return {'code':code,'knight_public_identity':local.get_public_identity(),
            'requested_capabilities':capabilities,'signature':signature,'is_local':False}

@router.post('/pairing-proof')
def export_pairing_proof(request:PairingProofRequest):
    try:return pairing_proof(request.invitation,request.capabilities)
    except ValueError as error:raise HTTPException(400,str(error)) from error

@router.post('/{node_id}/heartbeat-proof')
def export_heartbeat_proof(node_id:str):
    node=node_registry.get_node(node_id)
    if not node or (node.public_identity or {}).get('node_type')!='commander':
        raise HTTPException(404,'Paired Kingdom not found')
    if node.node_state not in {'APPROVED','CONNECTED','DISCONNECTED','RECONNECTING'}:
        raise HTTPException(409,'Peer is not approved for reconnection')
    local=KingdomIdentity.get_or_create()
    from backend.cluster.apprentice_inventory import local_inventory
    return RPCSecureTransport(local).create_signed_message(node_id,'heartbeat',{'node_id':local.node_id,'apprentice_inventory':local_inventory(),'load_metrics':local_load_metrics()})

class IdentityMigrationRequest(BaseModel):
    expected_id: str=Field(min_length=1,max_length=100)
    new_id: str | None=Field(default=None,max_length=100)

@router.post('/identity/migrate')
def migrate_local_identity(request:IdentityMigrationRequest):
    from backend.cluster.identity_migration import migrate_identity
    from backend.storage.db import db
    from backend.events.event_bus import event_bus
    try:
        result=migrate_identity(db,request.expected_id,request.new_id)
    except ValueError as error:
        raise HTTPException(409,str(error)) from error
    event_bus.publish('cluster.identity_migrated',{k:v for k,v in result.items() if k!='backup'})
    return result

async def connect_peer(address,invitation,capabilities,local=None):
    local=local or KingdomIdentity.get_or_create()
    address=endpoint(address)
    expected={'node_id':invitation.get('kingdom_id'),'fingerprint':invitation.get('kingdom_fingerprint'),
              'public_key_hex':invitation.get('kingdom_public_key_hex')}
    async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
        response=await client.get(address+'/nodes/identity');response.raise_for_status()
        check_identity(response.json(),expected,local)
        code=invitation['code']
        signature=local.sign_message(f'{code}:{local.node_id}:{expected["node_id"]}'.encode()).hex()
        response=await client.post(address+'/nodes/pair',json={'code':code,'knight_public_identity':local.get_public_identity(),
            'requested_capabilities':capabilities,'signature':signature,'is_local':False})
        response.raise_for_status(); result=response.json()
        if result.get('success') is not True:raise ValueError(result.get('error','Pairing not accepted'))
    return {'peer':expected['node_id'],'status':'pending_remote_approval',
            'message':'Approve this Kingdom as a Knight on the other installation. Repeat in the opposite direction for mutual cooperation. No task execution was granted by this request.'}

@router.post('/connect')
async def connect(request:ConnectRequest):
    try:return await connect_peer(request.endpoint,request.invitation,request.capabilities)
    except (ValueError,KeyError) as e:raise HTTPException(400,str(e)) from e
    except httpx.HTTPError as e:raise HTTPException(502,'Other Kingdom could not be reached securely') from e

@router.put('/{node_id}/endpoint')
def save_endpoint(node_id:str,request:EndpointRequest):
    node=node_registry.get_node(node_id)
    if not node or (node.public_identity or {}).get('node_type')!='commander':raise HTTPException(404,'Paired Kingdom not found')
    try:address=endpoint(request.endpoint)
    except ValueError as e:raise HTTPException(400,str(e)) from e
    if node_registry.repo.set_peer_endpoint(node_id, node.public_identity, address) is None:
        raise HTTPException(409,'Peer identity or current approval changed; route was not saved')
    return {'peer':node_id,'endpoint':address}

def check_inventory_receipt(proof, node_id, request_id):
    """Bind the signed reply to this heartbeat before the RPC handler applies it."""
    if (not isinstance(proof, dict)
            or proof.get('sender_id') != node_id
            or proof.get('msg_type') != 'inventory_snapshot'
            or not isinstance(proof.get('payload'), dict)
            or proof['payload'].get('node_id') != node_id
            or proof['payload'].get('request_id') != request_id):
        raise ValueError('Peer returned an unexpected inventory proof')


@router.post('/{node_id}/reconnect')
async def reconnect(node_id:str):
    node=await asyncio.to_thread(node_registry.get_node,node_id)
    if not node or (node.public_identity or {}).get('node_type')!='commander':raise HTTPException(404,'Paired Kingdom not found')
    if node.node_state not in {'APPROVED','CONNECTED','DISCONNECTED','RECONNECTING'}:raise HTTPException(409,'Peer is not approved for reconnection')
    try:
        address=endpoint((node.connection_metadata or {})['kingdom_endpoint'])
        local=await asyncio.to_thread(KingdomIdentity.get_or_create)
        from backend.cluster.mesh_api import mesh_tls
        tls=await asyncio.to_thread(mesh_tls)
        async with httpx.AsyncClient(timeout=15,follow_redirects=False,trust_env=False,verify=tls) as client:
            response=await client.get(address+'/nodes/identity');response.raise_for_status()
            check_identity(response.json(),node.public_identity,local)
            from backend.cluster.apprentice_inventory import local_inventory
            inventory, load_metrics = await asyncio.gather(asyncio.to_thread(local_inventory), asyncio.to_thread(local_load_metrics))
            message=RPCSecureTransport(local).create_signed_message(node_id,'heartbeat',{'node_id':local.node_id,'apprentice_inventory':inventory,'load_metrics':load_metrics,'native_analysis_return':True})
            response=await client.post(address+'/nodes/rpc',json=message);response.raise_for_status()
            result=response.json()
            if result.get('status')!='ok' or result.get('ping',{}).get('success') is not True:
                raise ValueError('Other Kingdom has not approved this identity')
        if result.get('inventory_proof'):
            from backend.api import handle_cluster_rpc, RPCMessageRequest
            proof = result['inventory_proof']
            check_inventory_receipt(proof, node_id, message['msg_id'])
            # The existing handler verifies the signature, target, replay ledger
            # and current authorization before updating heartbeat state.
            await asyncio.to_thread(handle_cluster_rpc, RPCMessageRequest.model_validate(proof))
        else: raise ValueError('Peer did not return a signed inventory proof')
        return {'peer':node_id,'connected':True,'mutual_identity_accepted':True}
    except (ValueError,KeyError) as e:raise HTTPException(409,str(e)) from e
    except httpx.HTTPStatusError as e:
        # Remote trust refusal must not be mistaken for a failed network route.
        if e.response.status_code in {400,401,403,409,422}:
            raise HTTPException(409,'Peer rejected identity or connection configuration') from e
        raise HTTPException(502,'Peer connection failed; identity and grants retained for retry') from e
    except httpx.HTTPError as e:raise HTTPException(502,'Peer connection failed; identity and grants retained for retry') from e


from backend.cluster.peer_connections import PeerConnections
from backend.events.event_bus import event_bus
async def refresh_mesh():
    from backend.cluster.mesh_api import sync_mesh
    await sync_mesh()

_analysis_worker=None
_analysis_worker_lock=threading.Lock()
def configured_analysis_worker():
    global _analysis_worker
    if _analysis_worker is None:
        with _analysis_worker_lock:
            if _analysis_worker is None:
                from backend.api import engine
                from backend.storage.db import db
                from backend.cluster.peer_analysis import PeerAnalysis
                def permitted():
                    coder=engine.swarm.registry.get('coder')
                    return (engine.status()['running'] and engine.execution_policy.get()['level'] in {1,3,4,5} and coder is not None
                            and 'compute' in engine.security.nodes.get_node_capabilities('coder')
                            and 'compute' in coder.zero_trust.nodes.get_node_capabilities('coder'))
                async def exchange(peer_id,message):
                    peer=await asyncio.to_thread(node_registry.get_node,peer_id)
                    if not peer:raise ValueError('Peer is no longer approved')
                    address=endpoint((peer.connection_metadata or {})['kingdom_endpoint'])
                    from backend.cluster.mesh_api import mesh_tls
                    tls=await asyncio.to_thread(mesh_tls)
                    async with httpx.AsyncClient(timeout=8,follow_redirects=False,trust_env=False,verify=tls) as client:
                        response=await client.post(address+'/nodes/rpc',json=message)
                        response.raise_for_status();return response.json()
                _analysis_worker=PeerAnalysis(db,node_registry,KingdomIdentity.get_or_create(),permitted,exchange,event_bus.publish)
    return _analysis_worker


async def consume_peer_analysis(node_id):
    # First-use construction opens the durable receipt table; keep SQLite off
    # the Commander event loop just like later registry and receipt operations.
    worker = await asyncio.to_thread(configured_analysis_worker)
    from backend.api import engine, task_lease_manager, handle_cluster_rpc, RPCMessageRequest
    from backend.cluster.peer_analysis_return import dispatch_one
    result = await dispatch_one(worker, node_id, engine, task_lease_manager,
                                lambda proof: handle_cluster_rpc(RPCMessageRequest.model_validate(proof)))
    if result['status'] != 'idle':
        return result
    return await worker.tick(node_id)

peer_connections = PeerConnections(node_registry, reconnect, event_bus, refresh=refresh_mesh,work=consume_peer_analysis)


@router.get('/connections/status')
def connection_status():
    return {'automatic_reconnect': True, 'peers': dict(peer_connections.status),
            'membership': 'explicit_owner_approval', 'interval_seconds': peer_connections.interval}
