/** Persist only opaque intent hashes and idempotency keys for direct task retries.
 * The prompt, attachments and metadata never enter browser storage.
 */
export const RETRY_STORAGE_KEY = 'kingdom:pending-direct-submissions:v1'

const MAX_PENDING_SUBMISSIONS = 64
const INTENT_HASH = /^[a-f0-9]{64}$/
const ADMISSION_KEY = /^[A-Za-z0-9_.:-]{1,100}$/
const inFlightByStorage = new WeakMap()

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
    if (typeof path !== 'string' || !path.startsWith('/') ||
        !body || typeof body !== 'object' || Array.isArray(body)) {
      throw new TypeError('A direct task path and JSON body are required')
    }

    let serialized
    try {
      serialized = JSON.stringify([path, body])
    } catch {
      throw new Error('Task submission could not be fingerprinted safely. No task was sent.')
    }
    if (typeof serialized !== 'string') {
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
      const response = await post(path, { ...body, idempotency_key: submission.key })

      // Once the server has returned the task receipt, the next deliberate
      // submission of the same intent receives a fresh key.
      delete pending[fingerprint]
      try {
        writePending(storage, pending)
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
