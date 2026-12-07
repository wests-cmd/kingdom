import { useRef } from 'react'
import api from '../api'
import { createRetryableSubmission } from '../common/retryableSubmission'

export default function useRetryableSubmission() {
  const submit = useRef(null)
  if (!submit.current) {
    let storage = null
    try {
      storage = typeof window !== 'undefined' ? window.sessionStorage : null
    } catch {
      // The submission helper fails closed before sending if storage is blocked.
    }
    submit.current = createRetryableSubmission({
      post: (path, body) => api.post(path, body),
      storage,
    })
  }
  return submit.current
}
