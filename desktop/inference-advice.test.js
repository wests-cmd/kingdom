const test = require('node:test');
const assert = require('node:assert/strict');
const { memorySnapshot, inferenceAdvice } = require('./inference-advice');
const MiB = 1024 * 1024;

test('Linux uses MemAvailable rather than installed or free memory', () => {
  assert.deepEqual(memorySnapshot({platform:'linux', totalBytes:4096*MiB,
    freeBytes:256*MiB, meminfo:'MemFree: 262144 kB\nMemAvailable: 2097152 kB\n'}),
    {availableMiB:2048,source:'linux_memavailable'});
});

test('malformed and impossible proc readings fall back to OS free memory', () => {
  for (const meminfo of ['MemAvailable: nope', 'MemAvailable: 99999999 kB']) {
    assert.deepEqual(memorySnapshot({platform:'linux', totalBytes:4096*MiB,
      freeBytes:768*MiB,meminfo}),{availableMiB:768,source:'os_free_memory'});
  }
});

test('invalid or unknown memory is not assigned a guessed capacity', () => {
  assert.deepEqual(memorySnapshot({platform:'linux',totalBytes:0,freeBytes:4096*MiB}),
    {availableMiB:null,source:'unknown'});
  assert.equal(inferenceAdvice({cpuCores:2,availableMiB:null,source:'unknown'}).context_tokens,null);
  assert.equal(inferenceAdvice({cpuCores:2,availableMiB:4096,source:'unknown'}).state,'unknown');
});

test('unknown CPU does not receive a fabricated thread or context recommendation', () => {
  const result = inferenceAdvice({cpuCores:null,availableMiB:8192,source:'os_free_memory'});
  assert.equal(result.state,'unknown');
  assert.equal(result.threads,null);
  assert.equal(result.context_tokens,null);
  assert.equal(result.model_fit_verified,false);
});

test('low headroom blocks context recommendation, even with many CPU cores', () => {
  const result=inferenceAdvice({cpuCores:16,availableMiB:1200,source:'linux_memavailable'});
  assert.equal(result.state,'low_memory');
  assert.equal(result.context_tokens,null);
  assert.equal(result.model_fit_verified,false);
});

test('dual-core low-RAM device receives only a bounded trial suggestion', () => {
  const result=inferenceAdvice({cpuCores:2,availableMiB:2048,source:'linux_memavailable'});
  assert.deepEqual(result,{threads:1,max_parallel:1,reserve_mib:1024,
    advisory_headroom_mib:1024,model_fit_verified:false,state:'benchmark_first',context_tokens:512});
});

test('larger hosts still use bounded context and concurrency until qualified', () => {
  const result=inferenceAdvice({cpuCores:32,availableMiB:32768,source:'os_free_memory'});
  assert.equal(result.reserve_mib,8192);
  assert.equal(result.threads,4);
  assert.equal(result.context_tokens,2048);
  assert.equal(result.max_parallel,1);
  assert.equal(result.model_fit_verified,false);
});
