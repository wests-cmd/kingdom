export const OFFLINE_TEXT_ANALYSIS_TOOL = 'text.analyze@1.0.0'

export function offlineTextAnalysisPayload(value) {
  if (typeof value !== 'string' || !value.trim()) {
    throw new TypeError('Enter some text before running the built-in analysis.')
  }
  const prompt = value
  if (new TextEncoder().encode(prompt).length > 2_000_000) {
    throw new RangeError('Built-in text analysis accepts at most 2 MB of UTF-8 text.')
  }
  return {
    prompt,
    metadata: {
      type: 'user_task',
      tool: OFFLINE_TEXT_ANALYSIS_TOOL
    }
  }
}
