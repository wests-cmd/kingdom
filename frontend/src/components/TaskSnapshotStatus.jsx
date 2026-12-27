import React from 'react'
import {getTaskSnapshotStatus} from './TaskSnapshotStatusModel.js'

export default function TaskSnapshotStatus({data, error, updated}) {
  const status = getTaskSnapshotStatus({data, error, updated})
  return <p className={status.className} role={status.role} aria-live={status.ariaLive}>{status.text}</p>
}
