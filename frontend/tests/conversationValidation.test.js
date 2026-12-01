import {test,after} from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import axios from 'axios'
import {createServer} from 'vite'

// Exercise the real submit handler and rendered alert with a loopback HTTP 422.
// Hook state and unrelated polling children are fixtures; no installed browser,
// production service, model inference or external request is involved.
const context='__kingdomConversationValidationFixture'
const prefix='\\0conversation-validation:'
const originalStorage=globalThis.localStorage
globalThis.localStorage={getItem:()=>null,setItem:()=>{}}
let values=[],cursor=0,detail,received
const fixture=http.createServer(async(request,response)=>{
 let body='';for await(const chunk of request)body+=chunk
 received={path:request.url,body:JSON.parse(body)}
 response.writeHead(422,{'Content-Type':'application/json'})
 response.end(JSON.stringify({detail}))
})
await new Promise(resolve=>fixture.listen(0,'127.0.0.1',resolve))
globalThis[context]={React,api:axios.create({baseURL:`http://127.0.0.1:${fixture.address().port}`,timeout:3000}),
 useState(initial){const i=cursor++;if(!(i in values))values[i]=typeof initial==='function'?initial():initial;return [values[i],next=>{values[i]=typeof next==='function'?next(values[i]):next}]},
 data(url){return {data:url.startsWith('/requests?')?[]:url==='/workspace/model-profiles'?{profiles:[]}:null,error:'',refresh:async()=>{}}}
}
const childImports=new Set(['./ConversationVoice','./AgentActivity','./RequestShortcuts','./ScreenRegion'])
const server=await createServer({root:fileURLToPath(new URL('..',import.meta.url)),plugins:[{
 name:'conversation-validation-fixtures',enforce:'pre',
 transform(code,id){
  if(!id.replaceAll('\\\\','/').endsWith('/src/components/UnifiedConversation.jsx'))return
  return code.replace(/from\\s+(['"])([^'"]+)\\1/g,(match,_quote,source)=>{
   const target=source==='react'?'react':source==='../api'?'api':source==='../hooks/useLiveData'?'data':source==='../hooks/useRetryableSubmission'?'retryable':childImports.has(source)?'empty':null
   return target?`from 'virtual:conversation-validation-${target}'`:match
  })
 },
 resolveId(source){if(source.startsWith('virtual:conversation-validation-'))return prefix+source.slice('virtual:conversation-validation-'.length)},
 load(id){
  if(id===prefix+'react')return `export default globalThis.${context}.React; export const useState=(initial)=>globalThis.${context}.useState(initial); export const useEffect=()=>{};`
  if(id===prefix+'api')return `export default globalThis.${context}.api;`
  if(id===prefix+'data')return `export default (url)=>globalThis.${context}.data(url);`
  // This suite calls the component function directly with fixture hooks. The
  // retry hook has its own tests; isolate it here instead of invoking React useRef
  // without a renderer/dispatcher.
  if(id===prefix+'retryable')return `export default ()=> (path,body)=>globalThis.${context}.api.post(path,body);`
  // This suite calls the component function directly with fixture hooks. The
  // retry hook has its own tests; isolate it here instead of invoking React useRef
  // without a renderer/dispatcher.
  if(id===prefix+'retryable')return `export default ()=> (path,body)=>globalThis.${context}.api.post(path,body);`
  if(id===prefix+'empty')return 'export default ()=>null;'
 }
}],server:{middlewareMode:true,hmr:false,watch:null},appType:'custom'})
after(async()=>{await server.close();await new Promise(resolve=>fixture.close(resolve));delete globalThis[context];if(originalStorage===undefined)delete globalThis.localStorage;else globalThis.localStorage=originalStorage})
const {default:Conversation}=await server.ssrLoadModule('/src/components/UnifiedConversation.jsx')
function find(element,predicate){
 if(!element||typeof element!=='object')return
 if(predicate(element))return element
 for(const child of React.Children.toArray(element.props?.children)){const match=find(child,predicate);if(match)return match}
}
async function submitWith(responseDetail){
 values=[];cursor=0;detail=responseDetail;received=null
 const render=()=>{cursor=0;return Conversation({})}
 let tree=render()
 find(tree,e=>e.type==='input'&&e.props.value==='projects/default').props.onChange({target:{value:'x'.repeat(201)}})
 tree=render()
 find(tree,e=>e.type==='textarea'&&e.props.maxLength===24000).props.onChange({target:{value:'What time is it?'}})
 tree=render()
 await find(tree,e=>e.type==='form'&&typeof e.props.onSubmit==='function').props.onSubmit({preventDefault(){}})
 assert.equal(received.path,'/requests')
 assert.equal(received.body.project_scope.length,201)
 return renderToStaticMarkup(render())
}
test('conversation renders HTTP validation details as text without exposing rejected input',async()=>{
 const markup=await submitWith([{type:'string_too_long',loc:['body','project_scope'],msg:'String should have at most 200 characters',input:'private-input-never-display',ctx:{max_length:200}}])
 assert.match(markup,/<p role="alert">String should have at most 200 characters<\\/p>/)
 assert.doesNotMatch(markup,/private-input-never-display|string_too_long/)
 assert.match(markup,/What time is it\\?/)
})
test('conversation preserves ordinary string errors and escapes their text',async()=>{
 const markup=await submitWith('Workspace <unavailable>')
 assert.match(markup,/<p role="alert">Workspace &lt;unavailable&gt;<\\/p>/)
})
test('malformed error detail does not crash the conversation or expose its body',async()=>{
 const markup=await submitWith({input:'private-input-never-display',unrecognized:'structure'})
 assert.match(markup,/role="alert"/)
 assert.doesNotMatch(markup,/private-input-never-display|unrecognized/)
})
