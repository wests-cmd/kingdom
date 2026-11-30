import React,{useState} from 'react'
import api from '../api'

export default function HarnessQuickConnect({onSaved}){
 const [found,setFound]=useState(null),[chosen,setChosen]=useState(null),[path,setPath]=useState(''),[busy,setBusy]=useState(false),[message,setMessage]=useState('')
 const action=async fn=>{setBusy(true);setMessage('');try{await fn()}catch(e){setMessage(e.response?.data?.detail||e.message)}finally{setBusy(false)}}
 const save=()=>action(async()=>{
  if(!path.trim())throw Error('Choose the installed executable location')
  if(/\.(cmd|bat)$/i.test(path))throw Error('This Windows command script needs an explicit launcher. Use the advanced connection form with its documented launcher.')
  await api.put(`/harnesses/${encodeURIComponent(chosen.id)}`,{
   name:chosen.name,kind:chosen.adapter,execution_mode:chosen.execution_mode,
   argv:[path,...chosen.arguments],environment:{},timeout_seconds:600,output_protocol:'text'
  })
  await onSaved?.()
  setMessage(`${chosen.name} saved. It has not started an agent or changed Kingdom permissions.`)
  setChosen(null)
 })
 return <section className="panel">
  <h2>Connect an AI worker</h2>
  <p>Choose an installed agent. Codex and Claude have separate read-only reviewer and workspace-edit profiles. Each keeps its own sign-in.</p>
  <button disabled={busy} onClick={()=>action(async()=>setFound((await api.get('/harnesses/discovery')).data))}>Find Hermes, Claude and Codex on this computer</button>
  {found&&<>
   <p>{found.notice}</p>
   <div className="action-row">{found.presets.map(p=><button key={p.id} disabled={busy} onClick={()=>{setChosen(p);setPath(p.executable||'');setMessage('')}}>
    {p.name} · {p.executable?'found':'choose location'}
   </button>)}</div>
  </>}
  {chosen&&<form onSubmit={e=>{e.preventDefault();save()}}>
   <h3>{chosen.name}</h3>
   <label>Installed executable location<input required value={path} onChange={e=>setPath(e.target.value)} placeholder="Absolute path on the Kingdom host"/></label>
   <p><a href={chosen.documentation} target="_blank" rel="noreferrer">Official {chosen.adapter} setup and CLI documentation</a></p>
   <p className="muted">Mode: {chosen.execution_mode}. This is a provider CLI permission mode, not an OS-level sandbox. Kingdom still applies its process.execute authorization and task receipts.</p>
   <button disabled={busy||!path.trim()}>Save {chosen.name}</button>
   <button type="button" disabled={busy} onClick={()=>setChosen(null)}>Cancel</button>
  </form>}
  {message&&<p role="status">{message}</p>}
 </section>
}
