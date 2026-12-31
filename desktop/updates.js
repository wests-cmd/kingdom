// Owner-initiated Windows upgrades. User data lives outside the application directory.
const https = require('https');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { pipeline } = require('stream/promises');
const { Transform } = require('stream');
const { spawn } = require('child_process');
const RELEASES = 'https://api.github.com/repos/wests-cmd/kingdom/releases/latest';
const HOSTS = new Set(['api.github.com', 'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com']);
const MAX_INSTALLER = 512 * 1024 * 1024;
function detectPlatformTarget(platform = process.platform, env = process.env) { if (platform === 'win32') return 'win32'; if (platform === 'linux' && typeof env?.APPIMAGE === 'string' && env.APPIMAGE.trim().length > 0) return 'linux-appimage'; return null; }

function version(value) {
  if (!/^\d+\.\d+\.\d+$/.test(value)) throw new Error('Unsupported release version');
  return value.split('.').map(Number);
}
function newer(a, b) {
  const x = version(a), y = version(b);
  for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] > y[i];
  return false;
}
function candidate(release, current, target = 'win32') {
  const latest = String(release.tag_name || '').replace(/^v/, '');
  version(latest);
  if (release.draft || release.prerelease) throw new Error('Only published stable releases can be installed');
  if (!newer(latest, current)) return { available: false, current, latest };
  const name = target === 'linux-appimage' ? `Kingdom-${latest}.AppImage` : `Kingdom-Setup-${latest}.exe`;
  const asset = release.assets?.find(item => item.name === name);
  const url = `https://github.com/wests-cmd/kingdom/releases/download/v${latest}/${name}`;
  if (!asset || asset.browser_download_url !== url || !/^sha256:[a-f0-9]{64}$/.test(asset.digest || '') ||
      !Number.isSafeInteger(asset.size) || asset.size <= 0 || asset.size > MAX_INSTALLER) {
    throw new Error('Release has no checksum-verified Windows installer');
  }
  return { available: true, current, latest, name, url, size: asset.size, sha256: asset.digest.slice(7), target };
}
function request(url, redirects = 0) {
  const target = new URL(url);
  if (target.protocol !== 'https:' || !HOSTS.has(target.hostname) || target.username || target.password || redirects > 5) {
    return Promise.reject(new Error('Untrusted update download'));
  }
  return new Promise((resolve, reject) => {
    const req = https.get(target, { headers: { 'User-Agent': 'Kingdom-desktop-updates', Accept: 'application/vnd.github+json' } }, res => {
      if ([301, 302, 303, 307, 308].includes(res.statusCode)) {
        res.resume();
        request(new URL(res.headers.location, target).href, redirects + 1).then(resolve, reject);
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
} function linuxAppImageHandoffScript(pid, downloaded, targetPath, digest, latest, receipt) { if (!Number.isSafeInteger(pid) || pid <= 0) throw new Error('Invalid process identity'); version(latest); if (!/^[a-f0-9]{64}$/.test(String(digest || ''))) throw new Error('Invalid update digest'); if (typeof downloaded !== 'string' || !downloaded || typeof targetPath !== 'string' || !targetPath || typeof receipt !== 'string' || !receipt) throw new Error('Invalid update path'); const q = text => "'" + String(text).replace(/'/g, "'\\''") + "'"; return ['#!/bin/sh','set -eu',`PID=${pid}`,`SRC=${q(downloaded)}`,`DST=${q(targetPath)}`,`DIGEST=${q(digest)}`,`LATEST=${q(latest)}`,`RECEIPT=${q(receipt)}`,'STAGED="${DST}.new.$$"','BAK="${DST}.bak"','RECEIPT_TMP="${RECEIPT}.$$.tmp"','write_receipt() {','  printf \'{"success":%s,"version":"%s"}\\n\' "$1" "$LATEST" > "$RECEIPT_TMP"','  mv -f "$RECEIPT_TMP" "$RECEIPT"','}','WAITED=0','while kill -0 "$PID" 2>/dev/null && [ "$WAITED" -lt 90 ]; do','  sleep 1','  WAITED=$((WAITED + 1))','done','ACTUAL=$(sha256sum "$SRC" | awk \'{print $1}\')','if [ "$ACTUAL" != "$DIGEST" ]; then','  write_receipt false','  exit 1','fi','cp -f "$SRC" "$STAGED"','chmod 0755 "$STAGED"','if [ -f "$DST" ]; then cp -f "$DST" "$BAK"; fi','if ! mv -f "$STAGED" "$DST"; then','  rm -f "$STAGED"','  write_receipt false','  exit 1','fi','rm -f "$SRC"','write_receipt true','nohup "$DST" >/dev/null 2>&1 &',''].join('\n'); } function launchLinuxHandoff(scriptPath) { const child = spawn('/bin/sh', [scriptPath], { detached: true, stdio: 'ignore' }); child.unref(); return Promise.resolve(); }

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
  constructor(app) {
    this.app = app; this.ready = null; this.busy = false; this.installing = false; this.target = detectPlatformTarget();
    this.directory = path.join(app.getPath('userData'), 'updates');
    try {
      const saved = JSON.parse(fs.readFileSync(path.join(this.directory, 'ready.json'), 'utf8'));
      const update = candidate({tag_name: `v${saved.latest}`, assets: [{name: saved.name, browser_download_url: saved.url, size: saved.size, digest: `sha256:${saved.sha256}`}]}, app.getVersion(), this.target || saved.target || 'win32');
      if (update.available && fs.existsSync(path.join(this.directory, update.name))) this.ready = { update, file: path.join(this.directory, update.name) };
    } catch { /* Missing or invalid cache is never executable. */ }
  }
  status() {
    let previous = null;
    try { const result = JSON.parse(fs.readFileSync(path.join(this.directory, 'result.json'), 'utf8').replace(/^\uFEFF/, ''));
      if (typeof result.success === 'boolean') previous = { success: result.success, message: result.success ? 'The previous desktop upgrade completed.' : 'The previous upgrade could not finish. Your data is retained; download and retry the update.' };
    } catch { /* No previous attempt. */ }
    return { current: this.app.getVersion(), supported: Boolean(this.target && this.app.isPackaged),
      ready: this.ready ? { latest: this.ready.update.latest } : null, previous };
  }
  async check() {
    if (!this.status().supported) return { ...this.status(), available: false, reason: 'Native in-app upgrades currently support installed Windows and Linux AppImage desktops. Compatible UI updates work separately below.' };
    const response = await request(RELEASES); let bytes = 0, chunks = [];
    for await (const chunk of response) { bytes += chunk.length; if (bytes > 2 * 1024 * 1024) { response.destroy(); throw new Error('Release metadata exceeds limits'); } chunks.push(chunk); }
    return candidate(JSON.parse(Buffer.concat(chunks)), this.app.getVersion(), this.target || 'win32');
  }
  async download() {
    if (this.busy) throw new Error('An update download is already running');
    this.busy = true;
    let temporary;
    try {
      const update = await this.check();
      if (!update.available) throw new Error('No newer Windows release is available');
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
    if (this.installing || this.busy) throw new Error('An update operation is already running');
    if (!this.status().supported || !this.ready) throw new Error('Download and verify an update first');
    this.installing = true;
    try {
    await verifyFile(this.ready.file, this.ready.update);
    const receipt = path.join(this.directory, 'result.json'); if (this.target === 'linux-appimage') { const script = linuxAppImageHandoffScript(process.pid, this.ready.file, process.env.APPIMAGE, this.ready.update.sha256, this.ready.update.latest, receipt); const scriptPath = path.join(this.directory, 'handoff.sh'); fs.writeFileSync(scriptPath, script, { mode: 0o700 }); await launchLinuxHandoff(scriptPath); } else { const script = handoffScript(process.pid, this.ready.file, this.app.getPath('exe'), this.ready.update.sha256, this.ready.update.latest, receipt); await launchHandoff(script, receipt); }
     this.app.quit(); return { restarting: true };
    } catch (error) { this.installing = false; throw error; }
  }
}
module.exports = { DesktopUpdates, candidate, newer, verifyFile, handoffScript, launchHandoff, linuxAppImageHandoffScript, launchLinuxHandoff, detectPlatformTarget };
