import React from 'react'

function formatUpdateTime(value) {
  if (!(value instanceof Date) || !Number.isFinite(value.getTime())) return 'Time unavailable'
  return value.toLocaleString()
}

export default function DeviceSnapshotStatus({ hasSnapshot, loading, error, updated }) {
  if (!hasSnapshot) {
    if (loading) return <p role="status" aria-live="polite">Loading device records…</p>
    if (error) return <p role="alert">Device records are unavailable. {error}</p>
    return <p role="status">No device snapshot has been received yet.</p>
  }

  if (error) {
    return <p role="status" aria-live="polite">
      Showing the last successful device snapshot from {formatUpdateTime(updated)}. Device status may be out of date. {error}
    </p>
  }

  return <p className="muted" role="status" aria-live="polite">
    Device records updated {formatUpdateTime(updated)}.
  </p>
}
