import { useRef } from 'react'
import api from '../api'

export default function useRetryableSubmission() {
  const pending = useRef(null)

  return async (path, body) => {
    const intent = JSON.stringify([path, body])
    if (pending.current?.intent !== intent) {
      pending.current = { intent, key: crypto.randomUUID() }
    }
    const submission = pending.current
    const response = await api.post(path, { ...body, idempotency_key: submission.key })
    if (pending.current === submission) pending.current = null
    return response
  }
}
