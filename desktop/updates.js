// Owner-initiated Windows upgrades. User data lives outside the application directory.
const https = require('https');
const tls = require('tls');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { pipeline } = require('stream/promises');
const { Transform } = require('stream');
const { spawn } = require('child_process');
const RELEASES = 'https://api.github.com/repos/wests-cmd/kingdom/releases/latest';
const HOSTS = new Set(['api.github.com', 'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com']);
const MAX_INSTALLER = 512 * 1024 * 1024;

let updateTrust;
function getUpdateTrust() {
  if (!updateTrust) {
    const roots = tls.rootCertificates;
    if (!Array.isArray(roots) || roots.length === 0) throw new Error('Bundled TLS roots unavailable');
    const ca = Object.freeze([...roots]);
    const agent = new https.Agent({ca, rejectUnauthorized: true, minVersion: 'TLSv1.2', keepAlive: false});
    updateTrust = Object.freeze({ca, agent});
  }
  return updateTrust;
}

function version(value) {
  if (!/^\d+\.\d+\.\d+$/.test(value)) throw new Error('Unsupported release version');
  return value.split('.').map(Number);
}
const RELEASE_CHANNELS = new Set(['development', 'preview', 'stable']);
function legacyStableVersion(value) {
  try {
    const [major, minor] = version(value);
    return major < 1 || (major === 1 && minor < 3);
  } catch { return false; }
}
function releaseChannelFromResources(isPackaged, resourcesPath, appVersion) {
  if (!isPackaged) return 'development';
  if (typeof resourcesPath !== 'string' || !resourcesPath || typeof appVersion !== 'string') return 'unknown';
  try {
    const manifest = JSON.parse(fs.readFileSync(path.join(resourcesPath, 'bin', 'kingdom-release.json'), 'utf8'));
    if (manifest.version !== appVersion) return 'unknown';
    if (Object.prototype.hasOwnProperty.call(manifest, 'release_channel')) {
      return RELEASE_CHANNELS.has(manifest.release_channel) ? manifest.release_channel : 'unknown';
    }
    // Preserve published v1.2.x stable installs; unknown v1.3+ builds fail closed.
    return legacyStableVersion(manifest.version) ? 'stable' : 'unknown';
  } catch { return 'unknown'; }
}
function configureUserDataPath(app, releaseChannel, preserveSmokeDirectory = false) {
  if (!app || typeof app.getPath !== 'function' || typeof app.setPath !== 'function') return null;
  if (preserveSmokeDirectory || releaseChannel === 'stable') return app.getPath('userData');
  const channel = RELEASE_CHANNELS.has(releaseChannel) ? releaseChannel : 'unknown';
  const appData = app.getPath('appData');
  if (typeof appData !== 'string' || !appData) throw new Error('Application data directory is unavailable');
  const target = path.join(appData, `Kingdom-${channel[0].toUpperCase()}${channel.slice(1)}`);
  app.setPath('userData', target);
  return target;
}
function newer(a, b) {
  const x = version(a), y = version(b);
  for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] > y[i];
  return false;
}
function candidate(release, current) {
  const latest = String(release.tag_name || '').replace(/^v/, '');
  version(latest);
  if (release.draft || release.prerelease) throw new Error('Only published stable releases can be installed');
  if (!newer(latest, current)) return { available: false, current, latest };
  const name = `Kingdom-Setup-${latest}.exe`;
  const asset = release.assets?.find(item => item.name === name);
  const url = `https://github.com/wests-cmd/kingdom/releases/download/v${latest}/${name}`;
  if (!asset || asset.browser_download_url !== url || !/^sha256:[a-f0-9]{64}$/.test(asset.digest || '') ||
      !Number.isSafeInteger(asset.size) || asset.size <= 0 || asset.size > MAX_INSTALLER) {
    throw new Error('Release has no checksum-verified Windows installer');
  }
  return { available: true, current, latest, name, url, size: asset.size, sha256: asset.digest.slice(7) };
}
function request(url, redirects = 0) {
  let target;
  try { target = new URL(url); }
  catch { return Promise.reject(new Error('Untrusted update download')); }
  if (target.protocol !== 'https:' || !HOSTS.has(target.hostname) ||
      (target.port && target.port !== '443') || target.username || target.password ||
      target.hash || !Number.isSafeInteger(redirects) || redirects < 0 || redirects > 5) {
    return Promise.reject(new Error('Untrusted update download'));
  }
  let trust;
  try { trust = getUpdateTrust(); }
  catch { return Promise.reject(new Error('Update TLS trust unavailable')); }
  return new Promise((resolve, reject) => {
    const req = https.get(target, {
      agent: trust.agent,
      ca: trust.ca,
      rejectUnauthorized: true,
      minVersion: 'TLSv1.2',
      headers: { 'User-Agent': 'Kingdom-desktop-updates', Accept: 'application/vnd.github+json' },
    }, res => {
      if ([301, 302, 303, 307, 308].includes(res.statusCode)) {
        const location = res.headers.location;
        res.resume();
        if (typeof location !== 'string' || !location) {
          reject(new Error('Invalid update redirect'));
          return;
        }
        let redirected;
        try { redirected = new URL(location, target); }
        catch {
          reject(new Error('Invalid update redirect'));
          return;
        }
        request(redirected.href, redirects + 1).then(resolve, reject);
      } else if (res.statusCode === 200) resolve(res);
      else { res.resume(); reject(new Error(`Update server returned HTTP ${res.statusCode}`)); }
    });
    req.setTimeout(30000, () => req.destroy(new Error('Update download timed out')));
    req.on('error', reject);
  });
}
async function verifyFile(file, update) {
  if (fs.statSync(file).size !== update.size) throw new Error('Downloaded installer size differs');
  const digest = crypto.createHash('sha256');
  for await (const chunk of fs.createReadStream(file)) digest.update(chunk);
  if (digest.digest('hex') !== update.sha256) throw new Error('Downloaded installer checksum differs');
}
function handoffScript(pid, installer, executable, digest, latest, receipt) {
  const quote = text => "'" + text.replace(/'/g, "''") + "'";
  if (!Number.isSafeInteger(pid) || pid <= 0) throw new Error('Invalid process identity');
  version(latest);
  return `$ErrorActionPreference='Stop'\nImport-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Utility')\nImport-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Management')\n` +
    `function Save-Receipt($record) { $receiptTemporary=${quote(receipt)}+'.'+$PID+'.tmp'; $record | ConvertTo-Json | Set-Content -LiteralPath $receiptTemporary -Encoding UTF8; Move-Item -LiteralPath $receiptTemporary -Destination ${quote(receipt)} -Force }\ntry {\n` +
    `if (Get-Process -Id ${pid} -ErrorAction SilentlyContinue) { Wait-Process -Id ${pid} -Timeout 90 }\n` +
    `if ((Get-FileHash -LiteralPath ${quote(installer)} -Algorithm SHA256).Hash.ToLowerInvariant() -ne ${quote(digest)}) { throw 'Installer checksum changed' }\n` +
    `$result=Start-Process -FilePath ${quote(installer)} -ArgumentList @('/S',${quote('/D=' + path.dirname(executable))}) -WindowStyle Hidden -Wait -PassThru\n` +
    `$result.WaitForExit();$result.Refresh()\n` +
    `if ($null -ne $result.ExitCode -and $result.ExitCode -ne 0) { throw 'Kingdom upgrade failed' }\n` +
    `$deadline=(Get-Date).AddSeconds(90)\n` +
    `do { $installed=if(Test-Path -LiteralPath ${quote(executable)}){(Get-Item -LiteralPath ${quote(executable)}).VersionInfo.ProductVersion}else{''}; if($installed -eq ${quote(latest)} -or $installed -eq ${quote(latest + '.0')}){break}; Start-Sleep -Seconds 1 } while((Get-Date) -lt $deadline)\n` +
    `if($installed -ne ${quote(latest)} -and $installed -ne ${quote(latest + '.0')}){throw 'Installed version could not be verified'}\n` +
    `Save-Receipt @{success=$true;version=${quote(latest)}}\n` +
    `Remove-Item -LiteralPath ${quote(installer)} -ErrorAction SilentlyContinue\n` +
    `} catch { Save-Receipt @{success=$false;version=${quote(latest)};diagnostic=$_.Exception.Message;message='The upgrade could not finish. Your data is retained. Retry the update.'} } finally { if(-not (Get-Process -Id ${pid} -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath ${quote(executable)})){ $reopened=Start-Process -FilePath ${quote(executable)} -PassThru; $record=Get-Content -LiteralPath ${quote(receipt)} -Raw | ConvertFrom-Json; $record | Add-Member -NotePropertyName reopenedPID -NotePropertyValue $reopened.Id -Force; Save-Receipt $record } }\n`;
}
// PowerShell exits without executing an encoded command when Windows starts it
// with Node's DETACHED_PROCESS flag. A short-lived bootstrap uses Windows'
 // Start-Process instead, which gives the hidden helper a working process context.
function launchHandoff(script, receipt) {
  const quote = value => "\x27" + value.replace(/\x27/g, "\x27\x27") + "\x27";
  const encoded = Buffer.from(script, 'utf16le').toString('base64');
  const bootstrap = "$ErrorActionPreference='Stop'; Start-Process -FilePath powershell.exe -WindowStyle Hidden -RedirectStandardOutput " + quote(receipt + ".out.log") + " -RedirectStandardError " + quote(receipt + ".err.log") + " -ArgumentList @('-NoProfile','-NonInteractive','-EncodedCommand','" + encoded + "')";
  return new Promise((resolve, reject) => {
    const child = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-EncodedCommand', Buffer.from(bootstrap, 'utf16le').toString('base64')], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    child.stdout.resume(); child.stderr.resume();
    child.once('error', reject);
    child.once('exit', code => { child.stdout.destroy(); child.stderr.destroy(); code === 0 ? resolve() : reject(new Error('Could not start the update helper')); });
  });
}
class DesktopUpdates {
  constructor(app, releaseChannel = 'unknown') {
    this.app = app;
    this.releaseChannel = RELEASE_CHANNELS.has(releaseChannel) ? releaseChannel : 'unknown';
    this.ready = null; this.busy = false; this.installing = false;
    this.directory = path.join(app.getPath('userData'), 'updates');
    if (this.releaseChannel !== 'stable') return;
    try {
      const saved = JSON.parse(fs.readFileSync(path.join(this.directory, 'ready.json'), 'utf8'));
      const update = candidate({tag_name: `v${saved.latest}`, assets: [{name: saved.name, browser_download_url: saved.url, size: saved.size, digest: `sha256:${saved.sha256}`}]}, app.getVersion());
      if (update.available && fs.existsSync(path.join(this.directory, update.name))) this.ready = { update, file: path.join(this.directory, update.name) };
    } catch { /* Missing or invalid cache is never executable. */ }
  }
  status() {
    let previous = null;
    if (this.releaseChannel === 'stable') {
      try { const result = JSON.parse(fs.readFileSync(path.join(this.directory, 'result.json'), 'utf8').replace(/^\uFEFF/, ''));
        if (typeof result.success === 'boolean') previous = { success: result.success, message: result.success ? 'The previous desktop upgrade completed.' : 'The previous upgrade could not finish. Your data is retained; download and retry the update.' };
      } catch { /* No previous attempt. */ }
    }
    const supported = this.releaseChannel === 'stable' && process.platform === 'win32' && this.app.isPackaged;
    const reason = this.releaseChannel !== 'stable'
      ? `Stable in-app updates are disabled for ${this.releaseChannel} builds.`
      : supported ? null : 'Native in-app upgrades currently support installed Windows desktops. Compatible UI updates work separately below.';
    return { current: this.app.getVersion(), releaseChannel: this.releaseChannel, supported,
      ready: this.releaseChannel === 'stable' && this.ready ? { latest: this.ready.update.latest } : null, previous, reason };
  }
  async check() {
    const status = this.status();
    if (this.releaseChannel !== 'stable' || !status.supported) return { ...status, available: false, reason: status.reason };
    const response = await request(RELEASES); let bytes = 0, chunks = [];
    for await (const chunk of response) { bytes += chunk.length; if (bytes > 2 * 1024 * 1024) { response.destroy(); throw new Error('Release metadata exceeds limits'); } chunks.push(chunk); }
    return candidate(JSON.parse(Buffer.concat(chunks)), this.app.getVersion());
  }
  async download() {
    if (this.busy) throw new Error('An update download is already running');
    this.busy = true;
    let temporary;
    try {
      const update = await this.check();
      if (!update.available) throw new Error(update.reason || 'No newer Windows release is available');
      const directory = this.directory; fs.mkdirSync(directory, { recursive: true });
      const file = path.join(directory, update.name); temporary = file + '.part';
      const response = await request(update.url); let bytes = 0;
      const bound = new Transform({ transform(chunk, encoding, callback) { bytes += chunk.length; callback(bytes > update.size ? new Error('Installer exceeds its published size') : null, chunk); } });
      await pipeline(response, bound, fs.createWriteStream(temporary, { mode: 0o600 }));
      await verifyFile(temporary, update); fs.renameSync(temporary, file);
      fs.writeFileSync(path.join(directory, 'ready.json'), JSON.stringify(update), { mode: 0o600 });
      this.ready = { update, file }; return this.status();
    } finally { this.busy = false; if (temporary && fs.existsSync(temporary)) fs.unlinkSync(temporary); }
  }
  async install() {
    if (this.releaseChannel !== 'stable') throw new Error('Stable in-app updates are disabled for non-stable builds');
    if (this.installing || this.busy) throw new Error('An update operation is already running');
    if (!this.status().supported || !this.ready) throw new Error('Download and verify an update first');
    this.installing = true;
    try {
    await verifyFile(this.ready.file, this.ready.update);
    const script = handoffScript(process.pid, this.ready.file, this.app.getPath('exe'), this.ready.update.sha256, this.ready.update.latest, path.join(this.directory, 'result.json'));
    await launchHandoff(script, path.join(this.directory, 'result.json')); this.app.quit(); return { restarting: true };
    } catch (error) { this.installing = false; throw error; }
  }
}
module.exports = { DesktopUpdates, candidate, newer, verifyFile, handoffScript, launchHandoff, releaseChannelFromResources, configureUserDataPath, request, getUpdateTrust };
