function formatUpdateTime(value) {
  if (!(value instanceof Date) || !Number.isFinite(value.getTime())) return 'Time unavailable'
  return value.toLocaleString()
}

export function getDeviceSnapshotStatus({hasSnapshot, loading, error, updated}) {
  if (!hasSnapshot) {
    if (loading) return {role: 'status', ariaLive: 'polite', text: 'Loading device records…'}
    if (error) return {role: 'alert', text: `Device records are unavailable. ${error}`}
    return {role: 'status', text: 'No device snapshot has been received yet.'}
  }

  if (error) {
    return {
      role: 'status',
      ariaLive: 'polite',
      text: `Showing the last successful device snapshot from ${formatUpdateTime(updated)}. Device status may be out of date. ${error}`
    }
  }

  return {
    role: 'status',
    className: 'muted',
    text: `Device records updated ${formatUpdateTime(updated)}.`
  }
}
