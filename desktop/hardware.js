/**
 * KINGDOM Desktop Hardware Detection Engine
 * Lightweight observations only; no model is downloaded, loaded, or benchmarked.
 */
'use strict';

const os = require('os');
const fs = require('fs');
const { memorySnapshot, inferenceAdvice } = require('./inference-advice');

function detectGpu() {
  const hint = typeof process.env.GPU_MODEL === 'string' ? process.env.GPU_MODEL.trim() : '';
  return {
    present: null,
    name: null,
    hint: hint || null,
    source: hint ? 'environment_hint' : 'not_probed',
    verified: false
  };
}

function detectDisplay(platform) {
  if (platform === 'linux') {
    return {
      present: Boolean(process.env.DISPLAY || process.env.WAYLAND_DISPLAY),
      source: 'display_environment',
      verified: false
    };
  }
  // This handler is invoked from the open native setup window. It is not a
  // physical monitor enumeration and is not evidence for remote/headless hosts.
  return { present: true, source: 'desktop_window_context', verified: false };
}

function getHardwareReport() {
  let platform = 'unknown';
  let arch = 'unknown';
  let cpus = [];
  let totalMem = null;
  let freeMem = null;
  let meminfo = null;

  try {
    platform = os.platform();
    arch = os.arch();
    cpus = os.cpus() || [];
    totalMem = os.totalmem() || null;
    freeMem = os.freemem();
  } catch (err) {
    console.error('[Kingdom Hardware] Failed to gather basic OS metrics:', err);
  }

  if (platform === 'linux') {
    try {
      meminfo = fs.readFileSync('/proc/meminfo', 'utf8');
    } catch (_) {
      // Fall back to the OS free-memory observation; unknown remains unknown.
    }
  }

  const cpuCores = Array.isArray(cpus) && cpus.length > 0 ? cpus.length : null;
  const cpuModel = cpus[0] && cpus[0].model ? cpus[0].model.trim() : null;
  const memoryTotalGb = Number.isSafeInteger(totalMem) && totalMem > 0
    ? Math.round((totalMem / (1024 * 1024 * 1024)) * 10) / 10 : null;
  const memory = memorySnapshot({ platform, totalBytes: totalMem, freeBytes: freeMem, meminfo });
  const gpu = detectGpu();
  const display = detectDisplay(platform);

  return {
    platform,
    arch,
    cpu_cores: cpuCores,
    cpu_model: cpuModel,
    memory_total_gb: memoryTotalGb,
    memory_available_mib: memory.availableMiB,
    memory_observation_source: memory.source,
    memory_observed_at: new Date().toISOString(),
    inference_advice: inferenceAdvice({ cpuCores, ...memory }),
    gpu,
    has_display: display.present,
    display_observation_source: display.source,
    display_verified: display.verified
  };
}

function suggestProfile(report) {
  if (!report || !Number.isInteger(report.cpu_cores) ||
      !Number.isFinite(report.memory_total_gb) ||
      !Number.isFinite(report.memory_available_mib)) {
    return 'custom';
  }
  // Installed RAM alone is not a fit test. Avoid suggesting the full swarm
  // while measured headroom is low or unknown.
  if (report.memory_total_gb < 4 || report.memory_available_mib < 2048) {
    return 'custom';
  }
  if (report.has_display === false) {
    return 'server_headless';
  }
  if (report.has_display !== true) {
    return 'custom';
  }
  if (report.memory_total_gb >= 8 && report.cpu_cores >= 4 &&
      report.memory_available_mib >= 4096) {
    return 'full_swarm';
  }
  return 'developer';
}

module.exports = { getHardwareReport, suggestProfile, detectGpu, detectDisplay };
