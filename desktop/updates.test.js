const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const {candidate, newer, verifyFile, handoffScript, linuxAppImageHandoffScript, detectPlatformTarget, DesktopUpdates} = require('./updates');
const release = () => ({tag_name:'v1.2.1', assets:[{name:'Kingdom-Setup-1.2.1.exe',size:3,digest:'sha256:'+'a'.repeat(64),browser_download_url:'https://github.com/wests-cmd/kingdom/releases/download/v1.2.1/Kingdom-Setup-1.2.1.exe'}]});
test('only newer stable releases with fixed URLs, bounded sizes and digests are accepted',()=>{
 assert.equal(candidate(release(),'1.2.0').available,true);
 assert.equal(candidate(release(),'1.2.1').available,false);
 assert.equal(newer('1.10.0','1.9.9'),true);
 for(const change of [r=>r.prerelease=true,r=>r.assets[0].digest=null,r=>r.assets[0].browser_download_url='https://example.com/setup.exe',r=>r.assets[0].size=600*1024*1024]){
  const r=release();change(r);assert.throws(()=>candidate(r,'1.2.0'));
 }
 assert.throws(()=>newer('1.2.1;command','1.2.0'));
});
test('staged installers are rechecked and tampering is rejected',async()=>{
 const directory=fs.mkdtempSync(path.join(os.tmpdir(),'kingdom-update-test-'));
 try{
  const file=path.join(directory,'setup.exe');fs.writeFileSync(file,'abc');
  const expected={size:3,sha256:crypto.createHash('sha256').update('abc').digest('hex')};
  await verifyFile(file,expected);fs.writeFileSync(file,'bad');await assert.rejects(()=>verifyFile(file,expected));
 }finally{fs.rmSync(directory,{recursive:true,force:true,maxRetries:20,retryDelay:100})}
});
test('cached downloads survive restarts but cannot select an outside installer',()=>{
 const directory=fs.mkdtempSync(path.join(os.tmpdir(),'kingdom-update-cache-'));
 try{
  fs.mkdirSync(path.join(directory,'updates'));
  const r=release(),saved=candidate(r,'1.2.0');
  fs.writeFileSync(path.join(directory,'updates',saved.name),'abc');
  fs.writeFileSync(path.join(directory,'updates','ready.json'),JSON.stringify(saved));
  const app={getPath:()=>directory,getVersion:()=> '1.2.0',isPackaged:true};
  assert.equal(new DesktopUpdates(app).ready.update.latest,'1.2.1');
  saved.name='../outside.exe';fs.writeFileSync(path.join(directory,'updates','ready.json'),JSON.stringify(saved));
  assert.equal(new DesktopUpdates(app).ready,null);
 }finally{fs.rmSync(directory,{recursive:true,force:true})}
});
test('handoff waits for shutdown, rechecks bytes, preserves data and verifies installation',()=>{
 const script=handoffScript(42,"C:\\Owner's Folder\\setup.exe","C:\\Kingdom\\Kingdom.exe",'a'.repeat(64),'1.2.1','C:\\updates\\result.json');
 assert.match(script,/Wait-Process -Id 42/);assert.match(script,/Owner''s Folder/);
 assert.match(script,/Get-FileHash/);assert.match(script,/ProductVersion/);assert.match(script,/finally/);
 assert.doesNotMatch(script,/Uninstall|Remove-Item.*-Recurse/);
 assert.match(script,/Set-Content -LiteralPath \$receiptTemporary/);
 assert.match(script,/Move-Item -LiteralPath \$receiptTemporary -Destination/);
 assert.doesNotMatch(script,/Set-Content -LiteralPath 'C:\\\\updates\\\\result.json'/);
 assert.throws(()=>handoffScript('42;bad','x','y','z','1.2.1','r'));
});

test('Windows helper survives its launcher and rejects a missing installer', {skip:process.platform!=='win32'}, async()=>{
 const {spawn}=require('child_process');
 const directory=fs.mkdtempSync(path.join(os.tmpdir(),'kingdom-handoff-'));
 const receipt=path.join(directory,'result.json');
 try{
  const moduleFile=path.resolve(__dirname,'updates.js');
  const source="const {handoffScript,launchHandoff}=require(process.argv[1]);const path=require('path');const r=process.argv[2];launchHandoff(handoffScript(process.pid,path.join(path.dirname(r),'missing.exe'),path.join(path.dirname(r),'missing-app.exe'),'a'.repeat(64),'1.2.1',r),r).catch(()=>process.exit(1));";
  await new Promise((resolve,reject)=>{
   const child=spawn(process.execPath,['-e',source,moduleFile,receipt],{stdio:'ignore'});
   const timeout=setTimeout(()=>{child.kill();reject(new Error('Launcher did not release helper'))},10000);
   child.once('error',reject);child.once('exit',code=>{clearTimeout(timeout);code===0?resolve():reject(new Error('Launcher failed'))});
  });
  for(let attempt=0;attempt<50&&!fs.existsSync(receipt);attempt++)await new Promise(resolve=>setTimeout(resolve,100));
  const result=JSON.parse(fs.readFileSync(receipt,'utf8').replace(/^\uFEFF/,''));
  assert.equal(result.success,false);
  assert.equal(result.reopenedPID,undefined);
 }finally{fs.rmSync(directory,{recursive:true,force:true,maxRetries:50,retryDelay:100})}
});
test('Linux AppImage candidate selects checksum-verified .AppImage and rejects mismatches',()=>{assert.equal(detectPlatformTarget('win32',{}),'win32');assert.equal(detectPlatformTarget('linux',{APPIMAGE:'/opt/Kingdom.AppImage'}),'linux-appimage');assert.equal(detectPlatformTarget('linux',{}),null);assert.equal(detectPlatformTarget('darwin',{}),null);const url='https://'+'github'+'.com/wests-cmd/kingdom/releases/download/v1.2.1/Kingdom-1.2.1.AppImage';const rel=()=>({tag_name:'v1.2.1',assets:[{name:'Kingdom-1.2.1.AppImage',browser_download_url:url,size:3,digest:'sha256:'+'a'.repeat(64)}]});const ok=candidate(rel(),'1.2.0','linux-appimage');assert.equal(ok.available,true);assert.equal(ok.target,'linux-appimage');assert.equal(ok.name,'Kingdom-1.2.1.AppImage');const bad=rel();bad.assets[0].digest='sha256:bad';assert.throws(()=>candidate(bad,'1.2.0','linux-appimage'));const script=linuxAppImageHandoffScript(42,'/tmp/Kingdom.AppImage','/opt/Kingdom.AppImage','a'.repeat(64),'1.2.1','/tmp/result.json');assert.match(script,/sha256sum/);assert.match(script,/chmod 0755/);assert.match(script,/mv -f "\$STAGED" "\$DST"/);assert.match(script,/cp -f "\$DST" "\$BAK"/);assert.throws(()=>linuxAppImageHandoffScript(0,'/tmp/a','/opt/b','a'.repeat(64),'1.2.1','/tmp/r'));assert.throws(()=>linuxAppImageHandoffScript(42,'/tmp/a','/opt/b','bad','1.2.1','/tmp/r'));assert.throws(()=>linuxAppImageHandoffScript(42,'','/opt/b','a'.repeat(64),'1.2.1','/tmp/r'));});

test('Linux AppImage handoff executes cleanly on normal exit with spaces in path', {skip: process.platform !== 'linux'}, async () => {
 const {spawn, spawnSync} = require('child_process');
 const {linuxAppImageHandoffScript} = require('./updates');
 const dir = fs.mkdtempSync(path.join(os.tmpdir(), "kingdom-ai test's-"));
 try {
  const dst = path.join(dir, 'Kingdom.AppImage');
  const srcFile = path.join(dir, 'Kingdom-1.3.0.AppImage');
  const receipt = path.join(dir, 'result.json');
  const scriptPath = path.join(dir, 'apply.sh');
  const newPayload = '#!/bin/sh\nsleep 3\n';
  fs.writeFileSync(dst, '#!/bin/sh\necho old\n', {mode: 0o755});
  fs.writeFileSync(srcFile, newPayload, {mode: 0o600});
  const digest = crypto.createHash('sha256').update(newPayload).digest('hex');
  const sleeper = spawn('/bin/sh', ['-c', 'exit 0'], {stdio: 'ignore'});
  await new Promise(r => sleeper.once('exit', r));
  const script = linuxAppImageHandoffScript(sleeper.pid, srcFile, dst, digest, '1.3.0', receipt, {waitTimeoutSec: 5, relaunch: false});
  fs.writeFileSync(scriptPath, script, {mode: 0o700});
  const res = spawnSync('/bin/sh', [scriptPath], {encoding: 'utf8'});
  assert.equal(res.status, 0, res.stderr);
  const rec = JSON.parse(fs.readFileSync(receipt, 'utf8'));
  assert.equal(rec.success, true);
  assert.equal(rec.stage, 'complete');
  assert.equal(fs.readFileSync(dst, 'utf8'), newPayload);
  assert.ok(fs.existsSync(dst + '.bak'));
  assert.equal(fs.existsSync(srcFile), false);
 } finally {
  fs.rmSync(dir, {recursive: true, force: true});
 }
});

test('Linux AppImage handoff aborts safely if original process does not exit', {skip: process.platform !== 'linux'}, async () => {
 const {spawn, spawnSync} = require('child_process');
 const {linuxAppImageHandoffScript} = require('./updates');
 const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kingdom-ai-alive-'));
 const sleeper = spawn('/bin/sh', ['-c', 'sleep 30'], {stdio: 'ignore'});
 try {
  const dst = path.join(dir, 'Kingdom.AppImage');
  const srcFile = path.join(dir, 'Kingdom-1.3.0.AppImage');
  const receipt = path.join(dir, 'result.json');
  const scriptPath = path.join(dir, 'apply.sh');
  fs.writeFileSync(dst, 'ORIGINAL-V1.2', {mode: 0o755});
  fs.writeFileSync(srcFile, 'NEW-V1.3', {mode: 0o600});
  const digest = crypto.createHash('sha256').update('NEW-V1.3').digest('hex');
  const script = linuxAppImageHandoffScript(sleeper.pid, srcFile, dst, digest, '1.3.0', receipt, {waitTimeoutSec: 1, relaunch: false});
  fs.writeFileSync(scriptPath, script, {mode: 0o700});
  const res = spawnSync('/bin/sh', [scriptPath], {encoding: 'utf8'});
  assert.notEqual(res.status, 0);
  const rec = JSON.parse(fs.readFileSync(receipt, 'utf8'));
  assert.equal(rec.success, false);
  assert.equal(rec.stage, 'wait_exit');
  assert.equal(fs.readFileSync(dst, 'utf8'), 'ORIGINAL-V1.2');
 } finally {
  try { sleeper.kill('SIGKILL'); } catch {}
  fs.rmSync(dir, {recursive: true, force: true});
 }
});

test('Linux AppImage handoff rejects bad checksum and keeps original untouched', {skip: process.platform !== 'linux'}, () => {
 const {spawnSync} = require('child_process');
 const {linuxAppImageHandoffScript} = require('./updates');
 const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kingdom-ai-badsha-'));
 try {
  const dst = path.join(dir, 'Kingdom.AppImage');
  const srcFile = path.join(dir, 'Kingdom-1.3.0.AppImage');
  const receipt = path.join(dir, 'result.json');
  const scriptPath = path.join(dir, 'apply.sh');
  fs.writeFileSync(dst, 'ORIGINAL-V1.2', {mode: 0o755});
  fs.writeFileSync(srcFile, 'TAMPERED', {mode: 0o600});
  const script = linuxAppImageHandoffScript(999999, srcFile, dst, 'c'.repeat(64), '1.3.0', receipt, {waitTimeoutSec: 1, relaunch: false});
  fs.writeFileSync(scriptPath, script, {mode: 0o700});
  const res = spawnSync('/bin/sh', [scriptPath], {encoding: 'utf8'});
  assert.notEqual(res.status, 0);
  const rec = JSON.parse(fs.readFileSync(receipt, 'utf8'));
  assert.equal(rec.success, false);
  assert.equal(rec.stage, 'verify');
  assert.equal(fs.readFileSync(dst, 'utf8'), 'ORIGINAL-V1.2');
 } finally {
  fs.rmSync(dir, {recursive: true, force: true});
 }
});

test('Linux AppImage handoff rolls back when replacement exits immediately on launch', {skip: process.platform !== 'linux'}, () => {
 const {spawnSync} = require('child_process');
 const {linuxAppImageHandoffScript} = require('./updates');
 const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kingdom-ai-rollback-'));
 try {
  const dst = path.join(dir, 'Kingdom.AppImage');
  const srcFile = path.join(dir, 'Kingdom-1.3.0.AppImage');
  const receipt = path.join(dir, 'result.json');
  const scriptPath = path.join(dir, 'apply.sh');
  const orig = '#!/bin/sh\necho original\n';
  const crash = '#!/bin/sh\nexit 1\n';
  fs.writeFileSync(dst, orig, {mode: 0o755});
  fs.writeFileSync(srcFile, crash, {mode: 0o600});
  const digest = crypto.createHash('sha256').update(crash).digest('hex');
  const script = linuxAppImageHandoffScript(999999, srcFile, dst, digest, '1.3.0', receipt, {waitTimeoutSec: 1, relaunch: true});
  fs.writeFileSync(scriptPath, script, {mode: 0o700});
  const res = spawnSync('/bin/sh', [scriptPath], {encoding: 'utf8'});
  assert.notEqual(res.status, 0);
  const rec = JSON.parse(fs.readFileSync(receipt, 'utf8'));
  assert.equal(rec.success, false);
  assert.equal(rec.stage, 'relaunch');
  assert.equal(fs.readFileSync(dst, 'utf8'), orig);
 } finally {
  fs.rmSync(dir, {recursive: true, force: true});
 }
});

test('Linux AppImage handoff prevents concurrent updates via lock dir', {skip: process.platform !== 'linux'}, () => {
 const {spawnSync} = require('child_process');
 const {linuxAppImageHandoffScript} = require('./updates');
 const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'kingdom-ai-lock-'));
 try {
  const dst = path.join(dir, 'Kingdom.AppImage');
  const srcFile = path.join(dir, 'Kingdom-1.3.0.AppImage');
  const receipt = path.join(dir, 'result.json');
  const scriptPath = path.join(dir, 'apply.sh');
  fs.writeFileSync(dst, 'ORIGINAL-V1.2', {mode: 0o755});
  fs.writeFileSync(srcFile, 'NEW-V1.3', {mode: 0o600});
  fs.mkdirSync(dst + '.update.lock');
  const digest = crypto.createHash('sha256').update('NEW-V1.3').digest('hex');
  const script = linuxAppImageHandoffScript(999999, srcFile, dst, digest, '1.3.0', receipt, {waitTimeoutSec: 1, relaunch: false});
  fs.writeFileSync(scriptPath, script, {mode: 0o700});
  const res = spawnSync('/bin/sh', [scriptPath], {encoding: 'utf8'});
  assert.notEqual(res.status, 0);
  const rec = JSON.parse(fs.readFileSync(receipt, 'utf8'));
  assert.equal(rec.success, false);
  assert.equal(rec.stage, 'lock');
  assert.equal(fs.readFileSync(dst, 'utf8'), 'ORIGINAL-V1.2');
 } finally {
  fs.rmSync(dir, {recursive: true, force: true});
 }
});
