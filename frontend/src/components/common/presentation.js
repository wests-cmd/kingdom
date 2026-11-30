export function deviceLabel(value,fallback='Registered device') {
 return typeof value === 'string' && /^[\p{L}\p{N}][\p{L}\p{N} ._'-]{0,79}$/u.test(value)
  && !/^(import|from|def|class|function|return|const|let|var)\s/i.test(value) ? value : fallback
}
export function capabilityLabel(value) {
 const known = ['compute','gpu','storage_read','storage_write','network','tool_execution','memory_access','ai_map_access',
  'filesystem.read','filesystem.write','filesystem.delete','process.execute','docker.execute','network.access','model.inference',
  'memory.read','memory.write','ai_map.read','ai_map.write','node.register','node.execute','system.admin','providers.test',
  'planner.execute','coder.execute','researcher.execute','memory.execute','security.execute']
 return known.includes(value) ? value.replaceAll('_',' ').replaceAll('.',' ') : 'Unsupported capability metadata'
}
export function fingerprintLabel(value) {
 return typeof value === 'string' && /^(?:[a-f0-9]{64}|(?:[a-f0-9]{2}:){15}[a-f0-9]{2})$/i.test(value) ? value : 'No verified fingerprint recorded'
}
export function isMobileCompanion(node) {
 return typeof node?.role==='string'&&node.role.toLowerCase()==='mobile_gateway'||node?.public_identity?.node_type==='mobile'
}
export function nodeStateLabel(value) {
 return ['CONNECTED','APPROVED','PENDING','PENDING_APPROVAL','DISCOVERED','DISCONNECTED','OFFLINE','STALE','REVOKED','REJECTED','QUARANTINED','healthy','idle','ready','working','running'].includes(value) ? value : 'Unknown'
}
export function workerLabel(value) {
 const labels = {planner:'Planning',coder:'Coding',researcher:'Research',memory:'Memory',security:'Security'}
 return typeof value === 'string' && Object.hasOwn(labels,value) ? labels[value] : 'Registered worker'
}

// Presentation only: stable legacy IDs remain valid routing and receipt keys.
export function apprenticeLabel(value) {
 const id = typeof value === 'string' ? value : value?.public_id || value?.id || value?.role
 if (typeof id !== 'string') return 'Registered Apprentice'
 const role = id.split('/').at(-1).replace(/^(?:knight-|[Aa]pprentices?-)/, '')
 return /^[a-z][a-z0-9_-]{0,63}$/.test(role) ? `Apprentices-${role}` : 'Registered Apprentice'
}
