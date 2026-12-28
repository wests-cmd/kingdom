function snapshotTime(value) {
  return value instanceof Date && Number.isFinite(value.getTime())
    ? value.toLocaleString()
    : 'Time not recorded'
}

export function getSnapshotFreshness({hasSnapshot, hasResponse, error, updated, sourceLabel}) {
  if (!hasSnapshot) {
    if (error || hasResponse) {
      return {
        state: 'unavailable',
        updatedAt: null,
        stale: false,
        detail: error
          ? sourceLabel + ' information is unavailable. The refresh failed and no successful snapshot is available.'
          : sourceLabel + ' information is unavailable because the response did not contain a usable snapshot.'
      }
    }
    return {
      state: 'loading',
      updatedAt: null,
      stale: false,
      detail: 'Loading ' + sourceLabel + ' information.'
    }
  }

  const updatedAt = snapshotTime(updated)
  if (error) {
    return {
      state: 'stale',
      updatedAt,
      stale: true,
      detail: 'Refresh failed. Showing the last successful ' + sourceLabel + ' snapshot from ' + updatedAt + '; it may be out of date.'
    }
  }

  return {
    state: 'fresh',
    updatedAt,
    stale: false,
    detail: 'Last successful ' + sourceLabel + ' refresh: ' + updatedAt + '.'
  }
}

export function deviceSnapshotSummary(data, error, updated) {
  const hasSnapshot = Array.isArray(data)
  const freshness = getSnapshotFreshness({
    hasSnapshot,
    hasResponse: data !== null && data !== undefined,
    error,
    updated,
    sourceLabel: 'device'
  })
  if (!hasSnapshot) {
    return {
      ...freshness,
      total: null,
      connected: null,
      approved: null,
      pendingApproval: null,
      disconnected: null,
      reconnecting: null,
      other: null,
      breakdown: freshness.detail
    }
  }

  // The node registry also contains local built-in worker records. Count only
  // explicitly remote records so local agents are not misreported as devices.
  const remoteNodes = data.filter(node => node && node.is_local === false)
  const counts = {
    total: remoteNodes.length,
    connected: 0,
    approved: 0,
    pendingApproval: 0,
    disconnected: 0,
    reconnecting: 0,
    other: 0
  }
  for (const node of remoteNodes) {
    const state = typeof node?.node_state === 'string' ? node.node_state.trim().toUpperCase() : ''
    if (state === 'CONNECTED') counts.connected++
    else if (state === 'APPROVED') counts.approved++
    else if (state === 'PENDING_APPROVAL') counts.pendingApproval++
    else if (state === 'DISCONNECTED') counts.disconnected++
    else if (state === 'RECONNECTING') counts.reconnecting++
    else counts.other++
  }

  const breakdown = remoteNodes.length === 0
    ? 'No remote device records in this snapshot.'
    : 'Connected ' + counts.connected + ' · approved ' + counts.approved +
      ' · awaiting approval ' + counts.pendingApproval +
      ' · disconnected ' + counts.disconnected +
      ' · reconnecting ' + counts.reconnecting +
      ' · other states ' + counts.other + '.'
  return {...freshness, ...counts, breakdown}
}

export function agentSnapshotSummary(data, error, updated) {
  const agents = Array.isArray(data) ? data
    : Array.isArray(data?.knights) ? data.knights
    : null
  const freshness = getSnapshotFreshness({
    hasSnapshot: agents !== null,
    hasResponse: data !== null && data !== undefined,
    error,
    updated,
    sourceLabel: 'agent'
  })
  if (agents === null) {
    return {
      ...freshness,
      total: null,
      ready: null,
      working: null,
      offline: null,
      unknown: null,
      breakdown: freshness.detail
    }
  }

  const counts = {total: agents.length, ready: 0, working: 0, offline: 0, unknown: 0}
  for (const agent of agents) {
    const state = typeof agent?.status === 'string' ? agent.status.trim().toLowerCase() : ''
    if (state === 'ready') counts.ready++
    else if (state === 'working') counts.working++
    else if (state === 'offline') counts.offline++
    else counts.unknown++
  }
  const breakdown = agents.length === 0
    ? 'No agents are registered in this snapshot.'
    : 'Ready ' + counts.ready + ' · working ' + counts.working +
      ' · offline ' + counts.offline + ' · unknown ' + counts.unknown + '.'
  return {...freshness, ...counts, breakdown}
}

export function approvalSnapshotSummary(data, error, updated) {
  const count = Number.isSafeInteger(data?.pending_approvals_count) && data.pending_approvals_count >= 0
    ? data.pending_approvals_count
    : null
  const freshness = getSnapshotFreshness({
    hasSnapshot: count !== null,
    hasResponse: data !== null && data !== undefined,
    error,
    updated,
    sourceLabel: 'approval'
  })
  return {
    ...freshness,
    pendingCount: count,
    detail: count === null ? freshness.detail
      : count === 0 && !error ? freshness.detail + ' No approvals are waiting in this snapshot.'
      : freshness.detail
  }
}
