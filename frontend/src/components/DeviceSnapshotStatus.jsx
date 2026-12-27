import React from 'react'
import {getDeviceSnapshotStatus} from './DeviceSnapshotStatusModel.js'

export default function DeviceSnapshotStatus({ hasSnapshot, loading, error, updated }) {
  const status = getDeviceSnapshotStatus({hasSnapshot, loading, error, updated})
  return <p className={status.className} role={status.role} aria-live={status.ariaLive}>{status.text}</p>
}
