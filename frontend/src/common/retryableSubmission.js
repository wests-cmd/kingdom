/** Persist only opaque intent hashes and idempotency keys for direct task retries.
 * The prompt, attachments and metadata never enter browser storage.
 */
export const RETRY_STORAGE_KEY = 'kingdom:pending-direct-submissions:v1'

const MAX_PENDING_SUBMISSIONS = 64
const INTENT_HASH = /^[a-f0-9]{64}$/
const ADMISSION_KEY = /^[A-Za-z0-9_.:-]{1,100}$/
const SUPPORTED_SUBMISSION_PATH = /^\/(?:tasks|harnesses\/[a-z][a-z0-9_-]{0,63}\/jobs)$/
const inFlightByStorage = new WeakMap()

function canonicalJson(value) {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(',')}]`
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map(key =>
      `${JSON.stringify(key)}:${canonicalJson(value[key])}`).join(',')}}`
  }
  return JSON.stringify(value)
}

export async function hashSubmissionIntent(value, cryptoProvider = globalThis.crypto) {
  if (!cryptoProvider?.subtle?.digest || typeof TextEncoder === 'undefined') {
    throw new Error('Secure retry identity is unavailable. No task was sent; reload Tasks before retrying.')
  }
  const digest = await cryptoProvider.subtle.digest('SHA-256', new TextEncoder().encode(value))
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
}

function readPending(storage) {
  let raw
  try {
    raw = storage.getItem(RETRY_STORAGE_KEY)
  } catch {
    throw new Error('Retry identity storage is unavailable. No task was sent; inspect Tasks before retrying.')
  }
  if (!raw) return {}
  let pending
  try {
    pending = JSON.parse(raw)
  } catch {
    throw new Error('Saved retry identities are unreadable. Inspect Tasks before submitting again.')
  }
  if (!pending || typeof pending !== 'object' || Array.isArray(pending)) {
    throw new Error('Saved retry identities are invalid. Inspect Tasks before submitting again.')
  }
  for (const [fingerprint, entry] of Object.entries(pending)) {
    if (!INTENT_HASH.test(fingerprint) || !entry || typeof entry !== 'object' || Array.isArray(entry) ||
        !ADMISSION_KEY.test(entry.key) || !Number.isSafeInteger(entry.createdAt) || entry.createdAt <= 0) {
      throw new Error('Saved retry identities are invalid. Inspect Tasks before submitting again.')
    }
  }
  return pending
}

function writePending(storage, pending) {
  try {
    if (Object.keys(pending).length) storage.setItem(RETRY_STORAGE_KEY, JSON.stringify(pending))
    else storage.removeItem(RETRY_STORAGE_KEY)
  } catch {
    throw new Error('Could not persist the retry identity. No task was sent; inspect Tasks before retrying.')
  }
}

function inFlightFor(storage) {
  let pending = inFlightByStorage.get(storage)
  if (!pending) {
    pending = new Map()
    inFlightByStorage.set(storage, pending)
  }
  return pending
}

export function createRetryableSubmission({
  post,
  storage,
  randomUUID = () => globalThis.crypto?.randomUUID?.(),
  hash = hashSubmissionIntent,
  now = () => Date.now(),
}) {
  if (typeof post !== 'function') throw new TypeError('A task submission function is required')

  return async (path, body) => {
    if (!storage || typeof storage.getItem !== 'function' ||
        typeof storage.setItem !== 'function' || typeof storage.removeItem !== 'function') {
      throw new Error('This browser cannot persist retry identity. No task was sent; inspect Tasks before retrying.')
    }
    // Axios treats protocol-relative URLs as absolute. Restrict this helper
    // to the two same-origin admission routes; never forward the auth header
    // to a caller-selected host or unrelated endpoint.
    if (typeof path !== 'string' || !SUPPORTED_SUBMISSION_PATH.test(path) ||
        !body || typeof body !== 'object' || Array.isArray(body)) {
      throw new TypeError('A supported task or harness-job path and JSON body are required')
    }

    let serialized
    let submissionPath
    let submissionBody
    try {
      // Snapshot exactly the JSON that will be sent before the async digest.
      // Sort object keys recursively so equivalent payloads keep one retry key.
      const snapshot = JSON.parse(JSON.stringify([path, body]))
      if (!Array.isArray(snapshot) || snapshot.length !== 2 ||
          typeof snapshot[0] !== 'string' || !snapshot[1] ||
          typeof snapshot[1] !== 'object' || Array.isArray(snapshot[1])) {
        throw new Error('invalid JSON submission')
      }
      submissionPath = snapshot[0]
      submissionBody = snapshot[1]
      serialized = canonicalJson(snapshot)
    } catch {
      throw new Error('Task submission could not be fingerprinted safely. No task was sent.')
    }

    const fingerprint = await hash(serialized)
    if (typeof fingerprint !== 'string' || !INTENT_HASH.test(fingerprint)) {
      throw new Error('Task retry identity could not be created safely. No task was sent.')
    }

    const inFlight = inFlightFor(storage)
    const existing = inFlight.get(fingerprint)
    if (existing) return existing

    const operation = (async () => {
      const pending = readPending(storage)
      let submission = pending[fingerprint]
      if (!submission) {
        if (Object.keys(pending).length >= MAX_PENDING_SUBMISSIONS) {
          throw new Error('Too many unresolved submissions. Inspect existing tasks before starting another.')
        }
        const key = randomUUID()
        const createdAt = now()
        if (typeof key !== 'string' || !ADMISSION_KEY.test(key) ||
            !Number.isSafeInteger(createdAt) || createdAt <= 0) {
          throw new Error('A valid direct task retry identity could not be created. No task was sent.')
        }
        submission = { key, createdAt }
        pending[fingerprint] = submission
        writePending(storage, pending)
      }

      // Keep the record on every ambiguous failure. A reload in this tab will
      // retry with the same key, and the server returns the original durable task.
      const response = await post(submissionPath, { ...submissionBody, idempotency_key: submission.key })
      const receiptId = response?.data?.id
      if (typeof receiptId !== 'string' || !receiptId.trim()) {
        throw new Error('Task service returned no durable receipt. Retry identity retained; inspect Tasks before retrying.')
      }

      // Another different intent may have been persisted while this request
      // was in flight. Re-read the latest snapshot and remove only this exact
      // identity; writing the earlier snapshot could erase another retry key.
      try {
        const latestPending = readPending(storage)
        if (latestPending[fingerprint]?.key === submission.key) {
          delete latestPending[fingerprint]
          writePending(storage, latestPending)
        }
      } catch {
        // The accepted response is authoritative. A stale key only causes a
        // safe retained-task replay; it cannot create a second execution.
      }
      return response
    })()

    inFlight.set(fingerprint, operation)
    try {
      return await operation
    } finally {
      if (inFlight.get(fingerprint) === operation) inFlight.delete(fingerprint)
    }
  }
}
