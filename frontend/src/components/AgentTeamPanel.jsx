import React,{useState} from 'react'
import api from '../api'
import useLiveData from '../hooks/useLiveData'

const terminal = new Set(['needs_independent_tests','needs_owner_review','repair_budget_exhausted','cancelled'])

export default function AgentTeamPanel({profiles=[]}){
 const {data,refresh}=useLiveData('/agent-teams',5000)
 const [objective,setObjective]=useState('')
 const [cwd,setCwd]=useState('projects/default')
 const [implementerId,setImplementerId]=useState('')
 const [reviewerId,setReviewerId]=useState('')
 const [maxAttempts,setMaxAttempts]=useState(1)
 const [usageConfirmed,setUsageConfirmed]=useState(false)
 const [busy,setBusy]=useState(false)
 const [error,setError]=useState('')
 const implementers=profiles.filter(p=>['codex','claude'].includes(p.kind)&&p.execution_mode==='workspace_write')
 const selectedImplementer=implementers.find(p=>p.id===implementerId)||implementers[0]
 const reviewers=profiles.filter(p=>['codex','claude'].includes(p.kind)&&p.execution_mode==='read_only'&&p.kind!==selectedImplementer?.kind)
 const selectedReviewer=reviewers.find(p=>p.id===reviewerId)||reviewers[0]
 const perform=async fn=>{setBusy(true);setError('');try{await fn()}catch(e){setError(e.response?.data?.detail||e.message)}finally{setBusy(false)}}
 const create=async e=>{
  e.preventDefault()
  await perform(async()=>{
   const key=globalThis.crypto?.randomUUID?.()||`team-${Date.now()}-${Math.random().toString(16).slice(2)}`
   await api.post('/agent-teams',{idempotency_key:key,objective,cwd,implementer_id:selectedImplementer.id,reviewer_id:selectedReviewer.id,max_attempts:Number(maxAttempts),usage_confirmed:usageConfirmed})
   setObjective('')
   setUsageConfirmed(false)
   setMaxAttempts(1)
   await refresh()
  })
 }
 const runs=data?.runs||[]
 return <section className="panel">
  <h2>Run a Codex + Claude engineering team</h2>
  <p>Kingdom queues the workspace-editing agent, sends the working tree to a different provider for read-only review, then runs the receipt-verified focused Kingdom regression tests. Review or test failures can trigger another implementation/review/test cycle, up to the selected attempt limit.</p>
  {error&&<p role="alert">{error}</p>}
  {implementers.length===0||reviewers.length===0?
   <p>Save one workspace-write profile for one provider and a read-only profile for the other provider.</p>:
   <form onSubmit={create}>
    <label>Engineering objective<textarea required rows={4} maxLength={1800} value={objective} onChange={e=>setObjective(e.target.value)} placeholder="Describe the exact change, expected behavior, and acceptance criteria."/></label>
    <label>Project folder (existing clean Git repository root)<input required maxLength={300} value={cwd} onChange={e=>setCwd(e.target.value)} placeholder="projects/kingdom"/></label>
    <label>Implementation engineer<select value={selectedImplementer?.id||''} onChange={e=>setImplementerId(e.target.value)}>{implementers.map(p=><option key={p.id} value={p.id}>{p.name} · {p.kind}</option>)}</select></label>
    <label>Independent reviewer<select value={selectedReviewer?.id||''} onChange={e=>setReviewerId(e.target.value)}>{reviewers.map(p=><option key={p.id} value={p.id}>{p.name} · {p.kind}</option>)}</select></label>
    <label><input type="checkbox" required checked={usageConfirmed} onChange={e=>setUsageConfirmed(e.target.checked)}/>I confirm both CLI accounts will use existing included subscription/free-tier usage, not pay-as-you-go API keys. Kingdom will not purchase credits.</label>
    <label>Maximum implementation attempts<select value={maxAttempts} onChange={e=>setMaxAttempts(Number(e.target.value))}><option value={1}>1 attempt</option><option value={2}>2 attempts</option><option value={3}>3 attempts</option></select></label>
    <button disabled={busy||!objective.trim()||!selectedImplementer||!selectedReviewer||!usageConfirmed}>{busy?'Queueing…':'Start engineering team'}</button>
   </form>}
  <p className="muted">Only one engineering team can be active at a time. Kingdom records the starting Git commit and retains every stage task ID. Use a dedicated clean clone or worktree, not your primary working directory. The QA stage currently runs tests/test_agent_team.py and tests/test_harness_connections.py; a passing process receipt still requires owner diff review. This workflow cannot merge, publish, or deploy.</p>
  <h3>Team runs</h3>
  {runs.length===0?<p>No team runs yet.</p>:runs.map(run=><article className="record-detail" key={run.id}>
   <h4>{run.objective}</h4>
   <p><strong>{run.status.replaceAll('_',' ')}</strong> · attempt {run.attempt}/{run.max_attempts}</p>
   <p>{run.implementer_id} → {run.reviewer_id}</p>
   {run.implementation_task_id&&<p>Implementation task: <code>{run.implementation_task_id}</code></p>}
   {run.review_task_id&&<p>Review task: <code>{run.review_task_id}</code></p>}
   {run.test_task_id&&<p>QA task: <code>{run.test_task_id}</code></p>}
   {run.review&&<div><p><strong>Independent review:</strong> {run.review.verdict} — {run.review.summary}</p>
    {(run.review.findings||[]).map((finding,i)=><p key={i}><strong>{finding.severity}</strong> {finding.file||'Project'}{finding.line?':'+finding.line:''}: {finding.message}</p>)}
    {(run.review.tests_observed||[]).map((test,i)=><p key={i}>Reviewer-reported test note (unverified): {test.status} · {test.command} {test.note}</p>)}
   </div>}
   {run.test_report&&<div className="record-detail">
    <p><strong>Receipt-verified QA:</strong> {run.test_report.state} · {run.test_report.tests_run??'—'} tests · {run.test_report.tests_passed?'passed':'not passed'}</p>
    <p className="muted">{run.test_report.scope}</p>
   </div>}
   {run.task_history?.length>0&&<div>
    <p><strong>Execution history</strong></p>
    {run.task_history.map((item,i)=><p key={i}>{item.stage} · attempt {item.attempt} · <code>{item.task_id}</code></p>)}
   </div>}
   {run.last_error&&<p role="alert">{run.last_error}</p>}
   {!terminal.has(run.status)&&<button disabled={busy} onClick={()=>perform(async()=>{await api.post(`/agent-teams/${run.id}/cancel`);await refresh()})}>Stop team run</button>}
   {run.status==='needs_owner_review'&&<p>Inspect the diff and the retained implementation, review, and QA receipts. Owner acceptance is still required; no merge or release is authorized.</p>}
   {run.status==='needs_independent_tests'&&<p>Legacy run: reviewer passed, but independent tests remain outstanding.</p>}
   {run.status==='repair_budget_exhausted'&&<p>Repair budget reached. Owner review is required before another assignment.</p>}
  </article>)}
 </section>
}
