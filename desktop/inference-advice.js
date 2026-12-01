/** Advisory CPU inference settings. Never authorizes loading a model. */
'use strict';

const MIB = 1024 * 1024;

function memorySnapshot({ platform, totalBytes, freeBytes, meminfo }) {
  const valid = value => Number.isSafeInteger(value) && value >= 0;
  if (!valid(totalBytes) || totalBytes === 0) {
    return { availableMiB: null, source: 'unknown' };
  }
  if (platform === 'linux' && typeof meminfo === 'string') {
    const match = /^MemAvailable:\s+(\d+)\s+kB\s*$/m.exec(meminfo);
    const bytes = match ? Number(match[1]) * 1024 : null;
    if (valid(bytes) && bytes <= totalBytes) {
      return { availableMiB: Math.floor(bytes / MIB), source: 'linux_memavailable' };
    }
  }
  if (valid(freeBytes) && freeBytes <= totalBytes) {
    return { availableMiB: Math.floor(freeBytes / MIB), source: 'os_free_memory' };
  }
  return { availableMiB: null, source: 'unknown' };
}

function inferenceAdvice({ cpuCores, availableMiB, source }) {
  // A snapshot is not a model-fit test. Leave at least 1 GiB and 25% of
  // observed headroom for the OS and other processes, whichever is larger.
  const memoryKnown = Number.isSafeInteger(availableMiB) && availableMiB >= 0 &&
    ['linux_memavailable', 'os_free_memory'].includes(source);
  const cpuKnown = Number.isSafeInteger(cpuCores) && cpuCores >= 1;
  const threads = cpuKnown ? Math.max(1, Math.min(4, cpuCores - 1)) : null;
  const reserve = memoryKnown ? Math.max(1024, Math.ceil(availableMiB / 4)) : null;
  const headroom = memoryKnown ? Math.max(0, availableMiB - reserve) : null;
  const common = { threads, max_parallel: 1, reserve_mib: reserve,
    advisory_headroom_mib: headroom, model_fit_verified: false };
  if (!memoryKnown || !cpuKnown) {
    return { ...common, state: 'unknown', context_tokens: null };
  }
  if (headroom < 512) {
    return { ...common, state: 'low_memory', context_tokens: null };
  }
  return { ...common, state: 'benchmark_first',
    context_tokens: headroom < 2048 ? 512 : headroom < 4096 ? 1024 : 2048 };
}

module.exports = { memorySnapshot, inferenceAdvice };
