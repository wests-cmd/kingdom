import test from 'node:test'
import assert from 'node:assert/strict'
import {getDeviceSnapshotStatus} from '../src/components/DeviceSnapshotStatusModel.js'

const updated = new Date('2026-12-27T08:00:00.000Z')

test('initial device loading is announced', () => {
  const status = getDeviceSnapshotStatus({hasSnapshot:false,loading:true,error:'',updated:null})
  assert.equal(status.role, 'status')
  assert.equal(status.ariaLive, 'polite')
  assert.match(status.text, /Loading device records/)
})

test('initial failure is not presented as an empty device list', () => {
  const status = getDeviceSnapshotStatus({hasSnapshot:false,loading:false,error:'Check the Kingdom connection.',updated:null})
  assert.equal(status.role, 'alert')
  assert.match(status.text, /Device records are unavailable/)
  assert.doesNotMatch(status.text, /No paired/)
})

test('refresh failure identifies retained records as stale', () => {
  const status = getDeviceSnapshotStatus({hasSnapshot:true,loading:false,error:'Could not refresh device records.',updated})
  assert.equal(status.role, 'status')
  assert.equal(status.ariaLive, 'polite')
  assert.match(status.text, /last successful device snapshot/)
  assert.match(status.text, /may be out of date/)
  assert.match(status.text, /Could not refresh device records/)
})

test('stale warning remains visible during an in-progress refresh', () => {
  const status = getDeviceSnapshotStatus({hasSnapshot:true,loading:true,error:'Previous refresh failed.',updated})
  assert.match(status.text, /may be out of date/)
  assert.match(status.text, /Previous refresh failed/)
})

test('successful refresh reports its client-observed time', () => {
  const status = getDeviceSnapshotStatus({hasSnapshot:true,loading:false,error:'',updated})
  assert.match(status.text, /Device records updated/)
  assert.doesNotMatch(status.text, /out of date/)
})

test('missing or invalid refresh time is explicit', () => {
  assert.match(getDeviceSnapshotStatus({hasSnapshot:true,loading:false,error:'offline',updated:null}).text, /Time unavailable/)
  assert.match(getDeviceSnapshotStatus({hasSnapshot:true,loading:false,error:'offline',updated:new Date(NaN)}).text, /Time unavailable/)
})
