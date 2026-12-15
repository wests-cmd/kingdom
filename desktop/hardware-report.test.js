const test = require('node:test');
const assert = require('node:assert/strict');
const os = require('os');
const { getHardwareReport, suggestProfile } = require('./hardware');

function withOs(overrides, fn) {
  const names = Object.keys(overrides);
  const originals = Object.fromEntries(names.map(name => [name, os[name]]));
  try {
    for (const [name, value] of Object.entries(overrides)) os[name] = value;
    return fn();
  } finally {
    for (const [name, value] of Object.entries(originals)) os[name] = value;
  }
}

test('hardware report resamples memory on every call and timestamps the observation', () => {
  const free = [2048 * 1024 * 1024, 1024 * 1024 * 1024];
  const previousGpu = process.env.GPU_MODEL;
  process.env.GPU_MODEL = 'fixture GPU hint';
  try {
    withOs({
      platform: () => 'win32',
      arch: () => 'x64',
      cpus: () => [{ model: 'Fixture CPU' }, { model: 'Fixture CPU' }],
      totalmem: () => 4 * 1024 * 1024 * 1024,
      freemem: () => free.shift()
    }, () => {
      const first = getHardwareReport();
      const second = getHardwareReport();
      assert.equal(first.memory_available_mib, 2048);
      assert.equal(second.memory_available_mib, 1024);
      assert.equal(first.memory_observation_source, 'os_free_memory');
      assert.ok(Number.isFinite(Date.parse(first.memory_observed_at)));
      assert.equal(first.inference_advice.model_fit_verified, false);
      assert.equal(first.gpu.present, null);
      assert.equal(first.gpu.hint, 'fixture GPU hint');
      assert.equal(first.gpu.verified, false);
      assert.equal(first.display_observation_source, 'desktop_window_context');
      assert.equal(suggestProfile(first), 'developer');
      assert.equal(suggestProfile(second), 'custom');
    });
  } finally {
    if (previousGpu === undefined) delete process.env.GPU_MODEL;
    else process.env.GPU_MODEL = previousGpu;
  }
});

test('missing CPU and memory remain unknown and require manual setup selection', () => {
  const previousGpu = process.env.GPU_MODEL;
  delete process.env.GPU_MODEL;
  try {
    withOs({
      platform: () => 'win32',
      arch: () => 'x64',
      cpus: () => [],
      totalmem: () => 0,
      freemem: () => 0
    }, () => {
      const report = getHardwareReport();
      assert.equal(report.cpu_cores, null);
      assert.equal(report.cpu_model, null);
      assert.equal(report.memory_total_gb, null);
      assert.equal(report.memory_available_mib, null);
      assert.equal(report.memory_observation_source, 'unknown');
      assert.equal(report.inference_advice.threads, null);
      assert.equal(report.inference_advice.context_tokens, null);
      assert.equal(report.gpu.hint, null);
      assert.equal(report.gpu.verified, false);
      assert.equal(suggestProfile(report), 'custom');
    });
  } finally {
    if (previousGpu !== undefined) process.env.GPU_MODEL = previousGpu;
  }
});

test('profile advice requires measured headroom and a usable display observation', () => {
  const adequate = {cpu_cores: 8, memory_total_gb: 16, memory_available_mib: 8192, has_display: true};
  assert.equal(suggestProfile(adequate), 'full_swarm');
  assert.equal(suggestProfile({...adequate, has_display: false}), 'server_headless');
  assert.equal(suggestProfile({...adequate, has_display: null}), 'custom');
  assert.equal(suggestProfile({...adequate, memory_available_mib: null}), 'custom');
});
