function pad(value) {
  return String(value).padStart(2, '0')
}

export function formatDateTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

export function formatBytes(value) {
  const bytes = Number(value)
  if (!Number.isFinite(bytes) || bytes < 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

export function shortHash(value, length = 12) {
  if (!value) return '—'
  const text = String(value)
  if (text.length <= length) return text
  return `${text.slice(0, length)}…`
}

export function formatCoverageTriple(coverage) {
  if (!coverage) return '— / — / —'
  const event = Number.isFinite(Number(coverage.event_level)) ? Number(coverage.event_level) : '—'
  const boundary = Number.isFinite(Number(coverage.boundary_only)) ? Number(coverage.boundary_only) : '—'
  const missing = Number.isFinite(Number(coverage.missing)) ? Number(coverage.missing) : '—'
  return `${event} / ${boundary} / ${missing}`
}

export function formatValue(value) {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value)
    } catch (error) {
      return String(value)
    }
  }
  return String(value)
}

export function prettyJson(value, maxLength = 12000) {
  if (value === null || value === undefined) return ''
  let text
  try {
    text = typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  } catch (error) {
    text = String(value)
  }
  if (text.length > maxLength) return `${text.slice(0, maxLength)}\n…（已截断，完整内容见 artifacts）`
  return text
}

export function listText(items, separator = '、') {
  if (!Array.isArray(items) || !items.length) return '—'
  return items.map((item) => (typeof item === 'string' ? item : prettyJson(item))).join(separator)
}

export function normalizeRunListResponse(payload) {
  if (!payload || !Array.isArray(payload.runs)) return []
  return payload.runs
}

export function normalizeChecks(validation) {
  if (!validation || !Array.isArray(validation.checks)) return []
  return validation.checks
}
