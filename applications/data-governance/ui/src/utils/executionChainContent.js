const HIDDEN_CONTENT_TYPES = new Set([
  'analysis',
  'reasoning',
  'redacted_thinking',
  'thinking',
])

export function formatExecutionReadableText(value) {
  if (value === undefined || value === null) return ''
  const visible = visibleExecutionText(value)
  if (visible) return visible
  if (typeof value === 'string') return decodeLayoutEscapes(value)
  try { return JSON.stringify(value, null, 2) } catch { return String(value) }
}

export function visibleExecutionText(value) {
  if (typeof value === 'string') return decodeLayoutEscapes(value)
  if (Array.isArray(value)) {
    return value
      .map(item => visibleExecutionText(item))
      .filter(Boolean)
      .join('\n')
  }
  if (!value || typeof value !== 'object') return ''

  const type = String(value.type || '').trim().toLowerCase()
  if (HIDDEN_CONTENT_TYPES.has(type)) return ''
  for (const key of ['text', 'output_text', 'input_text', 'content']) {
    if (value[key] === undefined || value[key] === null) continue
    const visible = visibleExecutionText(value[key])
    if (visible) return visible
  }
  return ''
}

function decodeLayoutEscapes(value) {
  let text = String(value || '')
  const trimmed = text.trim()
  if (trimmed.startsWith('"') && trimmed.endsWith('"')) {
    try {
      const parsed = JSON.parse(trimmed)
      if (typeof parsed === 'string') text = parsed
    } catch {
      // Keep malformed provider content readable without changing the raw view.
    }
  }
  return text
    .replace(/\r\n?/g, '\n')
    .replace(/\\r\\n/g, '\n')
    .replace(/\\n|\\r/g, '\n')
    .replace(/\\t/g, '\t')
}
