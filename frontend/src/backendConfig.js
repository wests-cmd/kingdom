import { resolveBackendOrigin } from './backendLocation'

// Component-level SSR and Node contract tests import the API module without a
// browser. Keep those imports safe while retaining the real origin in browsers.
const runtimeOrigin = typeof window === 'undefined'
  ? 'http://localhost'
  : window.location.origin

export const backendOrigin = resolveBackendOrigin(import.meta.env.VITE_API_URL, {
  development: import.meta.env.DEV,
  origin: runtimeOrigin
})
export const backendURL = path => new URL(path, `${backendOrigin}/`).href
