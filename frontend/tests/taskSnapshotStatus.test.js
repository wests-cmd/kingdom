import test from 'node:test'
import assert from 'node:assert/strict'
import {getTaskSnapshotStatus} from '../src/components/TaskSnapshotStatusModel.js'

const time = new Date('2026-12-26T16:00:00.000Z')

test('initial loading is distinct from a confirmed empty snapshot', () => {
  const loading = getTaskSnapshotStatus({data:null,error:'',updated:null})
  const empty = getTaskSnapshotStatus({data:[],error:'',updated:time})
  assert.equal(loading.role, 'status')
  assert.equal(loading.ariaLive, 'polite')
  assert.match(loading.text, /Loading task records/)
  assert.match(empty.text, /Task records updated/)
})

test('initial failure does not imply an empty task list', () => {
  const status = getTaskSnapshotStatus({data:null,error:'Check the Kingdom connection.',updated:null})
  assert.equal(status.role, 'alert')
  assert.match(status.text, /Task records are unavailable/)
  assert.doesNotMatch(status.text, /No tasks submitted/)
})

test('refresh failure labels retained data as a possibly stale snapshot', () => {
  const status = getTaskSnapshotStatus({data:[{id:'task-1'}],error:'Could not refresh.',updated:time})
  assert.equal(status.role, 'status')
  assert.equal(status.ariaLive, 'polite')
  assert.match(status.text, /last saved task snapshot/)
  assert.match(status.text, /may be out of date/)
  assert.match(status.text, /Could not refresh/)
})

test('missing or invalid update time remains explicit', () => {
  assert.match(getTaskSnapshotStatus({data:[],error:'',updated:null}).text, /Time unavailable/)
  assert.match(getTaskSnapshotStatus({data:[],error:'offline',updated:new Date(NaN)}).text, /Time unavailable/)
})

test('malformed successful responses are unavailable, not reported as empty lists', () => {
  const status = getTaskSnapshotStatus({data:{tasks:[]},error:'',updated:time})
  assert.equal(status.role, 'alert')
  assert.match(status.text, /response did not contain a valid task list/)
  assert.doesNotMatch(status.text, /Task records updated/)
})
