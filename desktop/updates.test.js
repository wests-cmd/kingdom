const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const tls = require('tls');
const https = require('https');
const { EventEmitter } = require('events');
const { Readable } = require('stream');
const {candidate, newer, verifyFile, handoffScript, DesktopUpdates, releaseChannelFromResources, configureUserDataPath, request} = require('./updates');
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
test('stable update requests use bundled TLS roots and explicit verification', async () => {
 const originalGet = https.get;
 const previous = {
  extra: process.env.NODE_EXTRA_CA_CERTS,
 };
 let captured;
 https.get = (target, options, callback) => {
  captured = {target: String(target), options};
  const req = new EventEmitter();
  req.setTimeout = () => {};
  req.destroy = error => req.emit('error', error);
  const response = Readable.from([Buffer.from('test response')]);
  response.statusCode = 200;
  process.nextTick(() => callback(response));
  return req;
 };
 try {
  process.env.NODE_EXTRA_CA_CERTS = path.join(os.tmpdir(), 'untrusted-extra-ca.pem');
    const response = await request('https://api.github.com/repos/wests-cmd/kingdom/releases/latest');
  const chunks = [];
  for await (const chunk of response) chunks.push(chunk);
  assert.equal(Buffer.concat(chunks).toString(), 'test response');
  assert.ok(captured.options.agent instanceof https.Agent);
  assert.notEqual(captured.options.agent, https.globalAgent);
  assert.equal(captured.options.rejectUnauthorized, true);
  assert.equal(captured.options.minVersion, 'TLSv1.2');
  assert.deepEqual(captured.options.ca, tls.rootCertificates);
  assert.equal(Object.isFrozen(captured.options.ca), true);
  assert.equal(captured.options.agent.options.rejectUnauthorized, true);
  assert.equal(captured.options.agent.options.minVersion, 'TLSv1.2');
  assert.deepEqual(captured.options.agent.options.ca, tls.rootCertificates);
 } finally {
  https.get = originalGet;
  if (previous.extra === undefined) delete process.env.NODE_EXTRA_CA_CERTS;
  else process.env.NODE_EXTRA_CA_CERTS = previous.extra;
 }
});

test('update redirects reject malformed targets and non-443 ports before another request', async () => {
 const originalGet = https.get;
 try {
  for (const location of ['https://github.com:444/unsafe', 'https://[::1']) {
   let calls = 0;
   https.get = (_target, _options, callback) => {
    calls += 1;
    const req = new EventEmitter();
    req.setTimeout = () => {};
    req.destroy = error => req.emit('error', error);
    const response = Readable.from([]);
    response.statusCode = 302;
    response.headers = {location};
    process.nextTick(() => callback(response));
    return req;
   };
   if (location.includes('[::1')) {
    await assert.rejects(request('https://api.github.com/repos/wests-cmd/kingdom/releases/latest'), /Invalid update redirect/);
   } else {
    await assert.rejects(request('https://api.github.com/repos/wests-cmd/kingdom/releases/latest'), /Untrusted update download/);
   }
   assert.equal(calls, 1);
  }
  await assert.rejects(request('https://api.github.com:444/repos/wests-cmd/kingdom/releases/latest'), /Untrusted update download/);
  await assert.rejects(request('not a URL'), /Untrusted update download/);
  await assert.rejects(request('https://evil.example/file'), /Untrusted update download/);
 } finally {
  https.get = originalGet;
 }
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
  assert.equal(new DesktopUpdates(app,'stable').ready.update.latest,'1.2.1');
  saved.name='../outside.exe';fs.writeFileSync(path.join(directory,'updates','ready.json'),JSON.stringify(saved));
  assert.equal(new DesktopUpdates(app,'stable').ready,null);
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
  const source="const {handoffScript,launchHandoff}=require(process.argv[1]);const path=require('path');const r=process.argv[2];launchHandoff(handoffScript(process.pid,path.join(path.dirname(r),'missing.exe'),path.join(path.dirname(r),'missing-app.exe'),'a'.repeat(64),'1.2.1',r)).catch(()=>process.exit(1));";
  await new Promise((resolve,reject)=>{
   const child=spawn(process.execPath,['-e',source,moduleFile,receipt],{stdio:'ignore'});
   const timeout=setTimeout(()=>{child.kill();reject(new Error('Launcher did not release helper'))},10000);
   child.once('error',reject);child.once('exit',code=>{clearTimeout(timeout);code===0?resolve():reject(new Error('Launcher failed'))});
  });
  // Cold hosted Windows runners can take longer to start detached PowerShell.
  // Wait for the helper's atomic receipt rather than racing the first read.
  for(let attempt=0;attempt<200&&!fs.existsSync(receipt);attempt++)await new Promise(resolve=>setTimeout(resolve,100));
  assert.equal(fs.existsSync(receipt),true,'Detached Windows helper did not write its result receipt within 20 seconds');
  const result=JSON.parse(fs.readFileSync(receipt,'utf8').replace(/^\uFEFF/,''));
  assert.equal(result.success,false);
  assert.equal(result.reopenedPID,undefined);
 }finally{fs.rmSync(directory,{recursive:true,force:true,maxRetries:50,retryDelay:100})}
});


test('packaged updater channel comes from the backend build manifest and fails closed',()=>{
 const directory=fs.mkdtempSync(path.join(os.tmpdir(),'kingdom-release-channel-'));
 const bin=path.join(directory,'bin');fs.mkdirSync(bin);
 const manifest=path.join(bin,'kingdom-release.json');
 try{
  assert.equal(releaseChannelFromResources(false,directory,'1.3.0'),'development');
  fs.writeFileSync(manifest,JSON.stringify({version:'1.3.0',release_channel:'preview'}));
  assert.equal(releaseChannelFromResources(true,directory,'1.3.0'),'preview');
  fs.writeFileSync(manifest,JSON.stringify({version:'1.3.0'}));
  assert.equal(releaseChannelFromResources(true,directory,'1.3.0'),'unknown');
  fs.writeFileSync(manifest,JSON.stringify({version:'1.2.11'}));
  assert.equal(releaseChannelFromResources(true,directory,'1.2.11'),'stable');
  fs.writeFileSync(manifest,JSON.stringify({version:'1.2.11',release_channel:'invalid'}));
  assert.equal(releaseChannelFromResources(true,directory,'1.2.11'),'unknown');
  assert.equal(releaseChannelFromResources(true,directory,'1.2.10'),'unknown');
  fs.rmSync(manifest);
  assert.equal(releaseChannelFromResources(true,directory,'1.3.0'),'unknown');
 }finally{fs.rmSync(directory,{recursive:true,force:true})}
});

test('preview development and unknown builds cannot use cached stable updater downloads',async()=>{
 const directory=fs.mkdtempSync(path.join(os.tmpdir(),'kingdom-channel-update-'));
 try{
  const updates=path.join(directory,'updates');fs.mkdirSync(updates);
  const saved=candidate(release(),'1.2.0');
  fs.writeFileSync(path.join(updates,saved.name),'abc');
  fs.writeFileSync(path.join(updates,'ready.json'),JSON.stringify(saved));
  const app={getPath:()=>directory,getVersion:()=> '1.3.0',isPackaged:true};
  for(const channel of ['preview','development','unknown']){
   const updater=new DesktopUpdates(app,channel);
   assert.equal(updater.status().releaseChannel,channel);
   assert.equal(updater.status().supported,false);
   assert.equal(updater.status().ready,null);
   const checked=await updater.check();
   assert.equal(checked.available,false);
   assert.match(checked.reason,/disabled/);
   await assert.rejects(()=>updater.download(),/disabled/);
   await assert.rejects(()=>updater.install(),/disabled/);
  }
 }finally{fs.rmSync(directory,{recursive:true,force:true,maxRetries:20,retryDelay:100})}
});


test('unidentified updater construction fails closed by default',()=>{
 const app={getPath:()=>os.tmpdir(),getVersion:()=> '1.3.0',isPackaged:true};
 const updater=new DesktopUpdates(app);
 assert.equal(updater.status().releaseChannel,'unknown');
 assert.equal(updater.status().supported,false);
});


test('preview and development use isolated data roots while stable preserves existing data', () => {
 const appData = path.join(os.tmpdir(), 'kingdom-app-data-fixture');
 const stableData = path.join(appData, 'kingdom-desktop');
 let userData = stableData;
 const app = {
  getPath(name) { return name === 'appData' ? appData : userData; },
  setPath(name, value) { if (name !== 'userData') throw new Error('unexpected path'); userData = value; }
 };
 assert.equal(configureUserDataPath(app, 'stable'), stableData);
 for (const channel of ['preview', 'development', 'unknown']) {
  userData = stableData;
  const target = configureUserDataPath(app, channel);
  assert.equal(target, path.join(appData, `Kingdom-${channel[0].toUpperCase()}${channel.slice(1)}`));
  assert.equal(userData, target);
  assert.notEqual(target, stableData);
 }
 userData = stableData;
 assert.equal(configureUserDataPath(app, 'preview', true), stableData);
 assert.equal(userData, stableData);
});
