import React, { useState, useEffect } from "react"
import InstallKingdom from './components/InstallKingdom'
import PeriodicRefresh from './components/PeriodicRefresh'
import Sidebar from "./components/common/Sidebar"
import Dashboard from "./pages/Dashboard"
import Swarm from "./pages/Swarm"
import Runtime from "./pages/Runtime"
import Tasks from "./pages/Tasks"
import Workbench from "./pages/Workbench"
import UnifiedConversation from './components/UnifiedConversation'
import Preparation from "./pages/Preparation"
import Automations from "./pages/Automations"
import AIMap from "./pages/AIMap"
import SkillMaps from "./pages/SkillMaps"
import Memory from "./pages/Memory"
import Routing from "./pages/Routing"
import Governance from "./pages/Governance"
import Skills from "./pages/Skills"
import Learning from "./pages/Learning"
import { Nodes } from "./pages/Nodes"
import { MobileGateway } from "./pages/MobileGateway"
import Settings from "./pages/Settings"
import Integrations from "./pages/Integrations"
import AppearanceSettings from './pages/AppearanceSettings'
import AccessibilitySettings from './components/common/AccessibilitySettings'
import AppearanceSync from './components/common/AppearanceSync'
import Recovery from './pages/Recovery'
import {AppearanceProvider} from './components/common/AppearanceProvider'
import Logs from "./pages/Logs"
import ConnectDevice from "./pages/ConnectDevice"
import { realtime } from "./websocket"
import { REFRESH_EVENT } from "./common/periodicRefresh"
import api from "./api"
import { initializeSession, setAccessCode } from "./session"
import "./styles/app.css"
import {loadInterfaceMode,saveInterfaceMode,pageForMode} from './interfaceMode'

export default function App() {
  const [hash, setHash] = useState(window.location.hash)
  useEffect(() => { const change = () => setHash(window.location.hash); window.addEventListener('hashchange', change); return () => window.removeEventListener('hashchange', change) }, [])
  return <AppearanceProvider>{hash.startsWith('#/connect') ? <ConnectDevice /> : <OwnerApp quick={hash==='#/quick'} />}</AppearanceProvider>
}

function OwnerApp({quick=false}) {
  const [currentPage, setCurrentPage] = useState("Dashboard")
  const [interfaceMode,setInterfaceMode] = useState(()=>{try{return loadInterfaceMode(window.localStorage)}catch{return 'easy'}})
  const [modeSaved,setModeSaved] = useState(true)
  const [sidebarCollapsed,setSidebarCollapsed]=useState(()=>{try{return window.localStorage.getItem('kingdom.sidebar-collapsed')==='true'}catch{return false}})
  const toggleSidebar=()=>setSidebarCollapsed(previous=>{const next=!previous;try{window.localStorage.setItem('kingdom.sidebar-collapsed',String(next))}catch{}return next})
  const changeInterfaceMode=mode=>{
    setInterfaceMode(mode)
    setCurrentPage(page=>pageForMode(page,mode))
    try {setModeSaved(saveInterfaceMode(window.localStorage,mode))} catch {setModeSaved(false)}
  }
  const [isConnected, setIsConnected] = useState(false)
  const [authorized, setAuthorized] = useState(false)
  const [accessCode, setCode] = useState("")
  const [loading, setLoading] = useState(true)
  const [localAccess, setLocalAccess] = useState(false)
  const [localOpenFailed, setLocalOpenFailed] = useState(false)
  const [error, setError] = useState("")
  useEffect(()=>{if(authorized)document.getElementById('main-content')?.focus()},[currentPage,authorized])
  const connect = async () => {
    try { await api.post("/auth/session"); setAuthorized(true); setError("") }
    catch { setAccessCode(""); setError("That owner access code did not match.") }
  }
  useEffect(() => {
    async function open() {
      try {
        await api.post('/auth/session'); setAuthorized(true); return
      } catch {}
      try {
        const {data} = await api.post('/auth/local/status')
        if (data.passcode_enabled === true) {
          setLocalAccess(true)
        } else if (data.passcode_enabled === false) {
          try {
            await api.post('/auth/local/session', {passcode:''}); setAuthorized(true)
          } catch {
            // An unavailable local session is not evidence that a lock is on.
            setLocalOpenFailed(true)
          }
        } else {
          setLocalOpenFailed(true)
        }
      } catch (failure) {
        // Older installations retain their existing desktop session bridge.
        if (failure.response?.status === 404 && window.kingdomDesktop?.getSessionToken) {
          await initializeSession(); await connect()
        }
      } finally { setLoading(false) }
    }
    open().finally(() => setLoading(false))
  }, [])
  const unlock = async () => {
    try { await api.post('/auth/local/session', {passcode:accessCode}); setCode(''); setError(''); setAuthorized(true) }
    catch (failure) { setError(failure.response?.status===429?'Too many attempts. Wait a minute and try again.':'That passcode did not match. Try again.') }
  }

  useEffect(() => {
    if (!authorized) return
    const unsubscribe = realtime.onStatusChange(status => {
      setIsConnected(status)
      // Events are hints; reload durable state after every successful attachment.
      if (status) window.dispatchEvent(new Event(REFRESH_EVENT))
    })
    realtime.connect()
    return () => { unsubscribe(); realtime.disconnect() }
  }, [authorized])

  const renderPage = () => {
    switch (currentPage) {
      case "Dashboard": return <Dashboard onNavigate={setCurrentPage} interfaceMode={interfaceMode} />
      case "Swarm": return <Swarm interfaceMode={interfaceMode}/>
      case "Runtime": return <Runtime />
      case "Tasks": return <Tasks />
      case "Workbench": return <Workbench />
      case "Preparation": return <Preparation />
      case "Automations": return <Automations />
      case "AIMap": return <AIMap />
      case "SkillMaps": return <SkillMaps />
      case "Memory": return <Memory />
      case "Routing": return <Routing />
      case "Governance": return <Governance />
      case "Skills": return <Skills />
      case "Learning": return <Learning />
      case "Nodes": return <Nodes />
      case "Mobile": return <MobileGateway />
      case "Integrations": return <Integrations />
      case "Security": return <Settings />
      case "Settings": return <AppearanceSettings interfaceMode={interfaceMode} changeInterfaceMode={changeInterfaceMode} modeSaved={modeSaved}/>
      case "Recovery": return <Recovery />
      case "Logs": return <Logs />
      default: return <Dashboard />
    }
  }

  if (loading) return <main className="content"><p role="status">Opening Kingdom...</p></main>
  if (!authorized && localOpenFailed) return <main className="content"><h1>Kingdom could not open</h1>
    <p role="alert">Automatic local access could not be established. You do not need to create a passcode. Retry or restart the local runtime.</p>
    <button onClick={()=>window.location.reload()}>Retry opening Kingdom</button>
    {window.kingdomDesktop?.restartRuntime&&<button onClick={async()=>{try{await window.kingdomDesktop.restartRuntime();window.location.reload()}catch{setError('Runtime restart failed. Open Kingdom again or check installation diagnostics.')}}}>Restart runtime</button>}
    {error&&<p role="alert">{error}</p>}</main>
  if (!authorized && localAccess) return <main className="content"><h1>Welcome back</h1>
    <p>Enter the passcode you chose for Kingdom.</p>
    <form onSubmit={e=>{e.preventDefault();unlock()}}>
      <label>Passcode <input autoFocus type="password" autoComplete="current-password" value={accessCode} onChange={e=>setCode(e.target.value)} /></label>
      <button type="submit">Open Kingdom</button>
    </form>{error && <p role="alert">{error}</p>}
    <details><summary>Use owner recovery access</summary><p>Your installationÃ¢â‚¬â„¢s owner access code can restore access.</p><button onClick={()=>{setAccessCode(accessCode);connect()}}>Use entered code as owner access</button></details>
    <details><summary>Accessibility settings</summary><AccessibilitySettings /></details></main>
  if (!authorized) return <main className="content"><h1>Connect this device</h1>
    <InstallKingdom />
    <p><a href="/#/connect">Use a device connection code</a> from the Kingdom main panel.</p>
    <details><summary>Administrator access</summary><form onSubmit={e=>{e.preventDefault();setAccessCode(accessCode);connect()}}>
      <label>Owner access code <input type="password" autoComplete="off" value={accessCode} onChange={e=>setCode(e.target.value)} /></label><button type="submit">Connect</button>
    </form></details>{error && <p role="alert">{error}</p>}</main>
  if (quick) return <main className="content" id="main-content" tabIndex={-1} style={{padding:12,maxWidth:'100%',overflowWrap:'anywhere'}}>
    <UnifiedConversation compact />
  </main>
  return (
    <div className="layout" data-interface-mode={interfaceMode} data-page={currentPage.toLowerCase()}>
      <a className="skip-link" href="#main-content">Skip to main content</a>
      <Sidebar currentPage={currentPage} setCurrentPage={setCurrentPage} interfaceMode={interfaceMode} collapsed={sidebarCollapsed} toggle={toggleSidebar}/>

      <div className="main-container">
        <PeriodicRefresh />
        <details><summary>Install Kingdom as a free web app</summary><InstallKingdom /></details>
        <header className="topbar">
          <div className="page-title">{currentPage === 'SkillMaps' ? 'Skill maps & Discord' : currentPage}</div>
          <div className="status-indicator">
            Local app:{" "}
            <span className={isConnected ? "badge-online" : "badge-offline"}>
              {isConnected ? "Connected" : "Disconnected"}
            </span>
          </div>
        </header>

        {!isConnected && (
          <div style={{ background: "#2a1213", color: "#f87171", borderBottom: "1px solid var(--accent-red)", padding: "8px 24px", fontSize: "12px" }}>
            Warning: Disconnected from Kingdom Commander. Attempting automatic reconnection...
          </div>
        )}

        <main className="content" id="main-content" tabIndex={-1} aria-label={currentPage === 'SkillMaps' ? 'Skill maps and Discord' : currentPage}>
          {renderPage()}
          <AppearanceSync />
        </main>
      </div>
    </div>
  )
}
