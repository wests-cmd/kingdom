/**
 * KINGDOM Native Desktop Application Entrypoint (Electron / App Shell)
 * Manages native window creation, guided first-run setup, local FastAPI backend process lifecycle, and IPC bridge.
 */

const { app, BrowserWindow, ipcMain, dialog, Tray, Menu, globalShortcut } = require('electron');
const path = require('path');
const fs = require('fs');
const { startBackend, stopBackend, waitForBackendReady, getOwnerToken } = require('./launcher');
const { getHardwareReport, suggestProfile } = require('./hardware');

let mainWindow = null;
let setupWindow = null;
const {BackgroundLifecycle} = require('./background');
let background = null;
let quickAssistant = null;
let openingWindow = false;

async function showMainWindow() {
  if (setupWindow && !setupWindow.isDestroyed()) {
    setupWindow.show();
    setupWindow.focus();
    return;
  }
  if (!loadSavedProfile()) { createSetupWindow(); return; }
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
    return;
  }
  if (openingWindow) return;
  openingWindow = true;
  try { await createWindow(); } finally { openingWindow = false; }
}

const smokeReport = process.env.GITHUB_ACTIONS === 'true' && process.env.KINGDOM_RELEASE_SMOKE_REPORT;
if (app && smokeReport) app.setPath('userData', path.join(path.dirname(smokeReport), 'user-data'));
const { DesktopUpdates, releaseChannelFromResources, configureUserDataPath } = require('./updates');
const releaseChannel = app
  ? releaseChannelFromResources(app.isPackaged, process.resourcesPath, app.getVersion())
  : 'development';
if (app) configureUserDataPath(app, releaseChannel, Boolean(smokeReport));
const desktopUpdates = app ? new DesktopUpdates(app, releaseChannel) : null;

const VALID_KNIGHTS = new Set(['planner', 'coder', 'researcher', 'memory', 'security']);

const CATALOG_PATH = app && app.isPackaged
  ? path.join(process.resourcesPath, 'configs', 'install_profiles.json')
  : path.join(__dirname, '..', 'configs', 'install_profiles.json');
const PROFILE_PATH = app ? path.join(app.getPath('userData'), 'local_profile.json') : path.join(__dirname, '..', 'configs', 'local_profile.json');

function validateProfile(profile) {
  if (!profile || typeof profile !== 'object') {
    return null;
  }

  if (typeof profile.gui !== 'boolean') {
    return null;
  }

  if (!Array.isArray(profile.knights)) {
    return null;
  }

  const knights = [...new Set(profile.knights.filter((name) => VALID_KNIGHTS.has(name)))];

  if (knights.length === 0) {
    return null;
  }

  return {
    name: typeof profile.name === 'string' ? profile.name : 'Custom',
    gui: profile.gui,
    knights
  };
}

function loadInstallCatalog() {
  try {
    if (!fs.existsSync(CATALOG_PATH)) {
      return null;
    }
    const raw = fs.readFileSync(CATALOG_PATH, 'utf8');
    return JSON.parse(raw);
  } catch (error) {
    console.error('[Kingdom Desktop] Failed to load install profile catalog:', error);
    return null;
  }
}

function loadSavedProfile() {
  try {
    if (!fs.existsSync(PROFILE_PATH)) {
      return null;
    }

    const raw = JSON.parse(fs.readFileSync(PROFILE_PATH, 'utf8'));
    return validateProfile(raw);
  } catch (error) {
    console.error('[Kingdom Desktop] Invalid or corrupt saved profile:', error);
    return null;
  }
}

function setupIpcHandlers() {
  const trustedUpdate = (event) => {
    if (!mainWindow || event.sender !== mainWindow.webContents || event.senderFrame !== event.sender.mainFrame ||
        new URL(event.senderFrame.url).origin !== `http://127.0.0.1:${process.env.PORT || 8000}`) {
      throw new Error('Untrusted update requester');
    }
  };
  for (const operation of ['status', 'check', 'download']) {
    ipcMain.handle(`updates:${operation}`, async event => { trustedUpdate(event); return desktopUpdates[operation](); });
  }
  ipcMain.handle('updates:install', async event => {
    trustedUpdate(event);
    const result = await dialog.showMessageBox(mainWindow, { type: 'question', buttons: ['Keep working', 'Update and restart'],
      defaultId: 0, cancelId: 0, title: 'Update Kingdom',
      message: 'Install the verified update and restart Kingdom?',
      detail: 'The application files are replaced in place. Your profile, tasks, models and settings stay in their existing data folder. Running desktop tasks will stop during the restart.' });
    if (result.response !== 1) return { cancelled: true };
    return desktopUpdates.install();
  });
  ipcMain.handle('auth:getSessionToken', (event) => {
    const origin = new URL(event.senderFrame.url).origin;
    if (origin !== `http://127.0.0.1:${process.env.PORT || 8000}`) throw new Error('Untrusted session requester');
    return getOwnerToken();
  });
  ipcMain.handle('setup:getHardwareReport', async () => {
    const report = getHardwareReport();
    return {
      ...report,
      suggested_profile: suggestProfile(report)
    };
  });

  ipcMain.handle('setup:getInstallCatalog', async () => {
    return loadInstallCatalog();
  });

  ipcMain.handle('setup:saveProfile', async (_event, profile) => {
    const validated = validateProfile(profile);

    if (!validated) {
      throw new Error('Invalid Kingdom setup profile');
    }

    fs.mkdirSync(path.dirname(PROFILE_PATH), { recursive: true });

    fs.writeFileSync(PROFILE_PATH, JSON.stringify(validated, null, 2), {
      encoding: 'utf8',
      mode: 0o600
    });

    process.env.KINGDOM_LOCAL_PROFILE = PROFILE_PATH;

    if (setupWindow) {
      const currentSetupWin = setupWindow;
      setupWindow = null;
      startBackend(PROFILE_PATH);

      if (validated.gui) {
        quickAssistant?.register();
        await createWindow();
      }

      currentSetupWin.close();
    }

    return { saved: true };
  });
}

async function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 800,
    title: 'Kingdom â€” Distributed AI Runtime',
    backgroundColor: '#100e15',
    icon: path.join(app.isPackaged ? process.resourcesPath : __dirname, 'branding', 'kingdom-icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      nodeIntegration: false,
      contextIsolation: true
    }
  });

  if (background) background.attach(mainWindow);
  mainWindow.webContents.setWindowOpenHandler(() => ({action: "deny"}));
  mainWindow.webContents.on("will-navigate", (event, url) => {
    if (new URL(url).origin !== `http://127.0.0.1:${process.env.PORT || 8000}`) event.preventDefault();
  });
  const isReady = await waitForBackendReady();
  if (isReady) {
    await mainWindow.loadURL(`http://127.0.0.1:${process.env.PORT || 8000}`);
  } else {
    mainWindow.loadFile(path.join(__dirname, 'error.html'));
  }

  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

function createSetupWindow() {
  setupWindow = new BrowserWindow({
    width: 900,
    height: 680,
    resizable: false,
    title: 'Set Up Kingdom',
    backgroundColor: '#100e15',
    icon: path.join(app.isPackaged ? process.resourcesPath : __dirname, 'branding', 'kingdom-icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      nodeIntegration: false,
      contextIsolation: true
    }
  });

  setupWindow.loadFile(path.join(__dirname, 'setup-wizard.html'));

  setupWindow.on('closed', () => {
    setupWindow = null;
  });
}

if (app) {
  // A release runner uses a disposable profile and exercises the actual packaged app.
  const primaryInstance = app.requestSingleInstanceLock();
  if (!primaryInstance) app.quit();
  app.on('second-instance', () => {
    if (setupWindow) { setupWindow.show(); setupWindow.focus(); }
    else if (loadSavedProfile()) showMainWindow();
  });
  app.whenReady().then(() => {
    if (!primaryInstance) return;
    if (!smokeReport) {
      const {QuickAssistant} = require('./quick-assistant');
      quickAssistant = new QuickAssistant({BrowserWindow, globalShortcut,
        allowed: () => Boolean(loadSavedProfile()?.gui && !setupWindow),
        ready: waitForBackendReady,
        origin: () => `http://127.0.0.1:${process.env.PORT || 8000}`});
      background = new BackgroundLifecycle({app, Tray, Menu,
        icon: path.join(app.isPackaged ? process.resourcesPath : __dirname, 'branding', 'kingdom-icon.png'),
        showWindow: showMainWindow, showQuick: () => quickAssistant.open(), stopBackend});
      background.start();
    }
    setupIpcHandlers();

    const savedProfile = loadSavedProfile();

    if (savedProfile) {
      process.env.KINGDOM_LOCAL_PROFILE = PROFILE_PATH;
      startBackend(PROFILE_PATH);

      if (savedProfile.gui) {
        quickAssistant?.register();
        createWindow();
      } else {
        console.log('[Kingdom Desktop] Running in headless mode (GUI disabled in profile).');
      }
    } else {
      console.log('[Kingdom Desktop] No valid saved profile found. Launching guided first-run setup wizard...');
      createSetupWindow();
    }

    if (smokeReport) {
      runReleaseSmoke(smokeReport).then(async () => {
        if (mainWindow) mainWindow.destroy();
        await stopBackend();
        app.exit(0);
      }).catch(async (error) => {
        console.error(error);
        if (mainWindow) mainWindow.destroy();
        if (setupWindow) setupWindow.destroy();
        await stopBackend();
        app.exit(1);
      });
    }

    app.on('activate', () => {
      if (mainWindow) { showMainWindow(); return; }
      if (BrowserWindow.getAllWindows().length === 0 && !setupWindow) {
        const activeProfile = loadSavedProfile();
        if (activeProfile && !activeProfile.gui) {
          return;
        }
        if (activeProfile) {
          createWindow();
        } else {
          createSetupWindow();
        }
      }
    });
  });

  app.on('window-all-closed', () => {
    if (smokeReport || (background && background.tray)) return;
    const activeProfile = loadSavedProfile();
    if (activeProfile && !activeProfile.gui) return;
    if (process.platform !== 'darwin') app.quit();
  });
  let quitting = false;
  app.on('before-quit', (event) => {
    quickAssistant?.stop();
    if (background) { void background.beforeQuit(event); return; }
    if (quitting) return;
    event.preventDefault();
    quitting = true;
    stopBackend().then(() => app.quit());
  });
}

async function runReleaseSmoke(reportPath) {
  const deadline = Date.now() + (process.env.KINGDOM_LIVE_MODEL_SMOKE === '1' ? 480000 : 120000);
  async function until(check, description) {
    while (Date.now() < deadline) {
      const result = await check();
      if (result) return result;
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
    throw new Error(`Release smoke timed out: ${description}`);
  }
  await until(() => setupWindow && !setupWindow.webContents.isLoading(), 'setup wizard');
  const report = await setupWindow.webContents.executeJavaScript(`(async () => {
    const hardware = await window.kingdomDesktop.getHardwareReport();
    const catalog = await window.kingdomDesktop.getInstallCatalog();
    if (!catalog || !catalog.profiles.developer) throw new Error('Missing bundled catalog');
    if (!hardware.cpu_cores) throw new Error('Hardware inspection failed');
    return {hardware, catalogLoaded: true, wizardLoaded: document.title};
  })()`);
  await setupWindow.webContents.executeJavaScript(`void window.kingdomDesktop.saveProfile({
    name: 'Developer', gui: true, knights: ['planner', 'coder', 'security']
  }).catch(console.error)`);
  async function capture(filename) {
    try {
      fs.writeFileSync(filename, (await mainWindow.webContents.capturePage()).toPNG());
    } catch (error) {
      if (!['Current display surface not available', 'UnknownVizError'].some(message => String(error.message).includes(message))) throw error;
      report.captureUnavailable = 'Windows has no display surface available for screenshots';
    }
  }
  await until(async () => mainWindow && !mainWindow.webContents.isLoading()
    && mainWindow.webContents.getURL().startsWith('http://127.0.0.1')
    && await mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('#root')?.children.length)"), 'rendered dashboard');
  // Exercise the actual compact renderer with the same authenticated storage.
  // Do not register a global OS shortcut on a shared CI desktop.
  const {QuickAssistant} = require('./quick-assistant');
  const quick = new QuickAssistant({BrowserWindow, globalShortcut, allowed:()=>true,
    ready:waitForBackendReady, origin:()=>`http://127.0.0.1:${process.env.PORT || 8000}`});
  try {
    await mainWindow.webContents.executeJavaScript("localStorage.setItem('kingdom-conversation-scope','native-quick-smoke');localStorage.setItem('kingdom-conversation-project','projects/native-quick-smoke')");
    if (!await quick.open()) throw new Error('Compact assistant did not open');
    const view=quick.window.webContents;
    await until(()=>view.executeJavaScript("Boolean(document.querySelector('textarea[aria-label=\\\"Your message\\\"]')) && document.body.textContent.includes('native-quick-smoke')"),'authenticated compact assistant');
    await view.executeJavaScript(`(() => {
      const field=document.querySelector('textarea[aria-label="Your message"]');
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(field,'/status');
      field.dispatchEvent(new Event('input',{bubbles:true}));
    })()`);
    await view.executeJavaScript("document.querySelector('form[aria-label=\\\"Kingdom conversation composer\\\"]').requestSubmit()");
    await until(()=>view.executeJavaScript("document.body.textContent.includes('Runtime:') && document.body.textContent.includes('completed')"),'deterministic compact request result');
    const retained=await mainWindow.webContents.executeJavaScript("fetch('/requests?session_scope=native-quick-smoke&project_scope=projects%2Fnative-quick-smoke').then(r=>r.json())");
    if(retained.length!==1 || retained[0].route!=='status' || retained[0].status!=='completed' || retained[0].evidence[0].type!=='runtime_status') throw new Error('Compact request was not shared with main conversation');
    report.quickAssistant={sharedRequest:retained[0].id,deterministic:true,ownerAuthenticated:true};
    // Real packaged renderer crop workflow using generated non-sensitive pixels.
    // This tests local image handling, not OS screen-sharing consent or vision inference.
    await view.executeJavaScript(`(async()=>{
      const picker=document.querySelector('input[accept="image/png,image/jpeg,image/webp"]');
      if(!picker)throw Error('Screen region picker missing');
      picker.closest('details').open=true;
      const sample=document.createElement('canvas');sample.width=80;sample.height=60;
      const ctx=sample.getContext('2d');ctx.fillStyle='red';ctx.fillRect(0,0,80,60);
      const blob=await new Promise(resolve=>sample.toBlob(resolve,'image/png'));
      const files=new DataTransfer();files.items.add(new File([blob],'fixture.png',{type:'image/png'}));
      picker.files=files.files;picker.dispatchEvent(new Event('change',{bubbles:true}));
    })()`);
    await until(()=>view.executeJavaScript("Boolean(document.querySelector('canvas[aria-label]'))"),'reviewed region canvas');
    await view.executeJavaScript("Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Preview marked region').click()");
    await until(()=>view.executeJavaScript("Boolean(document.querySelector('img[alt=\\\"Reviewed region crop\\\"]')?.src.startsWith('data:image/jpeg;base64,'))"),'bounded crop preview');
    await view.executeJavaScript("Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Attach reviewed crop').click()");
    await until(()=>view.executeJavaScript("document.body.textContent.includes('Reviewed crop attached')"),'explicit crop attachment');
    const unchanged=await mainWindow.webContents.executeJavaScript("fetch('/requests?session_scope=native-quick-smoke&project_scope=projects%2Fnative-quick-smoke').then(r=>r.json()).then(rows=>rows.length===1)");
    if(!unchanged)throw Error('Preview submitted a request without Send');
    report.quickAssistant.reviewedCrop={fixture:true,attached:true,submittedWithoutSend:false};


  } finally {
    quick.stop();
    await mainWindow.webContents.executeJavaScript("localStorage.removeItem('kingdom-conversation-scope');localStorage.removeItem('kingdom-conversation-project')");
  }
  const apiVersion = await mainWindow.webContents.executeJavaScript("fetch('/api/system/version').then(r => r.json())");
  if (apiVersion.version !== require('./package.json').version) throw new Error('Packaged backend version mismatch');
  await until(() => mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('.badge-online')) && document.body.textContent.includes('Last synchronized at')"), 'realtime connection and dashboard data');
  await mainWindow.webContents.executeJavaScript("fetch('/start', {method: 'POST', headers: {'X-Kingdom-Request': '1'}}).then(r => {if (!r.ok) throw new Error('Runtime start failed'); return r.json()})");
  await until(() => mainWindow.webContents.executeJavaScript("fetch('/status').then(r => r.json()).then(s => s.running && s.scheduler_running)"), 'running scheduler');
  await until(() => mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.card-value')).some(e => e.textContent === 'ACTIVE')"), 'live runtime dashboard');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).find(e => e.textContent === 'Tasks').click()");
  await until(() => mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('textarea[aria-label=\"Task description\"]'))"), 'task submission form');
  if (process.env.KINGDOM_LIVE_MODEL_SMOKE === '1') {
    await until(() => mainWindow.webContents.executeJavaScript("document.querySelector('[aria-label=\"Chat 1\"] select')?.value === 'this-pc' && document.querySelector('[aria-label=\"Chat 2\"] select')?.value === 'laptop3'"), 'configured native chat computers');
    await mainWindow.webContents.executeJavaScript(`(() => {
      for (const id of ['model-chat-0','model-chat-1']) {
        const input=document.getElementById(id);
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(input,'Return exactly the comma-separated integers from 1 to 15. No explanation.');
        input.dispatchEvent(new Event('input',{bubbles:true}));
      }
    })()`);
    await mainWindow.webContents.executeJavaScript("document.querySelector('[aria-label=\"Chat 1\"] form').requestSubmit(); document.querySelector('[aria-label=\"Chat 2\"] form').requestSubmit();");
    const active = await until(() => mainWindow.webContents.executeJavaScript("fetch('/workspace/model-profiles').then(r=>r.json()).then(data=>{const active=data.capacity.filter(p=>p.active===1);return active.length>=2?active:false})"), 'two native model chats running concurrently');
    await until(() => mainWindow.webContents.executeJavaScript("(() => {const error=Array.from(document.querySelectorAll('[aria-label^=\"Chat \"] [role=\"alert\"]')).find(e=>e.textContent);if(error)throw new Error(error.textContent);return document.body.textContent.includes('Last reply from this-pc') && document.body.textContent.includes('Last reply from laptop3')})()"), 'both native chat replies');
    report.parallelChats = await mainWindow.webContents.executeJavaScript(`(() => {
      const answers = [1,2].map(n=>Array.from(document.querySelectorAll('[aria-label="Chat '+n+'"] pre')).at(-1)?.textContent||'');
      return {answers,basicInstructionCheck:answers.map(text=>JSON.stringify((text.match(/\\b\\d+\\b/g)||[]).map(Number))===JSON.stringify(Array.from({length:15},(_,i)=>i+1)))};
    })()`);
    report.parallelChats.activeComputers=active.map(item=>item.profile);
    await capture(path.join(path.dirname(reportPath),'parallel-chats.png'));
  }
  await mainWindow.webContents.executeJavaScript("(() => {const select=document.querySelector('.task-form select');select.value='text.analyze@1.0.0';select.dispatchEvent(new Event('change',{bubbles:true}));})()");
  await mainWindow.webContents.executeJavaScript(`(() => {
    const input = document.querySelector('textarea[aria-label="Task description"]');
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(input, 'native release verification');
    input.dispatchEvent(new Event('input', {bubbles:true}));
  })()`);
  await mainWindow.webContents.executeJavaScript("document.querySelector('.task-form').requestSubmit()");
  const verifiedTask = await until(() => mainWindow.webContents.executeJavaScript("fetch('/tasks').then(r => r.json()).then(tasks => tasks.find(t => t.prompt === 'native release verification' && t.status === 'completed'))"), 'real verified native task');
  if (verifiedTask.result.results[0].outcome.output.words !== 3 || verifiedTask.result.results[0].verification.state !== 'VERIFIED') throw new Error('Native task outcome verification failed');
  report.taskExecuted = {taskId: verifiedTask.id, words: 3, verification: 'VERIFIED'};
  // Exercise the actual packaged visibility experience, not only the API schema.
  report.userVisibility = await mainWindow.webContents.executeJavaScript(`(async () => {
    const id = ${JSON.stringify(verifiedTask.id)};
    const timelineResponse = await fetch('/tasks/'+encodeURIComponent(id)+'/timeline');
    if (!timelineResponse.ok) throw new Error('Owner task timeline unavailable');
    const timeline = await timelineResponse.json();
    if (timeline.task_id !== id || !Array.isArray(timeline.events) || !timeline.events.length) {
      throw new Error('Native task did not persist indexed timeline events');
    }
    if (timeline.events.some(event => Object.keys(event).some(key => !['event_id','event_type','timestamp'].includes(key)))) {
      throw new Error('Timeline leaked fields outside event metadata');
    }
    const noticesResponse = await fetch('/notifications?limit=10');
    if (!noticesResponse.ok) throw new Error('Owner notification history unavailable');
    const notices = await noticesResponse.json();
    if (!Array.isArray(notices) || notices.some(event =>
      Object.keys(event).some(key => !['event_id','event_type','timestamp','task_id'].includes(key)))) {
      throw new Error('Notifications leaked event payloads');
    }
    return {persistedTaskTimeline:true,sanitizedNotifications:true,linkedEvents:timeline.events.length};
  })()`);
  await until(() => mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('.task-insights summary'))"), 'task timeline control');
  await mainWindow.webContents.executeJavaScript("document.querySelector('.task-insights summary').click()");
  await until(() => mainWindow.webContents.executeJavaScript(
    "Boolean(document.querySelector('.task-insights-panel')) && document.body.textContent.includes('What changed? Evidence report')"
  ), 'expanded timeline and evidence report');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).find(e=>['Home','Dashboard'].includes(e.textContent)).click()");
  await until(() => mainWindow.webContents.executeJavaScript(
    "document.body.textContent.includes('Needs your attention') && document.body.textContent.includes('Working now') && document.body.textContent.includes('Recently finished') && document.body.textContent.includes('Notifications')"
  ), 'beginner Home status sections');
  await mainWindow.webContents.executeJavaScript(
    "Array.from(document.querySelectorAll('button')).find(e=>e.textContent==='Computers & model health').click()");
  await until(() => mainWindow.webContents.executeJavaScript(
    "Boolean(document.querySelector('.health-panel')) && document.body.textContent.includes('CPU cores on this host')"
  ), 'computer and model health panel');
  report.userVisibility.homeSections = true;
  report.userVisibility.healthPanel = true;
  // Native UI acceptance: edit geometry, undo/redo, save and reopen.
  // Neither team membership nor reporting relationships may change.
  const mapBefore=await mainWindow.webContents.executeJavaScript("fetch('/hierarchy').then(r=>r.json())");
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).find(e=>e.textContent==='Swarm').click()");
  await until(()=>mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('[data-map-key=\\\"knight:local\\\"]')) && Array.from(document.querySelectorAll('.command-map button')).some(b=>b.textContent==='Edit layout'&&!b.disabled)"),'native command map and loaded layout');
  await mainWindow.webContents.executeJavaScript(`(()=>{
    const map=document.querySelector('.command-map');
    Array.from(map.querySelectorAll('button')).find(b=>b.textContent==='Edit layout').click();
    map.querySelector('[data-map-key="knight:local"]').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
  })()`);
  await until(()=>mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('.command-map-inspector input[type=number]'))"),'keyboard map position inspector');
  await mainWindow.webContents.executeJavaScript(`(()=>{
    const input=document.querySelector('.command-map-inspector input[type=number]');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,'320');
    input.dispatchEvent(new Event('input',{bubbles:true}));
  })()`);
  await until(()=>mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.command-map button')).some(b=>b.textContent==='Undo'&&!b.disabled)"),'layout edit retained');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.command-map button')).find(b=>b.textContent==='Undo').click()");
  await until(()=>mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.command-map button')).some(b=>b.textContent==='Redo'&&!b.disabled)"),'layout undo');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.command-map button')).find(b=>b.textContent==='Redo').click()");
  await until(()=>mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.command-map button')).some(b=>b.textContent==='Save layout'&&!b.disabled)"),'layout redo');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.command-map button')).find(b=>b.textContent==='Save layout').click()");
  const savedMap=await until(()=>mainWindow.webContents.executeJavaScript("fetch('/hierarchy/map-layout/network').then(r=>r.json()).then(data=>data.positions?.['knight:local']?.x===320?data:false)"),'persisted native layout');
  await until(()=>mainWindow.webContents.executeJavaScript("document.querySelector('.command-map').textContent.includes('Visual layout saved')"),'save confirmation');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.command-map button')).find(b=>b.textContent==='Team organizer').click()");
  await until(()=>mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('.command-map button[aria-pressed=true]')?.textContent==='Team organizer')"),'team view');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.command-map button')).find(b=>b.textContent==='Live work').click()");
  await until(()=>mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('.command-map button[aria-pressed=true]')?.textContent==='Live work')"),'work view');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.command-map button')).find(b=>b.textContent==='Network').click()");
  await until(()=>mainWindow.webContents.executeJavaScript("document.querySelector('[data-map-key=\\\"knight:local\\\"]')?.getAttribute('transform')?.startsWith('translate(320,')"),'saved position restored');
  const mapAfter=await mainWindow.webContents.executeJavaScript("fetch('/hierarchy').then(r=>r.json())");
  if(mapBefore.groups_version!==mapAfter.groups_version || mapBefore.topology.version!==mapAfter.topology.version)throw new Error('Visual layout unexpectedly changed organization');
  report.commandMap={views:3,layoutVersion:savedMap.version,undoRedo:true,positionRestored:true,organizationUnchanged:true};
  await capture(path.join(path.dirname(reportPath),'command-map.png'));

  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).find(e=>e.textContent==='Tasks').click()");
  await until(() => mainWindow.webContents.executeJavaScript(
    'Boolean(document.querySelector(\'textarea[aria-label="Task description"]\'))'
  ), 'task form restored after visibility check');

  report.missionWorkspace = await mainWindow.webContents.executeJavaScript(`(async () => {
    async function request(url, method='GET', body=null) {
      const response=await fetch(url,{method,headers:{'X-Kingdom-Request':'1','Content-Type':'application/json'},...(body?{body:JSON.stringify(body)}:{})});
      if(!response.ok)throw new Error('Mission workspace request failed: '+url);return response.json();
    }
    const input=document.querySelector('textarea[aria-label="Task description"]');
    if(input.maxLength!==500000||input.rows<12||!document.querySelector('input[type="file"][multiple]'))throw new Error('Large task editor missing');
    const policy=await request('/runtime/policy');
    if(![1,2,3,4,5].every(level=>policy.levels.some(item=>item.level===level)))throw new Error('Five autonomy levels missing');
    const upload=await fetch('/workspace/attachments?filename=native-test.txt',{method:'POST',headers:{'X-Kingdom-Request':'1','Content-Type':'application/octet-stream'},body:'native attachment round trip'});
    if(!upload.ok)throw new Error('Native attachment upload failed');const attachment=await upload.json();
    const retrieved=await fetch('/workspace/attachments/'+attachment.id+'/download').then(r=>r.text());
    if(retrieved!=='native attachment round trip')throw new Error('Native attachment retrieval differs');
    const mission=await request('/missions','POST',{plan:{title:'Native mission',objective:'Measure text with verified evidence',deliverables:['Verified text measurements'],steps:[{id:'measure',title:'Measure source',kind:'text_check',instructions:'native mission evidence',acceptance:'Three words measured with independent verification'}]}});
    await request('/runtime/policy','PUT',{level:4});
    await request('/missions/'+mission.id+'/approve','POST',{version:mission.version});
    return {fiveLevels:true,largeEditor:true,attachmentRoundtrip:true,missionId:mission.id};
  })()`);
  await until(() => mainWindow.webContents.executeJavaScript("fetch('/missions').then(r=>r.json()).then(items=>items.some(item=>item.plan.title==='Native mission'&&item.status==='completed'))"), 'verified native mission');
  report.missionWorkspace.missionVerified = true;
  fs.mkdirSync(path.dirname(reportPath), {recursive:true});
  await capture(path.join(path.dirname(reportPath),'mission-workspace.png'));
  // The first-run workspace deliberately hides advanced pages. Exercise the
  // same Settings control an owner uses before inspecting Governance.
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).find(e=>e.textContent==='Settings').click()");
  await until(() => mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.interface-mode-switch button')).some(e=>e.textContent==='Advanced')"), 'workspace view settings');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.interface-mode-switch button')).find(e=>e.textContent==='Advanced').click()");
  await until(() => mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).some(e=>e.textContent==='Governance')"), 'advanced navigation');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).find(e=>e.textContent==='Governance').click()");
  await until(() => mainWindow.webContents.executeJavaScript("document.querySelectorAll('input[name=autonomy]').length===6 && document.body.textContent.includes('Computer control')"), 'five levels and computer grants in native UI');
  await capture(path.join(path.dirname(reportPath),'governance.png'));
  await mainWindow.webContents.executeJavaScript("fetch('/runtime/policy',{method:'PUT',headers:{'X-Kingdom-Request':'1','Content-Type':'application/json'},body:JSON.stringify({level:3})}).then(r=>{if(!r.ok)throw new Error('Policy restore failed')})");
  report.portableMaps = await mainWindow.webContents.executeJavaScript(`(async () => {
    async function request(url, body) {
      const response = await fetch(url, body ? {method:'POST', headers:{'X-Kingdom-Request':'1','Content-Type':'application/json'}, body:JSON.stringify(body)} : {});
      if (!response.ok) throw new Error('Packaged map workflow failed');
      return response.json();
    }
    const profiles = await request('/profiles/preferences');
    if (!profiles.available.some(profile => profile.profile_id === 'developer')) throw new Error('Frozen profile catalog missing');
    const content = JSON.stringify({schema_version:'1.0',map_id:'native-smoke',capabilities:['product_research'],providers:[{provider_id:'openfoodfacts',capabilities:['product_research']}]});
    const preview = await request('/skillmaps/preview',{filename:'native-smoke.json',content});
    await request('/skillmaps/confirm',{preview_id:preview.preview_id,checksum:preview.checksum});
    const exported = await request('/skillmaps/native-smoke/export');
    const reimport = await request('/skillmaps/preview',{filename:exported.filename,content:exported.payload});
    if (preview.checksum !== exported.checksum || reimport.checksum !== exported.checksum) throw new Error('Native map roundtrip differs');
    return {catalogLoaded:true,roundtripEquivalent:true,checksum:exported.checksum};
  })()`);
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).find(e => e.textContent === 'Settings').click()");
  await until(() => mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('#appearance-mode')) && document.querySelector('.brand-mark')?.naturalWidth === 512"), 'packaged appearance settings and logo');
  const updateStatus = await mainWindow.webContents.executeJavaScript('window.kingdomDesktop.updates.status()');
  if (updateStatus.current !== app.getVersion()) throw new Error('Native update bridge version differs');
  await until(() => mainWindow.webContents.executeJavaScript("document.body.textContent.includes('Check desktop updates') && document.body.textContent.includes('Installed version:')"), 'native desktop update controls');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('section')).find(e=>e.querySelector('h2')?.textContent==='Desktop updates').scrollIntoView()");
  await capture(path.join(path.dirname(reportPath),'updates.png'));
  const startupStatus = await mainWindow.webContents.executeJavaScript("fetch('/auth/local/status',{method:'POST',headers:{'X-Kingdom-Request':'1'}}).then(r=>r.json())");
  if (startupStatus.passcode_enabled !== false) throw new Error('Passcode must be off by default');
  await until(() => mainWindow.webContents.executeJavaScript("document.body.textContent.includes('Passcode is off') && document.body.textContent.includes('Turn on passcode')"), 'optional startup passcode controls');
  report.startupAccess = {directDashboard:true,passcodeOffByDefault:true,optionalPasscodeSettings:true};
  report.desktopUpdates = { bridgeAvailable: true, settingsAvailable: true, supported: updateStatus.supported };
  await mainWindow.webContents.executeJavaScript("(() => {const select=document.querySelector('#appearance-mode'); select.value='light'; select.dispatchEvent(new Event('change',{bubbles:true}));})()");
  await until(() => mainWindow.webContents.executeJavaScript("document.documentElement.dataset.theme === 'light'"), 'applied light mode');
  mainWindow.webContents.reload();
  await until(() => !mainWindow.webContents.isLoading() && mainWindow.webContents.executeJavaScript("document.documentElement.dataset.theme === 'light' && document.querySelector('.brand-mark')?.naturalWidth === 512"), 'persisted native appearance');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).find(e => e.textContent === 'Settings').click()");
  await until(() => mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('#accessibility-scale'))"), 'native accessibility controls');
  for (const [id, value] of [['accessibility-contrast','high'],['accessibility-scale','200']]) {
    await mainWindow.webContents.executeJavaScript(`(() => {const select=document.getElementById(${JSON.stringify(id)}); select.value=${JSON.stringify(value)}; select.dispatchEvent(new Event('change',{bubbles:true}));})()`);
  }
  await until(() => mainWindow.webContents.executeJavaScript("document.documentElement.dataset.contrast === 'high' && document.documentElement.dataset.largeDisplay === 'true' && document.documentElement.scrollWidth <= document.documentElement.clientWidth"), 'native high contrast and 200 percent layout');
  await until(() => mainWindow.webContents.executeJavaScript("fetch('/preferences/accessibility').then(r => {if(!r.ok) throw new Error('Owner preference read failed');return r.json()}).then(p => p.preferences?.scale === 200 && p.preferences?.contrast === 'high')"), 'durable native accessibility preferences');
  mainWindow.webContents.reload();
  await until(() => !mainWindow.webContents.isLoading() && mainWindow.webContents.executeJavaScript("document.documentElement.dataset.contrast === 'high' && document.documentElement.dataset.largeDisplay === 'true' && Boolean(document.querySelector('.badge-online'))"), 'accessibility after native reload');
  report.accessibility = {highContrastApplied:true,scale200Applied:true,noHorizontalOverflow:true,ownerPreferencesSaved:true,persistedAfterReload:true};
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).find(e => e.textContent === 'Settings').click()");
  await until(() => mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('.appearance-settings'))"), 'appearance reset page');
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('button')).find(e => e.textContent === 'Reset appearance').click()");
  await until(() => mainWindow.webContents.executeJavaScript("document.documentElement.dataset.theme === 'dark'"), 'restored royal appearance');
  report.appearance = {logoLoaded:true,lightModeApplied:true,persistedAfterReload:true,resetVerified:true};
  await mainWindow.webContents.executeJavaScript("Array.from(document.querySelectorAll('.sidebar-item')).find(e => e.textContent === 'Dashboard').click()");
  await until(() => mainWindow.webContents.executeJavaScript("Boolean(document.querySelector('.card-value')) && document.body.textContent.includes('Last synchronized at')"), 'dashboard before evidence capture');
  report.dashboardLoaded = true;
  report.profilePersisted = Boolean(loadSavedProfile());
  report.version = apiVersion.version;
  report.realtimeConnected = true;
  report.runtimeStarted = true;
  report.platform = process.platform;
  report.arch = process.arch;
  fs.mkdirSync(path.dirname(reportPath), {recursive: true});
  fs.writeFileSync(reportPath, JSON.stringify(report, null, 2));
  await capture(reportPath.replace(/\.json$/, '.png'));
  await mainWindow.webContents.executeJavaScript("fetch('/stop', {method: 'POST', headers: {'X-Kingdom-Request': '1'}}).then(r => {if (!r.ok) throw new Error('Runtime stop failed'); return r.json()})");
  await until(() => mainWindow.webContents.executeJavaScript("fetch('/status').then(r => r.json()).then(s => !s.running && !s.scheduler_running)"), 'stopped scheduler');
  report.runtimeStopped = true;
  fs.writeFileSync(reportPath, JSON.stringify(report, null, 2));
}

module.exports = {
  createWindow,
  createSetupWindow,
  validateProfile,
  loadInstallCatalog,
  loadSavedProfile
};
