import test from 'node:test'
import assert from 'node:assert/strict'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import DeviceSnapshotStatus from '../src/components/DeviceSnapshotStatus.jsx'

const updated = new Date('2026-12-27T08:00:00.000Z')
const render = props => renderToStaticMarkup(React.createElement(DeviceSnapshotStatus, props))

test('initial device loading is announced', () => {
  assert.match(render({hasSnapshot:false,loading:true,error:'',updated:null}), /role="status"[^>]*>Loading device records/)
})

test('initial failure is not presented as an empty device list', () => {
  const output = render({hasSnapshot:false,loading:false,error:'Check the Kingdom connection.',updated:null})
  assert.match(output, /role="alert"/)
  assert.match(output, /Device records are unavailable/)
  assert.doesNotMatch(output, /No paired/)
})

test('refresh failure identifies retained records as stale', () => {
  const output = render({hasSnapshot:true,loading:false,error:'Could not refresh device records.',updated})
  assert.match(output, /last successful device snapshot/)
  assert.match(output, /may be out of date/)
  assert.match(output, /Could not refresh device records/)
})

test('successful refresh reports its client-observed time', () => {
  const output = render({hasSnapshot:true,loading:false,error:'',updated})
  assert.match(output, /Device records updated/)
  assert.doesNotMatch(output, /out of date/)
})

test('missing or invalid refresh time is explicit', () => {
  assert.match(render({hasSnapshot:true,loading:false,error:'offline',updated:null}), /Time unavailable/)
  assert.match(render({hasSnapshot:true,loading:false,error:'offline',updated:new Date(NaN)}), /Time unavailable/)
})
