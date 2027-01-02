import React, {useState} from 'react'
import api from '../api'
import useLiveData from '../hooks/useLiveData'
import OrchestrationBoard from '../components/OrchestrationBoard'
import SystemHealth from '../components/SystemHealth'
import NotificationCenter from '../components/NotificationCenter'
import ApprovalsView from '../components/security/ApprovalsView'
import SwarmGraph from '../components/graphs/SwarmGraph'
import ComputerIdentity from '../components/ComputerIdentity'
import {plainLanguageOverview, taskCounts, taskStatusInfo} from '../components/common/userStatus'
import {homeTaskGroups, homeTaskTitle, homeTaskEvidence} from '../components/common/homeSummary'
import {getSnapshotFreshness, deviceSnapshotSummary, agentSnapshotSummary, approvalSnapshotSummary} from '../components/common/homeLiveSummary'
import ModelProfiles from '../components/ModelProfiles'
import {offlineTextAnalysisPayload} from '../components/common/commandCenter'

function AdvancedHomeDetails() {
  const {data:hierarchy,error} = useLiveData('/hierarchy',10000)
  return <div className="home-advanced">
    <p className="muted">Advanced details use separate recorded inventories and activity reports. A connected computer or an agent response does not prove a task succeeded.</p>
    <ComputerIdentity data={hierarchy} error={error}/>
    <OrchestrationBoard/>
    <ApprovalsView/>
    <SwarmGraph/>
  </div>
}

function TaskRow({task,finished=false,onNavigate}) {
  const info=taskStatusInfo(task?.status)
  const evidence=finished ? homeTaskEvidence(task):null
  const date=task?.created_at ? new Date(task.created_at) : null
  const validDate=date && Number.isFinite(date.getTime())
  return <li className="home-task-row">
    <div className="home-task-title"><strong>{homeTaskTitle(task)}</strong><span className="status-chip">{info.label}</span></div>
    <p>{info.explanation}</p>
    {evidence && <p className="muted"><strong>Evidence:</strong> {evidence}</p>}
    {!finished && <p className="muted"><strong>Next:</strong> {info.next}</p>}
    <div className="home-task-footer"><small>{validDate ? date.toLocaleString() : 'Time not recorded'}</small>
      <button type="button" onClick={()=>onNavigate?.('Tasks')}>Open task details</button></div>
  </li>
}

function WorkSection({heading,description,tasks,dataReady,finished=false,onNavigate,emptyMessage}) {
  return <section className="panel home-work-section" aria-label={heading}>
    <div className="section-heading">
      <div><h2>{heading}</h2><p className="muted">{description}</p></div>
      <button type="button" onClick={()=>onNavigate?.('Tasks')}>All tasks</button>
    </div>
    {!dataReady ? <p role="status">Task information not available yet.</p>
      : tasks.length ? <ul className="home-task-list">{tasks.map((task,index)=>
        <TaskRow key={task.id || index} task={task} onNavigate={onNavigate} finished={finished}/>)}</ul>
      : <p className="muted">{emptyMessage}</p>}
  </section>
}

export default function Dashboard({onNavigate,interfaceMode='easy'}) {
  const statusFeed=useLiveData('/status',3000)
  const tasksFeed=useLiveData('/tasks',3000)
  const securityFeed=useLiveData('/security/status',5000)
  const devicesFeed=useLiveData('/nodes',10000)
  const agentsFeed=useLiveData('/knights',4000)
  const profilesFeed=useLiveData('/workspace/model-profiles',10000)
  const configuredProfiles=Array.isArray(profilesFeed.data?.profiles)?profilesFeed.data.profiles:null
  const [offlineText,setOfflineText]=useState('')
  const [offlineBusy,setOfflineBusy]=useState(false)
  const [offlineMessage,setOfflineMessage]=useState('')
  const [advancedOverride,setAdvancedOverride]=useState(null)
  const [showHealth,setShowHealth]=useState(false)
  const advanced=advancedOverride===null ? interfaceMode==='advanced' : advancedOverride
  const [busy,setBusy]=useState(false)
  const [actionError,setActionError]=useState('')
  const runtime=statusFeed.data
  const tasks=Array.isArray(tasksFeed.data)?tasksFeed.data:null
  const security=securityFeed.data
  const dataReady=runtime && tasks && security && !statusFeed.error && !tasksFeed.error && !securityFeed.error
  const lastUpdated=(statusFeed.updated && tasksFeed.updated && securityFeed.updated)
    ? new Date(Math.min(statusFeed.updated.getTime(),tasksFeed.updated.getTime(),securityFeed.updated.getTime())) : null
  const connection=[statusFeed.error,tasksFeed.error,securityFeed.error].some(Boolean)
    ? 'OFFLINE' : dataReady ? 'LIVE' : 'CONNECTING'
  const overview=plainLanguageOverview({connection,lastUpdated,runtime,security,tasks})
  const counts=taskCounts(tasks)
  const groups=homeTaskGroups(tasks)
  const current=!!dataReady
  const taskSnapshot=getSnapshotFreshness({
    hasSnapshot:Array.isArray(tasks),
    hasResponse:tasksFeed.data !== null && tasksFeed.data !== undefined,
    error:tasksFeed.error,
    updated:tasksFeed.updated,
    sourceLabel:'task'
  })
  const deviceSummary=deviceSnapshotSummary(devicesFeed.data,devicesFeed.error,devicesFeed.updated)
  const agentSummary=agentSnapshotSummary(agentsFeed.data,agentsFeed.error,agentsFeed.updated)
  const approvalsSummary=approvalSnapshotSummary(security,securityFeed.error,securityFeed.updated)
  const pendingApprovals=approvalsSummary.pendingCount

  async function refreshAll(){
    await Promise.allSettled([
      statusFeed.refresh(),tasksFeed.refresh(),securityFeed.refresh(),
      devicesFeed.refresh(),agentsFeed.refresh(),profilesFeed.refresh()
    ])
  }
  async function changeRuntime(action) {
    if (!current || busy) return
    setBusy(true);setActionError('')
    try {await api.post(action==='start'?'/start':'/stop');await refreshAll()}
    catch {setActionError('Kingdom could not confirm this runtime command. Check the Runtime status and connection before retrying.')}
    finally {setBusy(false)}
  }

  async function submitOfflineAnalysis(event) {
    event.preventDefault()
    let payload
    try { payload=offlineTextAnalysisPayload(offlineText) }
    catch(error) { setOfflineMessage(error.message); return }
    setOfflineBusy(true);setOfflineMessage('')
    try {
      const {data}=await api.post('/tasks',payload)
      setOfflineText('')
      setOfflineMessage(`Saved task ${data.id} (${String(data.status || 'status unavailable')}). It uses Kingdom's built-in analyzer and does not call an AI model.`)
      await tasksFeed.refresh()
    } catch(error) {
      setOfflineMessage(error.response?.data?.detail || 'The offline analysis task could not be saved. Refresh Tasks before retrying.')
    } finally { setOfflineBusy(false) }
  }

  return <div className="home-control-center">
    <header className="home-welcome">
      <div><p className="eyebrow">Local-first workspace</p><h1>Command Center</h1>
        <p className="muted">See what needs you, what is happening, and what Kingdom actually recorded as finished.</p></div>
      <button type="button" onClick={refreshAll}>Refresh information</button>
    </header>

    <section className="panel home-overview" aria-label="Kingdom system status">
      <div className="section-heading">
        <div><h2>Kingdom right now</h2>
          <p className="muted">{lastUpdated ? 'Last synchronized at ' + lastUpdated.toLocaleTimeString() : 'Waiting for a complete status report'}</p>
        </div>
        <span className="status-chip">{connection==='LIVE'?'Information current':connection==='OFFLINE'?'Update failed':'Connecting'}</span>
      </div>
      <p role="status" className="home-headline"><strong>{overview.headline}</strong></p>
      <p>{overview.explanation}</p>
      <p><strong>Next step:</strong> {overview.next}</p>
      {(statusFeed.error || tasksFeed.error || securityFeed.error) && <p role="alert">
        One or more status sources could not refresh. Previous values may be out of date. Do not assume any action completed.</p>}
      <div className="home-summary-grid" aria-label="Status at a glance">
        <div className="card"><div className="card-title">Runtime</div><div className="card-value">
          {!current?'Unknown':runtime.running===true?'ACTIVE':runtime.running===false?'STOPPED':'Unknown'}</div>
          <small>{current?'Task processing switch on this computer':'Cannot confirm the current state'}</small>
        </div>
        <div className="card"><div className="card-title">Waiting / assigned</div><div className="card-value">
          {counts?counts.queued+counts.running:'—'}</div>
          <small>{taskSnapshot.detail}</small>
        </div>
        <div className="card"><div className="card-title">Approvals waiting</div><div className="card-value">
          {pendingApprovals??'—'}</div>
          <small>{approvalsSummary.detail}</small>
        </div>
        <div className="card"><div className="card-title">Recorded as finished</div><div className="card-value">
          {counts?counts.completed:'—'}</div>
          <small>{taskSnapshot.detail} Check each result's evidence.</small>
        </div>
        <div className="card"><div className="card-title">Remote devices</div><div className="card-value">
          {deviceSummary.total??'—'}</div>
          <small>{deviceSummary.breakdown}</small>
          <small>{deviceSummary.detail}</small>
        </div>
        <div className="card"><div className="card-title">Built-in agents</div><div className="card-value">
          {agentSummary.total??'—'}</div>
          <small>{agentSummary.breakdown}</small>
          <small>{agentSummary.detail}</small>
        </div>
      </div>
      <div className="action-row">
        <button type="button" className="primary-red" disabled={!current || busy || runtime.running!==false}
          onClick={()=>changeRuntime('start')}>Start Runtime</button>
        <button type="button" disabled={!current || busy || runtime.running!==true}
          onClick={()=>changeRuntime('stop')}>Stop Runtime</button>
        <button type="button" onClick={()=>onNavigate?.('Tasks')}>Create a task</button>
        <button type="button" onClick={()=>onNavigate?.('Workbench')}>Talk & work</button>
      </div>
      {actionError && <p role="alert">{actionError}</p>}
    </section>

    <section className="panel home-work-section" aria-label="Command Center actions">
      <div className="section-heading">
        <div><h2>Start here</h2><p className="muted">Use local tools first. Connect a model only when a task needs one; pair remote computers only after reviewing their requested permissions.</p></div>
      </div>
      <div className="grid-cards">
        <div className="card">
          <div className="card-title">Saved model connections</div>
          <div className="card-value">{profilesFeed.error ? 'Unavailable' : configuredProfiles === null ? '…' : configuredProfiles.length}</div>
          <small>{configuredProfiles === null ? 'Connection inventory not available' : 'Configured profiles; this count does not mean a model is currently reachable.'}</small>
          <div className="action-row"><button type="button" onClick={()=>onNavigate?.('Routing')}>Choose a provider</button></div>
        </div>
        <div className="card">
          <div className="card-title">Guided work</div>
          <div className="card-value">Plan → Review → Run</div>
          <small>Draft a mission, inspect its steps and deliverables, then approve it before execution.</small>
          <div className="action-row"><button type="button" onClick={()=>onNavigate?.('Tasks')}>Create a task or mission</button></div>
        </div>
        <div className="card">
          <div className="card-title">Trusted computers</div>
          <div className="card-value">{deviceSummary.total??'—'}</div>
          <small>{deviceSummary.detail} Pairing does not grant capabilities; review each request first.</small>
          <div className="action-row"><button type="button" onClick={()=>onNavigate?.('Nodes')}>Pair or review devices</button></div>
        </div>
      </div>
      <form className="task-form" onSubmit={submitOfflineAnalysis}>
        <h3>Built-in text analysis · no model required</h3>
        <p className="muted">Counts characters, words and lines, then records a SHA-256 digest. The result is independently recomputed by Kingdom. This is deterministic text inspection, not AI summarization, and it does not send your text to a model provider.</p>
        <label htmlFor="command-center-offline-text">Text to inspect</label>
        <textarea id="command-center-offline-text" rows={5} maxLength={500000} value={offlineText}
          onChange={event=>{setOfflineText(event.target.value);setOfflineMessage('')}}
          placeholder="Paste notes, a document excerpt, or text you want counted and fingerprinted…" />
        <div className="action-row">
          <button type="submit" className="primary-red" disabled={offlineBusy||!offlineText.trim()}>{offlineBusy?'Saving task…':'Run built-in analysis'}</button>
          <button type="button" onClick={()=>onNavigate?.('Tasks')}>Open task history</button>
          <button type="button" onClick={()=>onNavigate?.('Governance')}>Review approvals and permissions</button>
        </div>
        {offlineMessage&&<p role="status">{offlineMessage}</p>}
        <p className="muted">The task is stored locally. When the runtime is stopped it remains queued until you start it; open Tasks to inspect its status and retained verification evidence.</p>
      </form>
      <details>
        <summary>Connect or configure a model provider (optional)</summary>
        <p className="muted">Local Ollama is the default starting point. OpenAI-compatible HTTPS endpoints are optional. Credentials are write-only and encrypted by Kingdom's local profile store.</p>
        <ModelProfiles />
      </details>
    </section>

    <section className="panel home-work-section" aria-label="Needs your attention">
      <div className="section-heading"><div><h2>Needs your attention</h2>
        <p className="muted">Decisions, failures, or work that cannot safely continue.</p></div>
        <button type="button" onClick={()=>onNavigate?.('Governance')}>Review approvals</button></div>
      {approvalsSummary.state==='loading' || approvalsSummary.state==='unavailable'
        ? <p role="status">{approvalsSummary.detail}</p>
        : pendingApprovals>0 ? <div className="home-attention-message" role="status">
          <strong>{pendingApprovals} approval request{pendingApprovals===1?'':'s'} {approvalsSummary.state==='stale'?'were recorded in the last successful snapshot':'waiting for review'}.</strong>
          <p>{approvalsSummary.state==='stale'
            ? 'This count may be out of date. Refresh the information and inspect the current request before deciding.'
            : 'Open Approvals & permissions to check the action, scope, and requesting computer before deciding.'}</p>
          <button type="button" onClick={()=>onNavigate?.('Governance')}>Review each request</button>
        </div> : <p className="muted">{approvalsSummary.detail}</p>}
      {Array.isArray(tasks) ? <>
        {groups?.attention.length ? <ul className="home-task-list">
          {groups.attention.map((task,index)=><TaskRow key={task.id || index} task={task} onNavigate={onNavigate}/>)}
        </ul> : <p className="muted">No task alerts in this task snapshot.</p>}
        {taskSnapshot.state==='stale' && <p role="status">{taskSnapshot.detail}</p>}
        {counts?.unknown>0 && <p className="muted">{counts.unknown} task state{counts.unknown===1?' is':'s are'} unknown. Check the full task record before interpreting the result.</p>}
      </> : <p role="status">{taskSnapshot.detail}</p>}
      <button type="button" onClick={()=>onNavigate?.('Recovery')}>Review recovery options</button>
    </section>

    <WorkSection heading="Working now" description="Tasks queued, assigned, or executing. Assigned does not mean completed."
      tasks={groups?.active || []} dataReady={Array.isArray(tasks)} onNavigate={onNavigate}
      emptyMessage="No tasks are recorded as waiting or in progress."/>
    <WorkSection heading="Recently finished" description="Recorded task outcomes and the evidence available for each."
      tasks={groups?.finished || []} dataReady={Array.isArray(tasks)} onNavigate={onNavigate} finished
      emptyMessage="No completed or cancelled tasks recorded yet."/>

    <NotificationCenter onNavigate={onNavigate}/>

    <section className="panel" aria-label="More information">
      <div className="section-heading"><div><h2>More information</h2>
        <p className="muted">Your computers, permission settings and technical details are available when needed.</p></div></div>
      <div className="action-row">
        <button type="button" onClick={()=>onNavigate?.('Nodes')}>Connected computers</button>
        <button type="button" onClick={()=>onNavigate?.('Governance')}>Permissions</button>
        <button type="button" onClick={()=>onNavigate?.('Recovery')}>Recovery</button>
        <button type="button" aria-expanded={showHealth} onClick={()=>setShowHealth(show=>!show)}>{showHealth?'Hide health':'Computers & model health'}</button>
        <button type="button" aria-expanded={advanced} onClick={()=>setAdvancedOverride(!advanced)}>
          {advanced?'Hide technical details':'Show technical details'}</button>
      </div>
      {showHealth && <SystemHealth/>}
      {advanced && <AdvancedHomeDetails/>}
    </section>
  </div>
}
