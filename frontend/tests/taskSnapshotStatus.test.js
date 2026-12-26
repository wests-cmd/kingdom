import test from 'node:test'
import assert from 'node:assert/strict'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import TaskSnapshotStatus from '../src/components/TaskSnapshotStatus.jsx'

const time = new Date('2026-12-26T16:00:00.000Z')
const html = props => renderToStaticMarkup(React.createElement(TaskSnapshotStatus, props))

test('initial loading is distinct from a confirmed empty snapshot', () => {
  assert.match(html({data:null,error:'',updated:null}), /role="status"[^>]*>Loading task records/)
  assert.match(html({data:[],error:'',updated:time}), /Task records updated/)
})

test('initial failure does not imply an empty task list', () => {
  const output = html({data:null,error:'Check the Kingdom connection.',updated:null})
  assert.match(output, /role="alert"/)
  assert.match(output, /Task records are unavailable/)
  assert.doesNotMatch(output, /No tasks submitted/)
})

test('refresh failure labels retained data as a possibly stale snapshot', () => {
  const output = html({data:[{id:'task-1'}],error:'Could not refresh.',updated:time})
  assert.match(output, /last saved task snapshot/)
  assert.match(output, /may be out of date/)
  assert.match(output, /Could not refresh/)
})

test('missing or invalid update time remains explicit', () => {
  assert.match(html({data:[],error:'',updated:null}), /Time unavailable/)
  assert.match(html({data:[],error:'offline',updated:new Date(NaN)}), /Time unavailable/)
})
