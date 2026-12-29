function recordedTime(value) {
  if (!(value instanceof Date) || !Number.isFinite(value.getTime())) return 'Time unavailable'
  return value.toLocaleString()
}

export function getTaskSnapshotStatus({data, error, updated}) {
  if (!Array.isArray(data)) {
    if (error) return {role: 'alert', text: `Task records are unavailable. ${error}`}
    if (data !== null && data !== undefined) {
      return {
        role: 'alert',
        text: 'Task records are unavailable because the response did not contain a valid task list.'
      }
    }
    return {role: 'status', ariaLive: 'polite', text: 'Loading task records…'}
  }

  if (error) {
    return {
      role: 'status',
      ariaLive: 'polite',
      text: `Showing the last saved task snapshot from ${recordedTime(updated)}. It may be out of date. ${error}`
    }
  }

  return {
    role: 'status',
    className: 'muted',
    text: `Task records updated ${recordedTime(updated)}.`
  }
}
