import {test,after} from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import axios from 'axios'
import {createServer} from 'vite'
import {RETRY_STORAGE_KEY} from '../src/common/retryableSubmission.js'

const context='__kingdomConversationValidationFixture'
const prefix='\0conversation-validation:'
const originalLocalStorage=globalThis.localStorage
const originalWindow=globalThis.window
const sessionValues=new Map()
const localValues=new Map([['kingdom-conversation-scope','conversation-fixture'],['kingdom-conversation-project','projects/default']])
const sessionStorage={
 getItem(key){return sessionValues.has(key)?sessionValues.get(key):null},
 setItem(key,value){sessionValues.set(key,String(value))},
 removeItem(key){sessionValues.delete(key)}
}
globalThis.localStorage={
 getItem(key){return localValues.has(key)?localValues.get(key):null},
 setItem(key,value){localValues.set(key,String(value))}
}
globalThis.window={sessionStorage}
let values=[],cursor=0,refs=[],refCursor=0,detail,mode='validation',failFirstAfterCommit=false,failed=false,received
const requestCalls=[],accepted=new Map()
let backgroundCalls=0
const fixture=http.createServer(async(request,response)=>{
 let body=''
 for await(const chunk of request)body+=chunk
 const parsed=body?JSON.parse(body):{}
 received={path:request.url,body:parsed}
 if(request.url==='/requests'){
  requestCalls.push(received)
  if(mode==='retry'){
   const key=parsed.idempotency_key
   if(!accepted.has(key))accepted.set(key,{id:'request-retry',route:'agent',status:'queued'})
   if(failFirstAfterCommit&&!failed){failed=true;response.destroy();return}
   response.writeHead(201,{'Content-Type':'application/json'})
   response.end(JSON.stringify(accepted.get(key)))
   return
  }
  response.writeHead(422,{'Content-Type':'application/json'})
  response.end(JSON.stringify({detail}))
  return
 }
 if(request.url==='/requests/request-retry/background'){
  backgroundCalls++
  response.writeHead(202,{'Content-Type':'application/json'})
  response.end(JSON.stringify({started:true}))
  return
 }
 response.writeHead(404,{'Content-Type':'application/json'})
 response.end('{}')
})
await new Promise(resolve=>fixture.listen(0,'127.0.0.1',resolve))
globalThis[context]={
 React,
 api:axios.create({baseURL:'http://127.0.0.1:'+fixture.address().port,timeout:3000}),
 useState(initial){
  const i=cursor++
  if(!(i in values))values[i]=typeof initial==='function'?initial():initial
  return [values[i],next=>{values[i]=typeof next==='function'?next(values[i]):next}]
 },
 useRef(initial){
  const i=refCursor++
  if(!(i in refs))refs[i]={current:initial}
  return refs[i]
 },
 data(url){return {data:url.startsWith('/requests?')?[]:url==='/workspace/model-profiles'?{profiles:[]}:null,error:'',refresh:async()=>{}}}
}
const server=await createServer({
 root:fileURLToPath(new URL('..',import.meta.url)),
 plugins:[{
  name:'conversation-validation-fixtures',
  enforce:'pre',
  transform(code,id){
   const normalized=id.replaceAll('\\','/').split('?')[0]
   if(normalized.endsWith('/src/components/UnifiedConversation.jsx')){
    let transformed=code
    const mappings=[['react','react'],['../api','api'],['../hooks/useLiveData','data'],
      ['./ConversationVoice','empty'],['./AgentActivity','empty'],['./RequestShortcuts','empty'],['./ScreenRegion','empty']]
    for(const [source,target] of mappings)transformed=transformed.replace("from '"+source+"'","from 'virtual:conversation-validation-"+target+"'")
    return transformed
   }
   if(normalized.endsWith('/src/hooks/useRetryableSubmission.js')){
    return code.replace("from 'react'","from 'virtual:conversation-validation-react'")
                .replace("from '../api'","from 'virtual:conversation-validation-api'")
   }
  },
  resolveId(source){if(source.startsWith('virtual:conversation-validation-'))return prefix+source.slice('virtual:conversation-validation-'.length)},
  load(id){
   if(id===prefix+'react')return "export default globalThis."+context+".React; export const useState=(initial)=>globalThis."+context+".useState(initial); export const useEffect=()=>{}; export const useRef=(initial)=>globalThis."+context+".useRef(initial);"
   if(id===prefix+'api')return "export default globalThis."+context+".api;"
   if(id===prefix+'data')return "export default (url)=>globalThis."+context+".data(url);"
   if(id===prefix+'empty')return 'export default ()=>null;'
  }
 }],
 server:{middlewareMode:true,hmr:false,watch:null},
 appType:'custom'
})
after(async()=>{
 await server.close()
 await new Promise(resolve=>fixture.close(resolve))
 delete globalThis[context]
 if(originalLocalStorage===undefined)delete globalThis.localStorage;else globalThis.localStorage=originalLocalStorage
 if(originalWindow===undefined)delete globalThis.window;else globalThis.window=originalWindow
})
const {default:Conversation}=await server.ssrLoadModule('/src/components/UnifiedConversation.jsx')
function find(element,predicate){
 if(!element||typeof element!=='object')return
 if(predicate(element))return element
 for(const child of React.Children.toArray(element.props?.children)){const match=find(child,predicate);if(match)return match}
}
function resetHookState(){values=[];cursor=0;refs=[];refCursor=0}
function render(){cursor=0;refCursor=0;return Conversation({})}
function setPrompt(tree,value){
 find(tree,e=>e.type==='textarea'&&e.props.maxLength===24000).props.onChange({target:{value}})
 return render()
}
async function submit(tree){
 await find(tree,e=>e.type==='form'&&typeof e.props.onSubmit==='function').props.onSubmit({preventDefault(){}})
}
async function submitWith(responseDetail){
 resetHookState()
 sessionValues.clear()
 detail=responseDetail;mode='validation';failFirstAfterCommit=false;failed=false;received=null;requestCalls.length=0
 let tree=render()
 find(tree,e=>e.type==='input'&&e.props.value==='projects/default').props.onChange({target:{value:'x'.repeat(201)}})
 tree=render()
 tree=setPrompt(tree,'What time is it?')
 await submit(tree)
 assert.equal(received.path,'/requests')
 assert.equal(received.body.project_scope.length,201)
 return renderToStaticMarkup(render())
}
test('conversation renders HTTP validation details as text without exposing rejected input',async()=>{
 const markup=await submitWith([{type:'string_too_long',loc:['body','project_scope'],msg:'String should have at most 200 characters',input:'private-input-never-display',ctx:{max_length:200}}])
 assert.match(markup,/<p role="alert">String should have at most 200 characters<\/p>/)
 assert.doesNotMatch(markup,/private-input-never-display|string_too_long/)
 assert.match(markup,/What time is it\?/)
})
test('conversation preserves ordinary string errors and escapes their text',async()=>{
 const markup=await submitWith('Workspace <unavailable>')
 assert.match(markup,/<p role="alert">Workspace &lt;unavailable&gt;<\/p>/)
})
test('malformed error detail does not crash the conversation or expose its body',async()=>{
 const markup=await submitWith({input:'private-input-never-display',unrecognized:'structure'})
 assert.match(markup,/role="alert"/)
 assert.doesNotMatch(markup,/private-input-never-display|unrecognized/)
})
test('conversation reuses its durable request key after an accepted response is lost and the component remounts',async()=>{
 resetHookState()
 sessionValues.clear()
 mode='retry';failFirstAfterCommit=true;failed=false;received=null
 requestCalls.length=0;accepted.clear();backgroundCalls=0
 let tree=render()
 tree=setPrompt(tree,'Continue the approved objective without duplicating it')
 await submit(tree)
 assert.equal(requestCalls.length,1)
 const firstKey=requestCalls[0].body.idempotency_key
 assert.match(firstKey,/^[A-Za-z0-9_.:-]{1,100}$/)
 const stored=sessionStorage.getItem(RETRY_STORAGE_KEY)
 assert.ok(stored)
 assert.doesNotMatch(stored,/Continue the approved objective/)
 resetHookState()
 tree=render()
 tree=setPrompt(tree,'Continue the approved objective without duplicating it')
 await submit(tree)
 assert.equal(requestCalls.length,2)
 assert.equal(requestCalls[1].body.idempotency_key,firstKey)
 assert.equal(requestCalls[1].body.session_scope,requestCalls[0].body.session_scope)
 assert.equal(accepted.size,1)
 assert.equal(backgroundCalls,1)
 assert.equal(sessionStorage.getItem(RETRY_STORAGE_KEY),null)
})
