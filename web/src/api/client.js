/**
 * Local LLM-TR API client (H5).
 *
 * Default API base is http://127.0.0.1:8000.  Override it with the Vite env
 * variable VITE_API_BASE (for example VITE_API_BASE=http://127.0.0.1:8001).
 * A value of "." or an empty string means same-origin; that is useful for the
 * Vite dev proxy, because the FastAPI backend serves web/dist on 8000 and has
 * no cross-origin middleware for the 5173 preview.
 *
 * Only the local API is ever contacted.  No external services are referenced.
 */

export const DEFAULT_API_BASE = 'http://127.0.0.1:8000'

export class ApiError extends Error {
  constructor(message, options = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = options.status === undefined ? null : options.status
    this.code = options.code || 'API_ERROR'
    this.details = options.details === undefined ? null : options.details
    this.url = options.url || ''
    this.kind = options.kind || 'api'
    this.packageId = options.packageId || ''
    this.runId = options.runId || ''
  }
}

export function normalizeApiBase(raw) {
  if (raw === undefined || raw === null) return DEFAULT_API_BASE
  const value = String(raw).trim()
  // Empty string or "." deliberately means same-origin (dev proxy use case).
  if (!value) return ''
  if (value === '.') return '.'
  return value.replace(/\/+$/, '')
}

export function resolveApiBase() {
  let raw
  try {
    raw = import.meta.env ? import.meta.env.VITE_API_BASE : undefined
  } catch (error) {
    raw = undefined
  }
  return normalizeApiBase(raw)
}

export function getApiBaseDisplay() {
  const base = resolveApiBase()
  // "." is the dev-proxy/same-origin marker; show the actual page origin.
  if (base && base !== '.') return base
  if (typeof window !== 'undefined' && window.location && window.location.origin) {
    return window.location.origin
  }
  return 'same-origin'
}

export function apiUrl(path) {
  if (typeof path !== 'string' || !path) {
    throw new ApiError('API 路径不能为空', { code: 'INVALID_API_PATH', kind: 'client' })
  }
  if (/^https?:\/\//i.test(path)) return path
  const base = resolveApiBase()
  const suffix = path.startsWith('/') ? path : '/' + path
  if (!base || base === '.') return suffix
  return base + suffix
}

function parseErrorPayload(data, text, status) {
  const fallback = text && text.trim() ? text.trim().slice(0, 800) : `HTTP ${status}`
  if (!data || data.detail === undefined) {
    return { code: `HTTP_${status}`, message: fallback, details: null, packageId: null, runId: null }
  }
  const detail = data.detail
  if (Array.isArray(detail)) {
    // FastAPI request validation errors (422).
    const parts = detail.map((item) => {
      const loc = Array.isArray(item.loc) ? item.loc.filter((p) => p !== 'body').join('.') : ''
      return `${loc || 'request'}: ${item.msg || 'invalid value'}`
    })
    return {
      code: 'VALIDATION_ERROR',
      message: `请求参数校验失败（${status}）：${parts.join('; ')}`,
      details: detail,
      packageId: null,
      runId: null,
    }
  }
  if (detail && typeof detail === 'object') {
    const code = detail.code || `HTTP_${status}`
    const message = detail.message || fallback
    return {
      code,
      message,
      details: detail.details === undefined ? null : detail.details,
      packageId: detail.package_id || null,
      runId: detail.run_id || null,
    }
  }
  if (typeof detail === 'string') {
    return { code: `HTTP_${status}`, message: detail, details: null, packageId: null, runId: null }
  }
  return { code: `HTTP_${status}`, message: fallback, details: detail, packageId: null, runId: null }
}

async function parseResponseBody(response) {
  let text = ''
  try {
    text = await response.text()
  } catch (error) {
    throw new ApiError('读取本地 API 响应失败：' + (error && error.message ? error.message : String(error)), {
      status: response.status,
      code: 'RESPONSE_READ_ERROR',
      kind: 'network',
      url: response.url || '',
    })
  }
  let data = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch (error) {
      data = undefined
    }
  }
  return { text, data }
}

/**
 * Internal request primitive.  `expectJson` remains true for API data; raw
 * text artifacts use `expectJson=false`.
 */
function resolveRequestUrl(path, options = {}) {
  if (/^https?:\/\//i.test(path)) return path
  if (options.apiBase !== undefined) {
    const base = normalizeApiBase(options.apiBase)
    const suffix = path.startsWith('/') ? path : '/' + path
    if (!base || base === '.') return suffix
    return base + suffix
  }
  return apiUrl(path)
}

export async function apiRequest(path, options = {}) {
  const method = options.method || 'GET'
  const timeoutMs = options.timeoutMs || 12000
  const expectJson = options.expectJson !== false
  const url = resolveRequestUrl(path, options)

  if (typeof fetch !== 'function') {
    throw new ApiError('当前环境不支持 fetch，无法访问本地 API', {
      code: 'FETCH_UNAVAILABLE',
      kind: 'client',
      url,
    })
  }

  const controller = typeof AbortController === 'function' ? new AbortController() : null
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null
  let response
  try {
    const init = {
      method,
      headers: { Accept: 'application/json' },
      signal: controller ? controller.signal : undefined,
    }
    if (options.formData !== undefined) {
      // Let the browser set multipart/form-data with the correct boundary.
      init.body = options.formData
    } else if (options.body !== undefined) {
      init.headers['Content-Type'] = 'application/json'
      init.body = JSON.stringify(options.body)
    }
    response = await fetch(url, init)
  } catch (error) {
    const aborted = error && error.name === 'AbortError'
    const reason = aborted
      ? `请求超时（${timeoutMs} ms）`
      : (error && error.message ? error.message : String(error))
    throw new ApiError(
      `无法连接本地 API：${url}（${reason}）。请确认后端已在本机启动，且 API base 正确。`,
      {
        code: aborted ? 'API_TIMEOUT' : 'API_UNREACHABLE',
        kind: 'network',
        url,
        details: { method, base: getApiBaseDisplay() },
      },
    )
  } finally {
    if (timer) clearTimeout(timer)
  }

  const { text, data } = await parseResponseBody(response)
  if (!response.ok) {
    const parsed = parseErrorPayload(data, text, response.status)
    throw new ApiError(parsed.message, {
      status: response.status,
      code: parsed.code,
      details: parsed.details,
      url,
      kind: 'http',
      packageId: parsed.packageId,
      runId: parsed.runId,
    })
  }
  if (!expectJson) return text
  if (data === undefined) {
    throw new ApiError('本地 API 返回了非 JSON 响应', {
      status: response.status,
      code: 'INVALID_API_RESPONSE',
      details: text.slice(0, 800),
      url,
      kind: 'protocol',
    })
  }
  return data === null ? {} : data
}

export function toErrorView(error) {
  if (error instanceof ApiError) {
    return {
      code: error.code,
      message: error.message,
      status: error.status,
      details: error.details,
      url: error.url,
      kind: error.kind,
      packageId: error.packageId || '',
      runId: error.runId || '',
    }
  }
  return {
    code: 'UNEXPECTED_ERROR',
    message: error && error.message ? error.message : String(error),
    status: null,
    details: null,
    url: '',
    kind: 'client',
    packageId: '',
    runId: '',
  }
}

// ---------------------------------------------------------------------------
// Local API operations
// ---------------------------------------------------------------------------
export function getHealth(options = {}) {
  return apiRequest('/api/health', { timeoutMs: 5000, ...options })
}

export function listRuns(options = {}) {
  return apiRequest('/api/runs', { timeoutMs: 10000, ...options })
}

/**
 * Real multipart upload: POST /api/packages with field "file".
 * `file` must be a real File/Blob; a filename-only record is never accepted.
 */
export function uploadPackage(file, filename) {
  if (!file) {
    return Promise.reject(new ApiError('请选择要上传的 .zip 文件', {
      code: 'PACKAGE_FILE_MISSING',
      kind: 'client',
    }))
  }
  if (typeof FormData !== 'function') {
    return Promise.reject(new ApiError('当前环境不支持 FormData，无法上传 Trace 包', {
      code: 'FORM_DATA_UNAVAILABLE',
      kind: 'client',
    }))
  }
  const formData = new FormData()
  const name = filename || file.name || 'trace-package.zip'
  formData.append('file', file, name)
  return apiRequest('/api/packages', {
    method: 'POST',
    formData,
    timeoutMs: 240000,
  })
}

export function getPackage(packageId) {
  return apiRequest(`/api/packages/${encodeURIComponent(packageId)}`, { timeoutMs: 12000 })
}

export function createRun(payload) {
  return apiRequest('/api/runs', {
    method: 'POST',
    body: payload || {},
    timeoutMs: 60000,
  })
}

export function getRun(runId, options = {}) {
  return apiRequest(`/api/runs/${encodeURIComponent(runId)}`, { timeoutMs: 12000, ...options })
}

export function getRunResult(runId, options = {}) {
  return apiRequest(`/api/runs/${encodeURIComponent(runId)}/result`, { timeoutMs: 12000, ...options })
}

/**
 * Trigger replay for a run: POST /api/runs/{run_id}/replay.
 * Backend returns 202 {accepted, queued, state:'QUEUED', job_id, ...}; 409
 * conflicts and 503 REPLAY_ADAPTER_NOT_CONFIGURED are thrown as ApiError with
 * the real code/message/details.
 */
export function startRunReplay(runId, options = {}) {
  return apiRequest(`/api/runs/${encodeURIComponent(runId)}/replay`, {
    method: 'POST',
    body: {},
    timeoutMs: 30000,
    ...options,
  })
}

/**
 * Fetch the full replay-result-1 object.  If replay is not completed or no
 * valid result is available the backend returns 409 with
 * REPLAY_NOT_COMPLETED / REPLAY_RESULT_UNAVAILABLE / REPLAY_RESULT_INVALID; the
 * UI must show those errors instead of treating them as a valid verdict.
 */
export function getReplayResult(runId, options = {}) {
  return apiRequest(`/api/runs/${encodeURIComponent(runId)}/replay-result`, {
    timeoutMs: 15000,
    ...options,
  })
}

/**
 * Fetch an artifact through its API-provided URL.  JSON media types are parsed;
 * text artifacts are returned as strings.
 */
export function fetchArtifact(artifact, timeoutMs = 15000) {
  const url = typeof artifact === 'string' ? artifact : artifact && artifact.url
  const mediaType = typeof artifact === 'object' && artifact ? (artifact.media_type || '') : ''
  const json = /json/i.test(mediaType) || /\.json(?:\?|$)/i.test(url || '')
  return apiRequest(url, { timeoutMs, expectJson: json })
}

export function openUrl(url) {
  if (!url) return
  if (typeof window !== 'undefined' && typeof window.open === 'function') {
    window.open(url, '_blank', 'noopener,noreferrer')
  }
}
