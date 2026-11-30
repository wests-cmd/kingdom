import React, { useEffect, useState } from 'react'
import { QRCodeSVG } from 'qrcode.react'
import api from '../api'
import {deviceLabel,fingerprintLabel,nodeStateLabel} from './common/presentation'

export function MobileCompanions({devices,loading,error,busyId,onApprove,onRevoke}) {
 const approval={PENDING_APPROVAL:'Awaiting owner approval',APPROVED:'Owner approved',CONNECTED:'Owner approved',REVOKED:'Revoked',REJECTED:'Rejected',QUARANTINED:'Quarantined'}
 return <section className="panel" aria-label="Phone and browser companions">
  <h2>Phone and browser companions ({loading?'…':devices.length})</h2>
  <p>Companion scope: its own pairing status only. No compute or owner access is granted by companion approval.</p>
  <p className="muted">Registry state and last recorded contact are not a live phone-session check.</p>
  {loading?<p>Loading companion records…</p>:!devices.length&&<p>No phone or browser companions recorded.</p>}
  {error&&<p role="alert">Companion records could not be refreshed. Actions are disabled until a successful refresh.</p>}
  {devices.map(device=><article className="record-detail" key={device.id}>
   <h3>{deviceLabel(device.public_identity?.display_name||device.id,'Mobile companion')}</h3>
   <p>Approval: {approval[device.node_state]||'Approval not reported separately'}</p>
   <p>Recorded device state: {nodeStateLabel(device.node_state)}</p>
   <p>Live phone session not verified.</p>
   <p>Last recorded contact: {Number.isFinite(device.last_heartbeat)&&device.last_heartbeat>0?new Date(device.last_heartbeat*1000).toLocaleString():'Not reported'}</p>
   <details><summary>Device identity</summary><p>Device reference: {device.id}</p><p>Fingerprint: {fingerprintLabel(device.fingerprint)}</p></details>
   {device.node_state==='PENDING_APPROVAL'&&<button disabled={Boolean(busyId)||Boolean(error)} onClick={()=>onApprove(device)}>Approve companion</button>}
   {!['REVOKED','REJECTED'].includes(device.node_state)&&<button disabled={Boolean(busyId)||Boolean(error)} onClick={()=>onRevoke(device)}>{device.node_state==='PENDING_APPROVAL'?'Reject companion':'Revoke companion'}</button>}
  </article>)}
 </section>
}

export default function DevicePairing() {
  const [challenge, setChallenge] = useState(null)
  const [address, setAddress] = useState(window.location.protocol === 'https:' ? window.location.origin : localStorage.getItem('kingdom-device-address') || '')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [now, setNow] = useState(Date.now())
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer) }, [])
  useEffect(() => { localStorage.setItem('kingdom-device-address', address) }, [address])
  const create = async () => {
    setBusy(true); setError('')
    try { setChallenge((await api.post('/mobile/challenge?ttl_seconds=300')).data) }
    catch (e) { setError(e.response?.data?.detail || 'Could not create a connection code. Check your Kingdom connection.') }
    finally { setBusy(false) }
  }
  let base = ''
  try { const url = new URL(address); if (url.protocol === 'https:' && !url.username && !url.password && !url.search && !url.hash && url.pathname === '/' && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) base = url.origin } catch { /* Display setup guidance rather than a broken QR. */ }
  const remaining = challenge ? Math.max(0, Math.ceil(challenge.expires_at - now / 1000)) : 0
  const link = base && challenge && remaining ? `${base}/#/connect?${new URLSearchParams({ code: challenge.code, fingerprint: challenge.kingdom_fingerprint })}` : ''
  return <section className="card" style={{ padding: 20 }}>
    <h2>Add a phone or other device</h2>
    <p>1. Create a connection code. 2. Scan the QR or open the connection page and enter the code. 3. Approve the request under Computers → Phone and browser companions (Nodes &amp; Cluster in advanced mode).</p>
    <label>Kingdom HTTPS address reachable from your device <input aria-label="Kingdom HTTPS address" type="url" placeholder="https://your-kingdom.example" value={address} onChange={e => setAddress(e.target.value)} style={{ width: '100%', padding: 10 }} /></label>
    {!base && <p>The desktop listens only on this computer. For a phone, first provide a reachable HTTPS Kingdom server address. A localhost QR would not connect your phone.</p>}
    <button onClick={create} disabled={busy}>{busy ? 'Creating…' : 'Create connection code'}</button>
    {error && <p role="alert">{error}</p>}
    {challenge && <div style={{ display: 'flex', flexWrap: 'wrap', gap: 24, marginTop: 16 }}>
      <div><p>Single-use connection code</p><strong style={{ fontSize: 24, overflowWrap: 'anywhere' }}>{remaining ? challenge.code : 'Code expired'}</strong><p>Expires in {remaining} seconds. Create a new code if needed.</p>
        {base && <p>Manual entry page: <a href={`${base}/#/connect`} target="_blank" rel="noreferrer">{base}/#/connect</a></p>}
      </div>
      {link && <div><QRCodeSVG value={link} size={220} marginSize={4} level="M" title="Scan to connect to Kingdom" /><p>Scan with your phone camera. No QR service receives your code.</p></div>}
    </div>}
    <p>This creates a limited browser companion request, not owner access or a compute worker. For a compute worker, use a Knight invitation and the Knight daemon.</p>
  </section>
}
