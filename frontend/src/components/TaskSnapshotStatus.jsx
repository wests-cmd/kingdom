import React from 'react'

function recordedTime(value) {
  if (!(value instanceof Date) || !Number.isFinite(value.getTime())) return 'Time unavailable'
  return value.toLocaleString()
}

export default function TaskSnapshotStatus({data, error, updated}) {
  if (data === null || data === undefined) {
    if (error) return <p role="alert">Task records are unavailable. {error}</p>
    return <p role="status" aria-live="polite">Loading task records…</p>
  }

  if (error) return <p role="status" aria-live="polite">Showing the last saved task snapshot from {recordedTime(updated)}. It may be out of date. {error}</p>

  return <p className="muted" role="status" aria-live="polite">Task records updated {recordedTime(updated)}.</p>
}
