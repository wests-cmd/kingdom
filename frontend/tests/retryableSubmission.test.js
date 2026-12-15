import test from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import {
  createRetryableSubmission,
  RETRY_STORAGE_KEY,
} from '../src/common/retryableSubmission.js'

function memoryStorage() {
  const values = new Map()
  return {
    getItem(key) { return values.has(key) ? values.get(key) : null },
    setItem(key, value) { values.set(key, String(value)) },
    removeItem(key) { values.delete(key) },
  }
}

const hash = async value => createHash('sha256').update(value).digest('hex')

function dependencies(storage, post) {
  let next = 0
  return {
    storage,
    post,
    hash,
    randomUUID: () => `retry-${++next}`,
    now: () => 1700000000000,
  }
}

test('an ambiguous task response reuses the opaque key after a component remount', async () => {
  const storage = memoryStorage()
  const calls = []
  let first = true
  const post = async (path, body) => {
    calls.push({ path, body })
    if (first) {
      first = false
      throw new Error('socket closed after server commit')
    }
    return { data: { id: 'task-retained' } }
  }
  const deps = dependencies(storage, post)
  const body = { prompt: 'private test prompt', metadata: { tool: 'text.analyze@1.0.0' } }

  const firstMount = createRetryableSubmission(deps)
  await assert.rejects(firstMount('/tasks', body), /socket closed/)
  const saved = storage.getItem(RETRY_STORAGE_KEY)
  assert.ok(saved)
  assert.doesNotMatch(saved, /private test prompt/)

  const afterReload = createRetryableSubmission(deps)
  const response = await afterReload('/tasks', body)
  assert.equal(response.data.id, 'task-retained')
  assert.equal(calls[0].body.idempotency_key, calls[1].body.idempotency_key)
  assert.equal(storage.getItem(RETRY_STORAGE_KEY), null)

  // A later deliberate submission after the receipt gets a fresh operation key.
  await createRetryableSubmission(deps)('/tasks', body)
  assert.notEqual(calls[1].body.idempotency_key, calls[2].body.idempotency_key)
})

test('different intents and routes keep separate retry identities across remounts', async () => {
  const storage = memoryStorage()
  const calls = []
  const post = async (path, body) => {
    calls.push({ path, key: body.idempotency_key })
    throw new Error('offline')
  }
  const deps = dependencies(storage, post)
  const submit = createRetryableSubmission(deps)

  await assert.rejects(submit('/tasks', { prompt: 'first' }), /offline/)
  await assert.rejects(submit('/tasks', { prompt: 'second' }), /offline/)
  await assert.rejects(submit('/harnesses/python/jobs', { prompt: 'first' }), /offline/)

  const afterReload = createRetryableSubmission(deps)
  await assert.rejects(afterReload('/tasks', { prompt: 'first' }), /offline/)
  assert.equal(calls[0].key, calls[3].key)
  assert.notEqual(calls[0].key, calls[1].key)
  assert.notEqual(calls[0].key, calls[2].key)
})

test('corrupt retry storage fails closed before sending a task', async () => {
  const storage = memoryStorage()
  storage.setItem(RETRY_STORAGE_KEY, '{')
  let calls = 0
  const submit = createRetryableSubmission(dependencies(storage, async () => { calls += 1 }))
  await assert.rejects(submit('/tasks', { prompt: 'do not duplicate' }), /unreadable/)
  assert.equal(calls, 0)
})

test('storage write failure fails closed before sending a task', async () => {
  const storage = {
    getItem: () => null,
    setItem: () => { throw new Error('quota exceeded') },
    removeItem: () => {},
  }
  let calls = 0
  const submit = createRetryableSubmission(dependencies(storage, async () => { calls += 1 }))
  await assert.rejects(submit('/tasks', { prompt: 'do not duplicate' }), /Could not persist/)
  assert.equal(calls, 0)
})

test('concurrent same-intent submissions share one in-flight request', async () => {
  const storage = memoryStorage()
  const calls = []
  const post = async (path, body) => {
    calls.push({ path, key: body.idempotency_key })
    await new Promise(resolve => setTimeout(resolve, 10))
    return { data: { id: 'one-task' } }
  }
  const deps = dependencies(storage, post)
  const firstComponent = createRetryableSubmission(deps)
  const secondComponent = createRetryableSubmission(deps)

  const [first, second] = await Promise.all([
    firstComponent('/tasks', { prompt: 'same operation' }),
    secondComponent('/tasks', { prompt: 'same operation' }),
  ])
  assert.equal(calls.length, 1)
  assert.equal(first.data.id, second.data.id)
  assert.equal(storage.getItem(RETRY_STORAGE_KEY), null)
})


test('reordered nested JSON keys reuse the same retry identity after remount', async () => {
  const storage = memoryStorage()
  const calls = []
  let first = true
  const post = async (path, body) => {
    calls.push({ path, body })
    if (first) {
      first = false
      throw new Error('response lost')
    }
    return { data: { id: 'task-retained' } }
  }
  const deps = dependencies(storage, post)
  const original = { prompt: 'same intent', metadata: { tool: 'text.analyze@1.0.0', options: { z: 2, a: 1 } } }
  const reordered = { metadata: { options: { a: 1, z: 2 }, tool: 'text.analyze@1.0.0' }, prompt: 'same intent' }

  await assert.rejects(createRetryableSubmission(deps)('/tasks', original), /response lost/)
  await createRetryableSubmission(deps)('/tasks', reordered)
  assert.equal(calls[0].body.idempotency_key, calls[1].body.idempotency_key)
})

test('request body is the exact snapshot used to create the retry fingerprint', async () => {
  const storage = memoryStorage()
  const calls = []
  const post = async (path, body) => {
    calls.push({ path, body })
    return { data: { id: 'task-snapshot' } }
  }
  let releaseHash
  const hashGate = new Promise(resolve => { releaseHash = resolve })
  const deps = dependencies(storage, post)
  deps.hash = async value => {
    await hashGate
    return hash(value)
  }
  const body = { prompt: 'before digest' }
  const pending = createRetryableSubmission(deps)('/tasks', body)
  body.prompt = 'mutated during digest'
  releaseHash()
  await pending
  assert.equal(calls[0].body.prompt, 'before digest')
})

test('a response without a durable task receipt keeps the retry key for recovery', async () => {
  const storage = memoryStorage()
  const calls = []
  const post = async (path, body) => {
    calls.push({ path, key: body.idempotency_key })
    return calls.length === 1
      ? { data: { status: 'accepted-without-id' } }
      : { data: { id: 'task-recovered' } }
  }
  const deps = dependencies(storage, post)
  const body = { prompt: 'possibly committed' }

  await assert.rejects(createRetryableSubmission(deps)('/tasks', body), /no durable receipt/)
  assert.ok(storage.getItem(RETRY_STORAGE_KEY))
  const response = await createRetryableSubmission(deps)('/tasks', body)
  assert.equal(response.data.id, 'task-recovered')
  assert.equal(calls[0].key, calls[1].key)
  assert.equal(storage.getItem(RETRY_STORAGE_KEY), null)
})


test('completing one concurrent intent preserves another ambiguous retry identity', async () => {
  const storage = memoryStorage()
  const calls = []
  let resolveFirst
  let rejectSecond
  let secondAttempt = false
  const post = async (path, body) => {
    calls.push({ path, body })
    if (body.prompt === 'first') {
      return new Promise(resolve => { resolveFirst = () => resolve({ data: { id: 'task-first' } }) })
    }
    if (!secondAttempt) {
      return new Promise((_resolve, reject) => { rejectSecond = reject })
    }
    return { data: { id: 'task-second' } }
  }
  const deps = dependencies(storage, post)
  const submit = createRetryableSubmission(deps)

  const first = submit('/tasks', { prompt: 'first' })
  const second = submit('/tasks', { prompt: 'second' })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(calls.length, 2)
  const secondKey = calls.find(call => call.body.prompt === 'second').body.idempotency_key
  assert.equal(Object.keys(JSON.parse(storage.getItem(RETRY_STORAGE_KEY))).length, 2)

  resolveFirst()
  await first
  const remaining = storage.getItem(RETRY_STORAGE_KEY)
  assert.ok(remaining)
  const entries = Object.values(JSON.parse(remaining))
  assert.equal(entries.length, 1)
  assert.equal(entries[0].key, secondKey)

  rejectSecond(new Error('second response lost after commit'))
  await assert.rejects(second, /second response lost/)

  secondAttempt = true
  await createRetryableSubmission(deps)('/tasks', { prompt: 'second' })
  assert.equal(calls[2].body.idempotency_key, secondKey)
})


test('conversation requests reuse the same durable identity after an ambiguous response and remount', async () => {
  const storage = memoryStorage()
  const calls = []
  let first = true
  const post = async (path, body) => {
    calls.push({ path, body })
    if (first) {
      first = false
      throw new Error('response lost after request commit')
    }
    return { data: { id: 'request-retained', status: 'queued' } }
  }
  const deps = dependencies(storage, post)
  const body = {
    session_scope: 'conversation-1',
    project_scope: 'projects/default',
    prompt: 'private conversation intent',
    mode: 'agent',
    model_profile: 'auto',
  }

  await assert.rejects(createRetryableSubmission(deps)('/requests', body), /response lost/)
  const saved = storage.getItem(RETRY_STORAGE_KEY)
  assert.ok(saved)
  assert.doesNotMatch(saved, /private conversation intent/)

  const response = await createRetryableSubmission(deps)('/requests', body)
  assert.equal(response.data.id, 'request-retained')
  assert.equal(calls[0].path, '/requests')
  assert.equal(calls[0].body.idempotency_key, calls[1].body.idempotency_key)
  assert.equal(storage.getItem(RETRY_STORAGE_KEY), null)
})


test('submission paths reject external and unrelated URLs before sending', async () => {
  const storage = memoryStorage()
  let calls = 0
  const submit = createRetryableSubmission(dependencies(storage, async () => {
    calls += 1
    return { data: { id: 'should-not-send' } }
  }))
  for (const path of [
    '//attacker.example/tasks',
    'https://attacker.example/tasks',
    '/\\\\attacker.example/tasks',
    '/tasks?next=//attacker.example',
    '/requests#fragment',
    '/harnesses/%2fattacker/jobs',
    '/harnesses/Upper/jobs',
    '/unrelated'
  ]) {
    await assert.rejects(submit(path, { prompt: 'must stay local' }), /supported admission path/)
  }
  assert.equal(calls, 0)
  assert.equal(storage.getItem(RETRY_STORAGE_KEY), null)
})
