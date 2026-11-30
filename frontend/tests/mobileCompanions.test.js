import {test,after} from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {createServer} from 'vite'

// Actual Nodes component and API helpers; only hook state and unrelated children
// are fixtures. All requests go to this disposable loopback server.
let records=[],requests=[],values=[],cursor=0,actionResponse=null,failRefresh=false
const fingerprint=Array(16).fill('A1').join(':')
const companion=(id,state,extra={})=>({id,role:'mobile_gateway',node_state:state,
 public_identity:{node_type:'mobile',display_name:'Test phone '+id,fingerprint},fingerprint,
 last_heartbeat:100,granted_capabilities:[],...extra})
const knight={id:'test-knight',role:'knight',node_state:'APPROVED',public_identity:{display_name:'Test computer'},fingerprint}
const fixture=http.createServer(async(request,response)=>{
 let raw='';for await(const chunk of request)raw+=chunk
 requests.push({method:request.method,path:request.url,body:raw?JSON.parse(raw):null})
 response.setHeader('Content-Type','application/json')
 if(request.method==='GET'&&request.url==='/nodes/identity')return response.end(JSON.stringify({display_name:'Test Kingdom',node_id:'test-kingdom',fingerprint}))
 if(request.method==='GET'&&request.url==='/nodes'){
  if(failRefresh){response.statusCode=503;return response.end(JSON.stringify({detail:'Records unavailable'}))}
  return response.end(JSON.stringify(records))
 }
 if(request.method==='GET'&&request.url==='/nodes/pending')return response.end(JSON.stringify(records.filter(n=>n.node_state==='PENDING_APPROVAL')))
 const action=request.url.match(/^\/mobile\/([^/]+)\/(approve|revoke)$/)
 if(request.method==='POST'&&action){
  if(actionResponse)return response.end(JSON.stringify(actionResponse))
  const node=records.find(item=>item.id===decodeURIComponent(action[1]))
  if(node&&(action[2]==='revoke'||node.node_state==='PENDING_APPROVAL')){
   node.node_state=action[2]==='approve'?'APPROVED':'REVOKED'
   return response.end(JSON.stringify({status:action[2]==='approve'?'approved':'revoked',device_id:node.id}))
  }
 }
 response.statusCode=404;response.end(JSON.stringify({detail:'Unexpected test request'}))
})
await new Promise(resolve=>fixture.listen(0,'127.0.0.1',resolve))
const originalWindow=globalThis.window,originalStorage=globalThis.localStorage,originalConfirm=globalThis.confirm
globalThis.window={location:{origin:`http://127.0.0.1:${fixture.address().port}`,protocol:'http:'}}
globalThis.localStorage={getItem:()=>null,setItem:()=>{}}
globalThis.confirm=()=>true
globalThis.__mobileCompanionFixture={React,
 useState(initial){const index=cursor++;if(!(index in values))values[index]=typeof initial==='function'?initial():initial;return [values[index],next=>{values[index]=typeof next==='function'?next(values[index]):next}]},
 data(path){return {data:path==='/tasks'?[]:null,error:''}}
}
const children=new Set(['../components/CommandGroups','../components/common/TaskResult','../components/KingdomPeers','../components/ComputerIdentity','../components/ComputerTopology','../components/KingdomUpdates','./ConnectDevice'])
const server=await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins:[{
 name:'mobile-companion-fixtures',enforce:'pre',
 transform(code,id){
  if(!id.replaceAll('\\','/').endsWith('/src/pages/Nodes.jsx'))return
  return code.replace(/from\s+(['"])([^'"]+)\1/g,(match,_quote,source)=>{
   const target=source==='react'?'react':source==='../hooks/useLiveData'?'data':children.has(source)?'empty':null
   return target?`from 'virtual:mobile-companions-${target}'`:match
  })
 },
 resolveId(source){if(source.startsWith('virtual:mobile-companions-'))return '\0'+source},
 load(id){
  if(id==='\0virtual:mobile-companions-react')return 'export default globalThis.__mobileCompanionFixture.React;export const useState=(initial)=>globalThis.__mobileCompanionFixture.useState(initial);export const useEffect=()=>{};'
  if(id==='\0virtual:mobile-companions-data')return 'export default path=>globalThis.__mobileCompanionFixture.data(path);'
  if(id==='\0virtual:mobile-companions-empty')return 'export default ()=>null;'
 }
}],server:{middlewareMode:true,hmr:false,watch:null},appType:'custom'})
after(async()=>{await server.close();await new Promise(resolve=>fixture.close(resolve));delete globalThis.__mobileCompanionFixture;for(const [name,value]of [['window',originalWindow],['localStorage',originalStorage],['confirm',originalConfirm]]){if(value===undefined)delete globalThis[name];else globalThis[name]=value}})
const apiModule=await server.ssrLoadModule('/src/api.js')
apiModule.default.defaults.baseURL=`http://127.0.0.1:${fixture.address().port}`
apiModule.default.defaults.timeout=3000
const {Nodes}=await server.ssrLoadModule('/src/pages/Nodes.jsx')
const render=()=>{cursor=0;return Nodes()}
function find(element,predicate){
 if(!element||typeof element!=='object')return
 if(predicate(element))return element
 if(typeof element.type==='function')return find(element.type(element.props),predicate)
 for(const child of React.Children.toArray(element.props?.children)){const match=find(child,predicate);if(match)return match}
}
const label=element=>React.Children.toArray(element.props.children).filter(item=>typeof item==='string'||typeof item==='number').join('')
async function load(items){values=[];requests=[];records=structuredClone(items);actionResponse=null;failRefresh=false;globalThis.confirm=()=>true;await find(render(),e=>e.type==='button'&&label(e)==='Refresh').props.onClick();return render()}

test('Computers separates authenticated mobile records from paired Knight computers',async()=>{
 const tree=await load([knight,companion('one','APPROVED')])
 const html=renderToStaticMarkup(tree)
 assert.match(html,/Paired Knights \(1\)/)
 assert.match(html,/Phone and browser companions/)
 assert.match(html,/Test phone one/)
 const mobileList=find(tree,e=>e.type==='section'&&e.props['aria-label']==='Phone and browser companions')
 assert.ok(renderToStaticMarkup(mobileList).includes(fingerprint),'actual mobile fingerprint format remains visible')
 assert.doesNotMatch(html,/MOBILE_GATEWAY/)
})
test('legacy companions remain visible without an invented identity or computer health',async()=>{
 const tree=await load([companion('legacy','DISCONNECTED',{public_identity:null,fingerprint:null})])
 const html=renderToStaticMarkup(tree)
 assert.match(html,/Paired Knights \(0\)/)
 assert.match(html,/legacy/)
 assert.match(html,/No verified fingerprint recorded/)
 assert.match(html,/Approval not reported separately/)
 assert.match(html,/Live phone session not verified/)
 assert.doesNotMatch(html,/Health:|Current task:|CPU/)
})
test('pending, approved, disconnected and revoked states keep scope and liveness distinct',async()=>{
 for(const [state,approval]of [['PENDING_APPROVAL','Awaiting owner approval'],['APPROVED','Owner approved'],['DISCONNECTED','Approval not reported separately'],['REVOKED','Revoked']]){
  const tree=await load([companion(state.toLowerCase(),state)])
  const list=find(tree,e=>e.type==='section'&&e.props['aria-label']==='Phone and browser companions')
  const html=renderToStaticMarkup(list)
  for(const text of [approval,state,'Live phone session not verified','No compute or owner access'])assert.ok(html.includes(text),`${state}: ${text}`)
  if(state==='DISCONNECTED')assert.doesNotMatch(html,/Owner approved/)
  if(state==='REVOKED')assert.equal(find(list,e=>e.type==='button'&&label(e)==='Revoke companion'),undefined)
 }
})
test('companion approval and revocation use only existing mobile endpoints',async()=>{
 let tree=await load([companion('pending','PENDING_APPROVAL')])
 const approve=find(tree,e=>e.type==='button'&&label(e)==='Approve companion')
 assert.ok(approve,'pending companion has a scoped approval control')
 await approve.props.onClick()
 assert.ok(requests.some(r=>r.method==='POST'&&r.path==='/mobile/pending/approve'))
 assert.ok(requests.filter(r=>r.method==='POST').every(r=>r.body===null),'no Knight grants or capability assignments are sent')
 assert.ok(requests.every(r=>!r.path.startsWith('/nodes/pending/')))
 tree=render()
 const revoke=find(tree,e=>e.type==='button'&&label(e)==='Revoke companion')
 assert.ok(revoke,'approved companion remains manageable')
 await revoke.props.onClick()
 assert.ok(requests.some(r=>r.method==='POST'&&r.path==='/mobile/pending/revoke'))
 assert.equal(records[0].node_state,'REVOKED')
 assert.match(renderToStaticMarkup(render()),/Revoked/)
})
test('a wrong-device action response cannot claim successful companion approval',async()=>{
 const tree=await load([companion('pending','PENDING_APPROVAL')])
 actionResponse={status:'approved',device_id:'another-device'}
 await find(tree,e=>e.type==='button'&&label(e)==='Approve companion').props.onClick()
 const html=renderToStaticMarkup(render())
 assert.match(html,/could not be confirmed/)
 assert.doesNotMatch(html,/Companion approval recorded/)
 assert.equal(records[0].node_state,'PENDING_APPROVAL')
})
test('failed refresh preserves uncertainty and disables companion changes',async()=>{
 await load([companion('pending','PENDING_APPROVAL')])
 failRefresh=true
 await find(render(),e=>e.type==='button'&&label(e)==='Refresh').props.onClick()
 const tree=render(),approve=find(tree,e=>e.type==='button'&&label(e)==='Approve companion')
 assert.equal(approve.props.disabled,true)
 assert.match(renderToStaticMarkup(tree),/Actions are disabled until a successful refresh/)
})
test('cancelling the revocation confirmation sends no operation',async()=>{
 const tree=await load([companion('approved','APPROVED')])
 globalThis.confirm=()=>false
 await find(tree,e=>e.type==='button'&&label(e)==='Revoke companion').props.onClick()
 assert.equal(requests.filter(r=>r.method==='POST').length,0)
 assert.equal(records[0].node_state,'APPROVED')
})
