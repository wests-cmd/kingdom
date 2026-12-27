import React, { useState, useEffect } from 'react';
import { api } from '../api';
import DevicePairing,{MobileCompanions} from '../components/DevicePairing';
import ConnectDevice from './ConnectDevice';
import CommandGroups from '../components/CommandGroups';
import useLiveData from '../hooks/useLiveData';
import TaskResult from '../components/common/TaskResult';
import KingdomPeers from '../components/KingdomPeers';
import ComputerIdentity from '../components/ComputerIdentity';
import ComputerTopology from '../components/ComputerTopology';
import KingdomUpdates from '../components/KingdomUpdates';
import {deviceLabel,capabilityLabel,fingerprintLabel,nodeStateLabel,isMobileCompanion} from '../components/common/presentation';
import DeviceSnapshotStatus from '../components/DeviceSnapshotStatus';

function powerLabel(power) {
  if (power?.status === 'no_battery') return 'No battery reported';
  if (power?.status !== 'battery' || !Number.isFinite(power.battery_percent) || typeof power.plugged !== 'boolean') return 'Unknown';
  return `${Math.round(power.battery_percent)}% · ${power.plugged ? 'Plugged in' : 'On battery'}`;
}

export function Nodes() {
  const {data: hierarchy, error: hierarchyError} = useLiveData('/hierarchy',10000);
  const [kingdomIdentity, setKingdomIdentity] = useState(null);
  const [nodes, setNodes] = useState([]);
  const [pendingNodes, setPendingNodes] = useState([]);
  const [companions,setCompanions] = useState([]);
  const [mobileBusy,setMobileBusy] = useState(''),[mobileMessage,setMobileMessage] = useState('');
  const [loading, setLoading] = useState(true);
  const [error,setError] = useState("");
  const [hasDeviceSnapshot, setHasDeviceSnapshot] = useState(false);
  const [deviceSnapshotUpdated, setDeviceSnapshotUpdated] = useState(null);
  const [showPairModal, setShowPairModal] = useState(false);
  const [invitation, setInvitation] = useState(null);
  const [activeTab, setActiveTab] = useState('nodes');
  const {data: taskData, error: taskError} = useLiveData('/tasks',5000);
  const clusterTasks = (taskData || []).filter(task => task.lease_id || task.metadata?.offload || task.metadata?.execution_target === 'remote');

  const fetchClusterState = async () => {
    try {
      const [idData, nodesData, pendingData] = await Promise.all([
        api.getKingdomIdentity(),
        api.listClusterNodes(),
        api.listPendingNodes()
      ]);
      setKingdomIdentity(idData);
      setNodes((nodesData || []).filter(node => !node.is_local && !isMobileCompanion(node) && node.public_identity && node.fingerprint));
      setCompanions((nodesData || []).filter(node => !node.is_local && isMobileCompanion(node)));
      setPendingNodes((pendingData || []).filter(node => !isMobileCompanion(node)));
      setError("");
      setHasDeviceSnapshot(true);
      setDeviceSnapshotUpdated(new Date());
    } catch (err) {
      setError('Could not refresh device records. Check the Kingdom connection.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchClusterState();
    const timer = setInterval(fetchClusterState,5000);
    return () => clearInterval(timer);
  }, []);

  const handleCreateInvitation = async () => {
    try {
      const inv = await api.createPairingInvitation(600);
      setInvitation(inv);
      setShowPairModal(true);
    } catch (err) {
      alert('Failed to generate pairing invitation: ' + err.message);
    }
  };

  const handleApproveNode = async (nodeId, requestedCaps) => {
    try {
      await api.approveNode(nodeId, requestedCaps);
      fetchClusterState();
    } catch (err) {
      alert('Failed to approve node: ' + err.message);
    }
  };

  const handleRejectNode = async (nodeId) => {
    try {
      await api.rejectNode(nodeId, 'Rejected from Command Center UI');
      fetchClusterState();
    } catch (err) {
      alert('Failed to reject node: ' + err.message);
    }
  };

  const handleRevokeNode = async (nodeId) => {
    if (!confirm(`Are you sure you want to revoke Knight ${nodeId}?`)) return;
    try {
      await api.revokeNode(nodeId, 'Revoked by administrator');
      fetchClusterState();
    } catch (err) {
      alert('Failed to revoke node: ' + err.message);
    }
  };

  const handleMobileAction = async (device,action) => {
    if(action==='revoke'&&!confirm(`Revoke companion access for ${deviceLabel(device.public_identity?.display_name||device.id,'this device')}?`))return;
    setMobileBusy(device.id);setMobileMessage('');
    try {
      const result=action==='approve'?await api.approveMobileDevice(device.id):await api.revokeMobileDevice(device.id);
      if(result.device_id!==device.id||result.status!==(action==='approve'?'approved':'revoked'))throw new Error('Unconfirmed companion change');
      setMobileMessage(action==='approve'?'Companion approval recorded. No compute or owner access was granted.':'Companion access revoked.');
      await fetchClusterState();
    } catch(err) {
      const detail=err.response?.data?.detail;
      setMobileMessage(typeof detail==='string'?detail:'The companion change could not be confirmed. Refresh records before retrying.');
    } finally {setMobileBusy('');}
  };


  return (
    <div style={{ minWidth:0, overflowWrap:"anywhere", padding: "clamp(8px, 3vw, 24px)", display: "flex", flexDirection: "column", gap: "24px" }}>
      <DeviceSnapshotStatus hasSnapshot={hasDeviceSnapshot} loading={loading} error={error} updated={deviceSnapshotUpdated} />
      <ComputerIdentity data={hierarchy} error={hierarchyError}/>
      <KingdomUpdates/>
      <ComputerTopology hierarchy={hierarchy}/>
      {/* Header */}
      <div style={{ display: "flex", flexWrap:"wrap", gap:"8px", minWidth:0, justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid var(--border-color)", paddingBottom: "16px" }}>
        <div>
          <h1 style={{ fontSize: "20px", fontWeight: "700", color: "var(--text-main)", display: "flex", flexWrap:"wrap", minWidth:0, alignItems: "center", gap: "8px" }}>
            Computer cluster
          </h1>
          <p style={{ fontSize: "12px", color: "var(--text-muted)", marginTop: "4px" }}>
            Kingdom coordinates models, agents and approved computers to complete tasks, verify results and learn from outcomes.
          </p>
        </div>
        <div style={{ display: "flex", flexWrap:"wrap", gap: "12px" }}>
          <button
            onClick={fetchClusterState}
            style={{ padding: "6px 14px", background: "var(--input-bg)", border: "1px solid var(--surface-border)", color: "var(--text-main)", borderRadius: "4px", fontSize: "12px", cursor: "pointer" }}
          >
            Refresh
          </button>
          <button
            onClick={handleCreateInvitation}
            style={{ padding: "6px 14px", background: "var(--accent-primary)", color: "var(--accent-on-primary)", border: "none", borderRadius: "4px", fontSize: "12px", fontWeight: "600", cursor: "pointer" }}
          >
            Invite a Knight computer
          </button>
        </div>
      </div>

      {/* Kingdom Identity Banner */}
      {kingdomIdentity && (
        <div style={{ padding: "16px", background: "var(--input-bg)", border: "1px solid var(--surface-border)", borderRadius: "6px", display: "flex", flexWrap:"wrap", gap:"8px", minWidth:0, justifyContent: "space-between", alignItems: "center" }}>
          <div style={{ display: "flex", flexWrap:"wrap", minWidth:0, alignItems: "center", gap: "16px" }}>
            <div style={{ fontSize: "24px", padding: "8px", background: "#2a1213", border: "1px solid #4d181a", borderRadius: "6px" }}>
              K
            </div>
            <div>
              <div style={{ fontSize: "10px", fontWeight: "700", color: "var(--accent-red)", textTransform: "uppercase", letterSpacing: "1px" }}>
                Kingdom Commander Identity
              </div>
              <div style={{ fontSize: "16px", fontWeight: "700", color: "var(--text-main)", display: "flex", flexWrap:"wrap", minWidth:0, alignItems: "center", gap: "8px" }}>
                {kingdomIdentity.display_name} <span style={{ fontSize: "11px", padding: "2px 6px", background: "var(--input-bg)", color: "var(--text-muted)", borderRadius: "3px", fontFamily: "monospace" }}>{kingdomIdentity.node_id}</span>
              </div>
              <div style={{ fontSize: "11px", color: "var(--text-muted)", fontFamily: "monospace", marginTop: "2px" }}>
                Fingerprint: <span style={{ color: "var(--text-main)" }}>{kingdomIdentity.fingerprint}</span>
              </div>
            </div>
          </div>
          <div>
            <span style={{ fontSize: "11px", padding: "4px 10px", background: "#0a2912", color: "#4ade80", border: "1px solid #166534", borderRadius: "12px", fontWeight: "500" }}>
              Commander identity available
            </span>
          </div>
        </div>
      )}

      <CommandGroups />
      <section className="panel" aria-label="Cluster work">
        <h2>Work across computers</h2>
        <p>Plan → place → execute → verify → remember → adapt. Pair a computer, grant its capabilities, then approve a mission in Tasks. Only supported steps can move to another computer.</p>
        <p className="muted">Pairing and an online status do not prove a job completed. Each task below keeps its assignment and execution evidence separate.</p>
        {taskError && <p role="alert">Cluster task records could not be refreshed.</p>}
        {taskData === null ? <p>Loading work records…</p> : !clusterTasks.length ? <p>No remote task leases or offload requests recorded yet.</p> : clusterTasks.slice().sort((a,b) => new Date(b.created_at) - new Date(a.created_at)).slice(0,20).map(task => <article className="task-record" key={task.id}>
          <h3>{task.metadata?.tool || 'Cluster task'}</h3>
          <p><span className="status-chip">{task.status}</span> · Task {task.id}</p>
          <p>Assigned computer: {task.assigned_knight || 'Not assigned'}{task.lease_id ? ' · lease recorded' : ''}</p>
          {task.metadata?.offload_reason && <p>{task.metadata.offload_reason}</p>}
          {task.result ? <TaskResult result={task.result} taskId={task.id}/> : <p className="muted">No execution result recorded.</p>}
        </article>)}
      </section>
      <MobileCompanions devices={companions} loading={loading} error={error} busyId={mobileBusy} onApprove={device=>handleMobileAction(device,'approve')} onRevoke={device=>handleMobileAction(device,'revoke')}/>
      {mobileMessage&&<p role="status">{mobileMessage}</p>}
      {/* Navigation Tabs */}
      <div style={{ display: "flex", flexWrap:"wrap", borderBottom: "1px solid var(--surface-border)", fontSize: "13px", fontWeight: "500" }}>
        <button
          onClick={() => setActiveTab('nodes')}
          style={{ padding: "8px 16px", border: "none", borderBottom: activeTab === 'nodes' ? "2px solid var(--accent-red)" : "2px solid transparent", background: "none", color: activeTab === 'nodes' ? "var(--accent-red)" : "var(--text-muted)", cursor: "pointer" }}
        >
          Paired Knights ({nodes.length})
        </button>
        <button
          onClick={() => setActiveTab('pending')}
          style={{ padding: "8px 16px", border: "none", borderBottom: activeTab === 'pending' ? "2px solid var(--accent-red)" : "2px solid transparent", background: "none", color: activeTab === 'pending' ? "var(--accent-red)" : "var(--text-muted)", cursor: "pointer", display: "flex", flexWrap:"wrap", minWidth:0, alignItems: "center", gap: "6px" }}
        >
          Pending Approvals
          {pendingNodes.length > 0 && (
            <span style={{ padding: "2px 6px", background: "var(--accent-primary)", color: "var(--accent-on-primary)", fontSize: "10px", borderRadius: "10px" }}>{pendingNodes.length}</span>
          )}
        </button>
        <button
          onClick={() => setActiveTab('join')}
          style={{ padding: "8px 16px", border: "none", borderBottom: activeTab === 'join' ? "2px solid var(--accent-red)" : "2px solid transparent", background: "none", color: activeTab === 'join' ? "var(--accent-red)" : "var(--text-muted)", cursor: "pointer" }}
        >
          Connect a phone / device
        </button>
      </div>

      {/* TAB 1: Active Nodes */}
      {activeTab === 'nodes' && (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 320px), 1fr))", gap: "16px" }}>
          {!loading && !nodes.length && <p>No paired Knight computers recorded. Invite a computer to add one.</p>}
          {nodes.map((node) => (
            <div key={node.id} style={{ padding: "16px", background: "var(--input-bg)", border: "1px solid var(--surface-border)", borderRadius: "6px", display: "flex", flexDirection: "column", gap: "12px" }}>
              <div style={{ display: "flex", flexWrap:"wrap", gap:"8px", minWidth:0, justifyContent: "space-between", alignItems: "flex-start" }}>
                <div>
                  <div style={{ fontWeight: "700", color: "var(--text-main)", fontSize: "14px", display: "flex", flexWrap:"wrap", minWidth:0, alignItems: "center", gap: "6px" }}>
                    {deviceLabel(node.public_identity?.display_name || node.id)}
                    <span style={{ fontSize: "10px", padding: "1px 6px", background: "var(--input-bg)", color: "var(--text-muted)", borderRadius: "3px", textTransform: "uppercase" }}>{deviceLabel(node.role,'Remote device')}</span>
                  </div>
                  <div style={{ fontSize: "11px", fontFamily: "monospace", color: "#777", marginTop: "4px" }}>
                    FP: {fingerprintLabel(node.fingerprint)}
                  </div>
                </div>
                <span style={{
                  fontSize: "10px", padding: "2px 8px", borderRadius: "3px", fontWeight: "700", textTransform: "uppercase",
                  background: node.node_state === 'CONNECTED' || node.node_state === 'APPROVED' ? '#0a2912' : node.node_state === 'REVOKED' ? '#2a1213' : '#2a220a',
                  color: node.node_state === 'CONNECTED' || node.node_state === 'APPROVED' ? '#4ade80' : node.node_state === 'REVOKED' ? '#f87171' : '#facc15',
                  border: node.node_state === 'CONNECTED' || node.node_state === 'APPROVED' ? '1px solid #166534' : node.node_state === 'REVOKED' ? '1px solid #7f1d1d' : '1px solid #713f12'
                }}>
                  {node.is_local ? `LOCAL / ${nodeStateLabel(node.status)}` : nodeStateLabel(node.node_state)}
                </span>
              </div>

              <div style={{ fontSize: "11px", color: "var(--text-muted)", display: "flex", flexDirection: "column", gap: "4px" }}>
                <div>Health: {node.health || 'Not reported'} · Current task: {node.current_task || 'None reported'}</div>
                <div>Last heartbeat: {node.last_heartbeat ? new Date(node.last_heartbeat * 1000).toLocaleString() : 'Not reported'}</div>
                <div>Reported load: CPU {Number.isFinite(node.connection_metadata?.load_metrics?.cpu_percent) ? `${node.connection_metadata.load_metrics.cpu_percent}%` : 'unavailable'} · Memory {Number.isFinite(node.connection_metadata?.load_metrics?.memory_percent) ? `${node.connection_metadata.load_metrics.memory_percent}%` : 'unavailable'}</div>
                <div>Reported power: {powerLabel(node.connection_metadata?.load_metrics?.power)}</div>
                <div>{node.is_local ? 'Recorded federation grants (local tools are listed in Swarm):' : 'Granted capabilities:'}</div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "4px" }}>
                  {!(node.granted_capabilities || node.capabilities || []).length && <span>None recorded</span>}
                  {(node.granted_capabilities || node.capabilities || []).map((cap, i) => (
                    <span key={i} style={{ padding: "2px 6px", background: "var(--input-bg)", color: "var(--text-main)", borderRadius: "3px", fontSize: "10px" }}>
                      {capabilityLabel(cap)}
                    </span>
                  ))}
                </div>
              </div>

              <div style={{ display: "flex", flexWrap:"wrap", gap:"8px", minWidth:0, justifyContent: "space-between", alignItems: "center", borderTop: "1px solid var(--surface-border)", paddingTop: "8px", fontSize: "11px" }}>
                <span style={{ color: "var(--text-muted)" }}>
                  {node.is_local ? 'Built-in worker · managed by the install profile' : 'Remote / WAN Network'}
                </span>
                {!node.is_local && node.node_state !== 'REVOKED' && (
                  <button
                    onClick={() => handleRevokeNode(node.id)}
                    style={{ background: "none", border: "none", color: "#f87171", cursor: "pointer", fontWeight: "600" }}
                  >
                    Revoke Knight
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* TAB 2: Pending Approvals */}
      {activeTab === 'pending' && (
        <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
          {pendingNodes.length === 0 ? (
            <div style={{ padding: "32px", textAlign: "center", color: "var(--text-muted)", background: "var(--input-bg)", border: "1px solid var(--surface-border)", borderRadius: "6px" }}>
              No pending Knight pairing requests.
            </div>
          ) : (
            pendingNodes.map((node) => (
              <div key={node.id} style={{ padding: "16px", background: "var(--input-bg)", border: "1px solid #3d2b00", borderRadius: "6px", display: "flex", flexDirection: "column", gap: "12px" }}>
                <div style={{ display: "flex", flexWrap:"wrap", gap:"8px", minWidth:0, justifyContent: "space-between", alignItems: "flex-start" }}>
                  <div>
                    <div style={{ fontSize: "15px", fontWeight: "700", color: "var(--text-main)" }}>
                      {deviceLabel(node.id,'Pending device')}
                    </div>
                    <div style={{ fontSize: "11px", fontFamily: "monospace", color: "var(--text-muted)", marginTop: "2px" }}>
                      Fingerprint: <span style={{ color: "var(--text-main)" }}>{fingerprintLabel(node.fingerprint)}</span>
                    </div>
                  </div>
                  <span style={{ padding: "4px 8px", background: "#2a220a", color: "#facc15", border: "1px solid #713f12", fontSize: "11px", borderRadius: "4px", fontWeight: "600" }}>
                    Waiting for Human Approval
                  </span>
                </div>

                <div style={{ background: "#0a0a0a", padding: "10px", borderRadius: "4px", border: "1px solid var(--surface-border)", fontSize: "11px" }}>
                  <div style={{ fontWeight: "600", color: "var(--text-muted)", marginBottom: "4px" }}>Requested Capabilities:</div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "4px" }}>
                    {(node.capabilities || []).map((cap) => (
                      <span key={cap} style={{ padding: "2px 6px", background: "var(--input-bg)", color: "#eee", borderRadius: "3px" }}>
                        {capabilityLabel(cap)}
                      </span>
                    ))}
                  </div>
                </div>

                <div style={{ display: "flex", justifyContent: "flex-end", gap: "8px", paddingTop: "4px" }}>
                  <button
                    onClick={() => handleRejectNode(node.id)}
                    style={{ padding: "6px 12px", background: "var(--input-bg)", border: "1px solid var(--surface-border)", color: "var(--text-main)", fontSize: "12px", borderRadius: "4px", cursor: "pointer" }}
                  >
                    Reject
                  </button>
                  <button
                    onClick={() => handleApproveNode(node.id, node.capabilities)}
                    style={{ padding: "6px 12px", background: "#166534", border: "none", color: "var(--text-main)", fontSize: "12px", fontWeight: "600", borderRadius: "4px", cursor: "pointer" }}
                  >
                    Approve Device / Knight
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* TAB 3: Join Kingdom */}
      {activeTab === 'join' && <><KingdomPeers nodes={nodes}/><DevicePairing /><ConnectDevice /></>}

      {/* Pairing Invitation Modal */}
      {showPairModal && invitation && (
        <div style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,0.85)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 1000 }}>
          <div style={{ background: "var(--input-bg)", border: "1px solid var(--surface-border)", borderRadius: "8px", width: "calc(100% - 24px)", maxWidth: "400px", maxHeight:"90dvh", overflowY:"auto", boxSizing:"border-box", padding: "20px", display: "flex", flexDirection: "column", gap: "16px" }}>
            <div style={{ display: "flex", flexWrap:"wrap", gap:"8px", minWidth:0, justifyContent: "space-between", alignItems: "center" }}>
              <h3 style={{ fontSize: "16px", fontWeight: "700", color: "var(--text-main)" }}>
                📱 Pairing Invitation
              </h3>
              <button onClick={() => setShowPairModal(false)} style={{ background: "none", border: "none", color: "var(--text-muted)", fontSize: "16px", cursor: "pointer" }}>✕</button>
            </div>

            <div style={{ textAlign: "center", padding: "16px", background: "#0a0a0a", border: "1px solid var(--surface-border)", borderRadius: "6px", display: "flex", flexDirection: "column", gap: "4px" }}>
              <div style={{ fontSize: "10px", color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: "1px" }}>Single-Use Pairing Code</div>
              <div style={{ fontSize: "28px", fontFamily: "monospace", fontWeight: "700", color: "var(--accent-red)", letterSpacing: "2px" }}>
                {invitation.code}
              </div>
              <div style={{ fontSize: "11px", color: "var(--text-muted)" }}>
                Expires in {Math.round((invitation.expires_at - Date.now() / 1000) / 60)} minutes
              </div>
            </div>

            <div style={{ fontSize: "11px", color: "var(--text-muted)", display: "flex", flexDirection: "column", gap: "4px" }}>
              <div style={{ display: "flex", flexWrap:"wrap", gap:"8px", minWidth:0, justifyContent: "space-between" }}>
                <span>Target Kingdom:</span>
                <span style={{ color: "#eee", fontFamily: "monospace" }}>{invitation.kingdom_id}</span>
              </div>
            </div>

            <button
              onClick={() => setShowPairModal(false)}
              style={{ width: "100%", padding: "8px", background: "var(--input-bg)", color: "var(--text-main)", border: "none", borderRadius: "4px", fontSize: "12px", cursor: "pointer" }}
            >
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
