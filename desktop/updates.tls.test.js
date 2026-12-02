const {test} = require('node:test');
const assert = require('node:assert/strict');
const os = require('node:os');
const path = require('node:path');
const tls = require('node:tls');
const https = require('node:https');
const {EventEmitter} = require('node:events');
const {Readable} = require('node:stream');
const {request} = require('./updates');

function fakeRequest(callback, response) {
  const req = new EventEmitter();
  req.setTimeout = () => {};
  req.destroy = error => req.emit('error', error);
  process.nextTick(() => callback(response));
  return req;
}

test('stable updater uses private bundled-root TLS even with hostile ambient TLS settings', async () => {
  const originalGet = https.get;
  const previous = {
    reject: process.env.NODE_TLS_REJECT_UNAUTHORIZED,
    extra: process.env.NODE_EXTRA_CA_CERTS,
  };
  let captured;
  https.get = (target, options, callback) => {
    captured = {target: String(target), options};
    const response = Readable.from([Buffer.from('test response')]);
    response.statusCode = 200;
    return fakeRequest(callback, response);
  };
  try {
    process.env.NODE_TLS_REJECT_UNAUTHORIZED = '0';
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
    assert.equal(Object.prototype.hasOwnProperty.call(require('./updates'), 'getUpdateTrust'), false);
  } finally {
    https.get = originalGet;
    if (previous.reject === undefined) delete process.env.NODE_TLS_REJECT_UNAUTHORIZED;
    else process.env.NODE_TLS_REJECT_UNAUTHORIZED = previous.reject;
    if (previous.extra === undefined) delete process.env.NODE_EXTRA_CA_CERTS;
    else process.env.NODE_EXTRA_CA_CERTS = previous.extra;
  }
});

test('stable updater rejects unsafe initial URLs before opening a socket', async () => {
  const originalGet = https.get;
  let calls = 0;
  https.get = () => { calls += 1; throw new Error('network must not be opened'); };
  try {
    for (const target of [
      'http://api.github.com/repos/wests-cmd/kingdom/releases/latest',
      'https://api.github.com:444/repos/wests-cmd/kingdom/releases/latest',
      'https://user@api.github.com/repos/wests-cmd/kingdom/releases/latest',
      'https://evil.example/releases/latest',
      'https://api.github.com/repos/wests-cmd/kingdom/releases/latest#fragment',
      'not a URL',
    ]) {
      await assert.rejects(request(target), /Untrusted update download/);
    }
    await assert.rejects(request('https://api.github.com/repos/wests-cmd/kingdom/releases/latest', 6), /Untrusted update download/);
    assert.equal(calls, 0);
  } finally {
    https.get = originalGet;
  }
});

test('stable updater fails closed on malformed, missing, non-443 and untrusted redirects', async () => {
  const originalGet = https.get;
  try {
    for (const [location, expected] of [
      ['https://github.com:444/unsafe', /Untrusted update download/],
      ['https://[::1', /Invalid update redirect/],
      ['https://evil.example/file', /Untrusted update download/],
      [null, /Invalid update redirect/],
    ]) {
      let calls = 0;
      https.get = (_target, _options, callback) => {
        calls += 1;
        const response = Readable.from([]);
        response.statusCode = 302;
        response.headers = location === null ? {} : {location};
        return fakeRequest(callback, response);
      };
      await assert.rejects(
        request('https://api.github.com/repos/wests-cmd/kingdom/releases/latest'),
        expected
      );
      assert.equal(calls, 1);
    }
  } finally {
    https.get = originalGet;
  }
});
