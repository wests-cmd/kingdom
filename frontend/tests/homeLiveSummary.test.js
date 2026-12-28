import {test} from 'node:test'
import assert from 'node:assert/strict'
import {
  getSnapshotFreshness,
  deviceSnapshotSummary,
  agentSnapshotSummary,
  approvalSnapshotSummary
} from '../src/components/common/homeLiveSummary.js'

const updated = new Date('2026-12-27T08:00:00.000Z')

test('a first-load failure is unavailable, not an empty snapshot',()=>{
  const loading=getSnapshotFreshness({hasSnapshot:false,hasResponse:false,error:'',updated:null,sourceLabel:'device'})
  const unavailable=getSnapshotFreshness({hasSnapshot:false,hasResponse:false,error:'Connection failed',updated:null,sourceLabel:'device'})
  assert.equal(loading.state,'loading')
  assert.equal(unavailable.state,'unavailable')
  assert.match(unavailable.detail,/no successful snapshot/)
})

test('an empty device list is a valid zero-record snapshot',()=>{
  const summary=deviceSnapshotSummary([], '', updated)
  assert.equal(summary.state,'fresh')
  assert.equal(summary.total,0)
  assert.equal(summary.connected,0)
  assert.match(summary.breakdown,/No remote device records/)
  assert.match(summary.detail,/Last successful device refresh/)
})

test('device counts use explicit node states and do not infer connectivity',()=>{
  const summary=deviceSnapshotSummary([
    {is_local:false,node_state:'CONNECTED'},
    {is_local:false,node_state:'APPROVED'},
    {is_local:false,node_state:'PENDING_APPROVAL'},
    {is_local:false,node_state:'DISCONNECTED'},
    {is_local:false,node_state:'RECONNECTING'},
    {is_local:false,node_state:'REVOKED'},
    {is_local:false,status:'idle'},
    {is_local:true,node_state:'CONNECTED'}
  ],'',updated)
  assert.equal(summary.total,7)
  assert.equal(summary.connected,1)
  assert.equal(summary.approved,1)
  assert.equal(summary.pendingApproval,1)
  assert.equal(summary.disconnected,1)
  assert.equal(summary.reconnecting,1)
  assert.equal(summary.other,2)
})

test('device refresh failure preserves the last records but marks them stale',()=>{
  const summary=deviceSnapshotSummary([{is_local:false,node_state:'CONNECTED'}],'Could not refresh',updated)
  assert.equal(summary.state,'stale')
  assert.equal(summary.stale,true)
  assert.equal(summary.total,1)
  assert.equal(summary.connected,1)
  assert.match(summary.detail,/may be out of date/)
  assert.doesNotMatch(summary.detail,/Last successful device refresh:/)
})

test('agent summaries accept the existing knights response shape',()=>{
  const summary=agentSnapshotSummary({knights:[
    {status:'ready'},
    {status:'working'},
    {status:'offline'},
    {status:'unknown'},
    {status:'future-state'}
  ],active_knights:1},'',updated)
  assert.equal(summary.total,5)
  assert.equal(summary.ready,1)
  assert.equal(summary.working,1)
  assert.equal(summary.offline,1)
  assert.equal(summary.unknown,2)
})

test('agent summaries distinguish an empty roster from an unavailable response',()=>{
  assert.equal(agentSnapshotSummary({knights:[]},'',updated).total,0)
  assert.equal(agentSnapshotSummary(null,'Connection failed',null).state,'unavailable')
  assert.equal(agentSnapshotSummary({unexpected:[]},'',null).state,'unavailable')
})

test('an approval count of zero is explicit and not inferred from missing data',()=>{
  const empty=approvalSnapshotSummary({pending_approvals_count:0},'',updated)
  const unavailable=approvalSnapshotSummary({enabled:true},'Could not refresh',null)
  assert.equal(empty.state,'fresh')
  assert.equal(empty.pendingCount,0)
  assert.match(empty.detail,/No approvals are waiting/)
  assert.equal(unavailable.state,'unavailable')
  assert.equal(unavailable.pendingCount,null)
})

test('approval snapshots are visibly stale after refresh failure',()=>{
  const summary=approvalSnapshotSummary({pending_approvals_count:3},'Refresh failed',updated)
  assert.equal(summary.pendingCount,3)
  assert.equal(summary.state,'stale')
  assert.equal(summary.stale,true)
  assert.match(summary.detail,/may be out of date/)
})

test('a missing successful-refresh timestamp is never invented',()=>{
  const summary=deviceSnapshotSummary([{node_state:'CONNECTED'}],'',null)
  assert.equal(summary.state,'fresh')
  assert.equal(summary.updatedAt,'Time not recorded')
  assert.match(summary.detail,/Time not recorded/)
})
