import React,{useEffect,useState} from 'react'
import api from '../api'
import {setAccessCode} from '../session'

export default function StartupAccess(){
 const [available,setAvailable]=useState(false),[enabled,setEnabled]=useState(false),[saved,setSaved]=useState(false)
 const [current,setCurrent]=useState(''),[next,setNext]=useState(''),[confirm,setConfirm]=useState('')
 const [message,setMessage]=useState(''),[busy,setBusy]=useState(false)
 function apply(data){setEnabled(data.passcode_enabled===true);setSaved(data.passcode_saved===true||data.passcode_enabled===true)}
 useEffect(()=>{api.post('/auth/local/status').then(({data})=>{apply(data);setAvailable(true)}).catch(()=>{})},[])
 if(!available)return null
 async function save(action){
  if((action==='save'||action==='change')&&(next.length<6||next!==confirm)){setMessage('Use at least six characters and enter the same passcode twice.');return}
  setBusy(true);setMessage('')
  try{
   const {data}=action==='save'
    ? await api.put('/auth/local/passcode/save',{new_passcode:next})
    : await api.put('/auth/local/passcode',{enabled:action!=='disable',current_passcode:current,new_passcode:action==='change'?next:''})
   apply(data);setCurrent('');setNext('');setConfirm('')
   setMessage(action==='save'?'Passcode saved. Protection is still off. Kingdom opens normally until you turn it on.':action==='disable'?'Protection is off. Kingdom opens directly to your main panel.':'Protection is on. Kingdom will ask for your passcode when opening a new session.')
  }catch(error){setMessage(error.response?.data?.detail||'Could not save your setting. Try again.')}
  finally{setBusy(false)}
 }
 async function lock(){
  setBusy(true)
  try{await api.post('/auth/local/lock');setAccessCode('');window.location.reload()}
  catch{setMessage('Could not lock Kingdom. Try again.');setBusy(false)}
 }
 return <section className="panel" aria-label="Startup access"><h2>Opening Kingdom</h2>
  <p>Kingdom opens straight to your main panel by default. You never need to create a passcode to use it. Other devices still need a connection code.</p>
  <p><strong>{enabled?'Passcode is on':'Passcode is off'}</strong>{!enabled&&saved?' · Saved, not enabled':''}</p>
  {(!enabled||saved)&&<form onSubmit={e=>{e.preventDefault();save(enabled?'change':'save')}}>
   <div className="appearance-fields">
    {enabled&&<label>Current passcode<input type="password" autoComplete="current-password" value={current} onChange={e=>setCurrent(e.target.value)}/></label>}
    <label>{enabled?'New passcode':'Choose an optional passcode'}<input type="password" autoComplete="new-password" minLength={6} maxLength={128} value={next} onChange={e=>setNext(e.target.value)}/></label>
    <label>Confirm passcode<input type="password" autoComplete="new-password" maxLength={128} value={confirm} onChange={e=>setConfirm(e.target.value)}/></label>
   </div>
   <p className="muted">{enabled?'Changing your passcode keeps protection on.':'Saving a passcode does not turn on protection.'}</p>
   <button disabled={busy} type="submit">{enabled?'Change passcode':'Save passcode (keep protection off)'}</button>
  </form>}
  {!enabled&&<form onSubmit={e=>{e.preventDefault();save('enable')}}>
   {saved&&<label>Confirm saved passcode<input type="password" autoComplete="current-password" value={current} onChange={e=>setCurrent(e.target.value)}/></label>}
   <button disabled={busy||!saved||!current} type="submit">Turn on passcode</button>
   {!saved&&<p className="muted">Only save a passcode if you want to use this optional protection.</p>}
  </form>}
  {enabled&&<><button disabled={busy||!current} type="button" onClick={()=>save('disable')}>Turn off passcode</button><button disabled={busy} type="button" onClick={lock}>Lock now</button></>}
  {message&&<p role="status">{message}</p>}
 </section>
}
