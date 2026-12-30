import test from 'node:test'
import assert from 'node:assert/strict'
import {OFFLINE_TEXT_ANALYSIS_TOOL, offlineTextAnalysisPayload} from '../src/components/common/commandCenter.js'

test('creates a durable native text-analysis task without selecting a model', () => {
  const payload = offlineTextAnalysisPayload('  local notes\nsecond line  ')
  assert.equal(payload.prompt, '  local notes\nsecond line  ')
  assert.deepEqual(payload.metadata, {type: 'user_task', tool: OFFLINE_TEXT_ANALYSIS_TOOL})
  assert.equal('model_profile' in payload.metadata, false)
})

test('rejects empty input before any task is submitted', () => {
  assert.throws(() => offlineTextAnalysisPayload('  \n  '), /Enter some text/)
})

test('rejects text beyond the native analyzer byte limit', () => {
  assert.throws(() => offlineTextAnalysisPayload('é'.repeat(1_100_000)), /2 MB/)
})
