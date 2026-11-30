import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createHash} from 'node:crypto'
import {deviceLabel,capabilityLabel,fingerprintLabel,nodeStateLabel,workerLabel,apprenticeLabel} from '../src/components/common/presentation.js'

test('untrusted worker source and internal records are never ordinary labels',()=>{
 for(const value of ['def execute(): return secret','import os','{"token":"secret"}','<script>alert(1)</script>',{code:'source'},null]) {
  assert.equal(deviceLabel(value),'Registered device')
  assert.equal(workerLabel(value),'Registered worker')
  assert.equal(capabilityLabel(value),'Unsupported capability metadata')
  assert.equal(nodeStateLabel(value),'Unknown')
 }
 assert.equal(deviceLabel('Research PC'),'Research PC')
 assert.equal(capabilityLabel('memory.read'),'memory read')
 assert.equal(fingerprintLabel('a'.repeat(64)),'a'.repeat(64))
 assert.equal(fingerprintLabel('private-key'),'No verified fingerprint recorded')
})

test('public Apprentice labels preserve legacy routing IDs without calling agents computers',()=>{
 assert.equal(apprenticeLabel({id:'knight-coder'}),'Apprentices-coder')
 assert.equal(apprenticeLabel({id:'KG-peer/knight-researcher'}),'Apprentices-researcher')
 assert.equal(apprenticeLabel({public_id:'Apprentices-planner'}),'Apprentices-planner')
 assert.equal(apprenticeLabel({role:'memory'}),'Apprentices-memory')
 assert.equal(apprenticeLabel({id:'<script>bad</script>'}),'Registered Apprentice')
 assert.equal(apprenticeLabel(null),'Registered Apprentice')
})

test('recorded identity fingerprints retain the existing backend colon format',()=>{
 // backend/cluster/identity.py::compute_fingerprint displays the first16 SHA256
 // digest bytes as colon-separated pairs. This does not grant or verify trust.
 const digest=createHash('sha256').update(Buffer.alloc(32,1)).digest('hex').toUpperCase()
 const recorded=digest.slice(0,32).match(/../g).join(':')
 assert.equal(fingerprintLabel(recorded),recorded)
 assert.equal(fingerprintLabel(digest),digest)
 for(const invalid of [recorded+':AA',recorded.slice(3),recorded+'<script>',{fingerprint:recorded}])assert.equal(fingerprintLabel(invalid),'No verified fingerprint recorded')
})
