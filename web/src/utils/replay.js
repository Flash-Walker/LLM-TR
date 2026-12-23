/**
 * Replay / five-state verdict / Oracle evidence helpers (LT-WO-14).
 *
 * Pure functions shared by the detail page and Node tests.  All verdict labels
 * come from the API replay/result/replay-result objects; legacy raw
 * ``bug_reproduced`` is never used as a verdict source.
 */

export const ORACLE_STATUSES = ['TARGET_VIOLATION', 'NOT_REPRODUCED', 'PRECONDITION_MISSING', 'NOT_EVALUABLE']
export const EXECUTION_STATUSES = ['COMPLETED', 'INVALID_TRACE', 'PRECONDITION_MISSING', 'EXECUTION_UNRESOLVED', 'INFRA_ERROR', 'DEVICE_MISMATCH']
export const TERMINAL_REPLAY_STATUSES = ['COMPLETED', 'INVALID_RESULT', 'EXECUTION_FAILED', 'ADAPTER_ERROR', 'INTERRUPTED']
export const ACTIVE_REPLAY_STATES = ['QUEUED', 'REPLAYING']

export const REPLAY_RESULT_ERROR_HINTS = {
  REPLAY_NOT_COMPLETED: {
    title: '回放尚未完成',
    hint: '仅当回放完成并写出有效的 replay-result-1.json 后才展示 Oracle 证据；当前不能作为有效 VERDICT。',
    tone: 'pending',
  },
  REPLAY_RESULT_UNAVAILABLE: {
    title: '回放结果不可用',
    hint: '该 run 可能已结束但没有有效结果（例如 invalid_result 或无有效 replay-result-1）；不得把它渲染成有效判定。',
    tone: 'danger',
  },
  REPLAY_RESULT_INVALID: {
    title: '回放结果未通过校验',
    hint: 'replay-result-1 失效或证据绑定不通过；不得把它渲染成有效判定。',
    tone: 'danger',
  },
  REPLAY_ADAPTER_NOT_CONFIGURED: {
    title: '默认后端未配置回放 adapter',
    hint: '默认只读服务返回 503；需以显式 --replay-adapter local-device（真实设备还需 --allow-real-device）启动。',
    tone: 'warn',
  },
  REPLAY_ALREADY_ACTIVE: {
    title: '回放任务已在进行中',
    hint: '该 run 已处于 QUEUED / REPLAYING；不要重复入队（409）。',
    tone: 'warn',
  },
  REPLAY_ALREADY_FINISHED: {
    title: '回放已结束',
    hint: 'VERDICT 后不可再次触发回放（409）；如需重新回放请创建新 run。',
    tone: 'warn',
  },
  RUN_NOT_VALIDATED: {
    title: '仅 VALIDATED 状态允许触发回放',
    hint: '当前 state 不满足 VALIDATED（409）；请先完成离线确定性校验。',
    tone: 'warn',
  },
}

function firstDefined(...values) {
  for (const value of values) {
    if (value !== undefined) return value
  }
  return undefined
}

function rawScalar(value) {
  if (value === null || value === undefined) return 'null'
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  return String(value)
}

export function targetReproducedView(value) {
  if (value === true) {
    return { raw: 'true', label: 'true · 目标复现（Target Reproduced）', short: 'true', tone: 'danger', isTarget: true }
  }
  if (value === false) {
    return { raw: 'false', label: 'false · 未复现（Not Reproduced）', short: 'false', tone: 'ok', isTarget: false }
  }
  return { raw: 'null', label: 'null · 未评估（Not Evaluated）', short: '未评估（Not Evaluated）', tone: 'pending', isTarget: null }
}

export function executionStatusView(status) {
  const raw = status === undefined ? null : status
  const labels = {
    COMPLETED: 'COMPLETED · 已完成（Completed）',
    INVALID_TRACE: 'INVALID_TRACE · 无效轨迹（Invalid Trace / 未执行 Not Executed）',
    PRECONDITION_MISSING: 'PRECONDITION_MISSING · 前置缺失（Precondition Missing / 未执行 Not Executed）',
    EXECUTION_UNRESOLVED: 'EXECUTION_UNRESOLVED · 执行未解决（Execution Unresolved）',
    INFRA_ERROR: 'INFRA_ERROR · 基础设施错误（Infrastructure Error）',
    DEVICE_MISMATCH: 'DEVICE_MISMATCH · 设备不匹配（Device Mismatch）',
  }
  return { raw: raw === null ? 'null' : String(raw), label: labels[raw] || (raw ? String(raw) : '未执行 / 未提供') }
}

export function oracleStatusView(status) {
  const raw = status === undefined ? null : status
  const labels = {
    TARGET_VIOLATION: '目标违规（Target Violation / TARGET_VIOLATION）',
    NOT_REPRODUCED: '未复现（Not Reproduced / NOT_REPRODUCED）',
    PRECONDITION_MISSING: '前置缺失（Precondition Missing / PRECONDITION_MISSING）· 未达成目标判定（Target Not Reached）',
    NOT_EVALUABLE: '未评估（Not Evaluated / NOT_EVALUABLE）',
  }
  const tones = {
    TARGET_VIOLATION: 'danger',
    NOT_REPRODUCED: 'ok',
    PRECONDITION_MISSING: 'warn',
    NOT_EVALUABLE: 'pending',
  }
  return {
    raw: raw === null ? 'null' : String(raw),
    label: labels[raw] || (raw ? String(raw) : '未评估 / 未提供'),
    tone: tones[raw] || 'pending',
    isNotEvaluable: raw === 'NOT_EVALUABLE' || raw === null || raw === undefined,
    isPreconditionMissing: raw === 'PRECONDITION_MISSING',
    isTargetViolation: raw === 'TARGET_VIOLATION',
  }
}

export function verdictKindView(kind) {
  const raw = kind === undefined ? null : kind
  const labels = {
    oracle_verdict: 'Oracle 判定（oracle_verdict / Oracle Verdict）',
    not_evaluated: '未评估（not_evaluated / Not Evaluated，非 Oracle 判定）',
    execution_failed: '执行失败（execution_failed / Execution Failed）',
    invalid_result: '无效结果（invalid_result / Invalid Result，不构成判定）',
    adapter_error: '适配器错误（adapter_error / Adapter Error）',
    interrupted: '已中断（interrupted / Interrupted）',
  }
  return { raw: raw === null ? 'null' : String(raw), label: labels[raw] || (raw ? String(raw) : '未产出') }
}

export function replayStatusView(status) {
  const raw = status === undefined ? null : status
  const labels = {
    NOT_STARTED: '未执行（NOT_STARTED / Not Started）',
    QUEUED: '队列中（QUEUED / Queued）',
    REPLAYING: '回放中（REPLAYING / Replaying）',
    COMPLETED: '已完成（COMPLETED / Completed）',
    INVALID_RESULT: '无效结果（INVALID_RESULT / Invalid Result）',
    EXECUTION_FAILED: '执行失败（EXECUTION_FAILED / Execution Failed）',
    ADAPTER_ERROR: '适配器错误（ADAPTER_ERROR / Adapter Error）',
    INTERRUPTED: '已中断（INTERRUPTED / Interrupted）',
  }
  return { raw: raw === null ? 'null' : String(raw), label: labels[raw] || (raw ? String(raw) : '未执行') }
}

export function classifyReplayResultError(error) {
  const code = error && error.code ? String(error.code) : 'UNKNOWN_ERROR'
  const status = error && error.status !== undefined ? error.status : null
  const message = error && error.message ? String(error.message) : String(error || '未知错误（Unknown Error）')
  const details = error && error.details !== undefined ? error.details : null
  const preset = REPLAY_RESULT_ERROR_HINTS[code] || {
    title: '回放 / 结果请求失败',
    hint: '展示真实错误码与 message；不得将失败结果显示为有效 VERDICT。',
    tone: 'danger',
  }
  return {
    code,
    status,
    message,
    details,
    title: preset.title,
    hint: preset.hint,
    tone: preset.tone,
    isResultError: code === 'REPLAY_NOT_COMPLETED' || code.startsWith('REPLAY_RESULT'),
  }
}

export function isImagePath(path) {
  return /\.(png|jpe?g|webp|gif)(?:[?#].*)?$/i.test(String(path || ''))
}

export function isTextPreviewPath(path) {
  return /\.(xml|json|jsonl|txt|log|md|csv)(?:[?#].*)?$/i.test(String(path || ''))
}

export function replayArtifactUrl(runId, artifactPath) {
  if (!runId || !artifactPath) return ''
  const encoded = String(artifactPath)
    .split('/')
    .filter((part) => part !== '')
    .map((part) => encodeURIComponent(part))
    .join('/')
  return `/api/runs/${encodeURIComponent(runId)}/artifacts/${encoded}`
}

export function normalizeReplayError(error) {
  if (!error) {
    return { code: 'UNKNOWN_ERROR', status: null, message: '未知错误', details: null }
  }
  return {
    code: error.code || `HTTP_${error.status || 'ERROR'}`,
    status: error.status === undefined ? null : error.status,
    message: error.message || String(error),
    details: error.details === undefined ? null : error.details,
  }
}

export function isReplayTerminal(run) {
  if (!run || typeof run !== 'object') return false
  const state = run.state || null
  const status = run.replay && run.replay.status ? run.replay.status : null
  if (state === 'VERDICT') return true
  if (state && state !== 'VALIDATED' && state !== 'QUEUED' && state !== 'REPLAYING') return true
  if (status && TERMINAL_REPLAY_STATUSES.includes(status)) return true
  return false
}

/**
 * Poll GET /api/runs/{id} until VERDICT/terminal, error, cancellation or a
 * bounded timeout/attempt limit.  Never schedules after stop/terminal/error.
 */
export function createReplayPoller(options = {}) {
  const fetchRun = options.fetchRun
  const onUpdate = typeof options.onUpdate === 'function' ? options.onUpdate : () => {}
  const onTerminal = typeof options.onTerminal === 'function' ? options.onTerminal : () => {}
  const onError = typeof options.onError === 'function' ? options.onError : () => {}
  const intervalMs = Number.isFinite(Number(options.intervalMs)) ? Math.max(0, Number(options.intervalMs)) : 1200
  const maxAttempts = Number.isFinite(Number(options.maxAttempts)) ? Math.max(1, Number(options.maxAttempts)) : 180
  const timeoutMs = Number.isFinite(Number(options.timeoutMs)) ? Math.max(1, Number(options.timeoutMs)) : 240000
  const schedule = typeof options.setTimeoutImpl === 'function' ? options.setTimeoutImpl : setTimeout
  const cancel = typeof options.clearTimeoutImpl === 'function' ? options.clearTimeoutImpl : clearTimeout
  const now = typeof options.nowImpl === 'function' ? options.nowImpl : Date.now
  if (typeof fetchRun !== 'function') {
    throw new Error('createReplayPoller requires fetchRun')
  }

  let active = false
  let attempts = 0
  let timer = null
  let startedAt = 0
  let stoppedReason = null
  let lastRun = null
  let terminalNotified = false

  function clearTimer() {
    if (timer !== null) {
      cancel(timer)
      timer = null
    }
  }

  function stop(reason = 'stopped') {
    const wasActive = active
    active = false
    stoppedReason = reason || stoppedReason || 'stopped'
    clearTimer()
    return wasActive
  }

  async function tick() {
    timer = null
    if (!active) return
    if (attempts >= maxAttempts) {
      stop('max_attempts')
      onError({
        code: 'REPLAY_POLL_TIMEOUT',
        message: `回放轮询超过最大次数（${maxAttempts}），已停止轮询，不会无限循环。`,
        details: { attempts, max_attempts: maxAttempts, last_state: lastRun && lastRun.state },
        status: null,
      })
      return
    }
    if (now() - startedAt > timeoutMs) {
      stop('timeout')
      onError({
        code: 'REPLAY_POLL_TIMEOUT',
        message: `回放轮询超过时限（${timeoutMs} ms），已停止轮询，不会无限循环。`,
        details: { attempts, timeout_ms: timeoutMs, last_state: lastRun && lastRun.state },
        status: null,
      })
      return
    }
    attempts += 1
    let run
    try {
      run = await fetchRun()
    } catch (error) {
      if (!active) return
      stop('error')
      onError(normalizeReplayError(error))
      return
    }
    if (!active) return
    lastRun = run
    try {
      onUpdate(run)
    } catch (error) {
      // UI callback failures must not break poll termination semantics.
    }
    if (!active) return
    if (isReplayTerminal(run)) {
      clearTimer()
      active = false
      stoppedReason = 'terminal'
      if (!terminalNotified) {
        terminalNotified = true
        onTerminal(run)
      }
      return
    }
    timer = schedule(tick, intervalMs)
  }

  function start() {
    if (active) return
    active = true
    terminalNotified = false
    stoppedReason = null
    attempts = 0
    startedAt = now()
    clearTimer()
    timer = schedule(tick, 0)
  }

  return {
    start,
    stop,
    isActive: () => active,
    getAttempts: () => attempts,
    getStoppedReason: () => stoppedReason,
    getLastRun: () => lastRun,
  }
}

export function replayActionModel(run, options = {}) {
  const state = run && run.state ? String(run.state) : '—'
  const polling = Boolean(options.polling)
  const busy = Boolean(options.busy)
  const canStart = state === 'VALIDATED' && !polling && !busy
  let hint = ''
  if (state === 'VALIDATED') {
    hint = 'POST /api/runs/{id}/replay。默认只读后端返回 503 REPLAY_ADAPTER_NOT_CONFIGURED；成功 202 后自动轮询 QUEUED → REPLAYING → VERDICT。'
  } else if (state === 'QUEUED' || state === 'REPLAYING') {
    hint = '回放进行中，自动轮询；进入 VERDICT、出错或离开页面时停止轮询。'
  } else if (state === 'VERDICT') {
    hint = '回放已结束（VERDICT）；不可再次触发（409 REPLAY_ALREADY_FINISHED）。'
  } else {
    hint = `仅 state=VALIDATED 允许触发回放；当前 state=${state}，POST 将返回 409 RUN_NOT_VALIDATED。`
  }
  return {
    state,
    canStart,
    disabled: !canStart,
    polling,
    busy,
    label: busy ? '提交中…' : polling ? '轮询中…' : '开始回放',
    hint,
    endpoint: 'POST /api/runs/{id}/replay · GET /api/runs/{id}',
  }
}

export function buildReplayModel({ run, result, replayResult, replayResultError, health } = {}) {
  const safeRun = run || {}
  const safeResult = result || {}
  const rp = safeRun.replay || safeResult.replay || {}
  const verdict = safeRun.verdict || rp.verdict || {}
  const rr = replayResult && typeof replayResult === 'object' ? replayResult : null
  const rrError = replayResultError || null

  const rrExecution = rr ? rr.execution_status : undefined
  const rrOracle = rr ? rr.oracle_status : undefined
  const executionRaw = firstDefined(rrExecution, rp.execution_status, verdict.execution_status, null)
  const oracleRaw = firstDefined(rrOracle, rp.oracle_status, verdict.oracle_status, safeRun.state === 'VALIDATED' ? 'NOT_EVALUABLE' : null)
  const targetRaw = rr ? firstDefined(rr.target_reproduced, null) : firstDefined(rp.target_reproduced, verdict.target_reproduced, null)
  const replayStatusRaw = firstDefined(rp.status, null)
  const verdictKindRaw = firstDefined(verdict.kind, rp.verdict && rp.verdict.kind, null)
  const isReplayResult = firstDefined(safeRun.is_replay_result, safeResult.is_replay_result, rp.is_replay_result, rp.verdict && rp.verdict.is_replay_result, null)
  const deviceStarted = firstDefined(safeRun.device_started, safeResult.device_started, rp.device_started, null)
  const fixture = firstDefined(safeRun.fixture, safeResult.fixture, rp.fixture, null)
  const realModelCalled = firstDefined(safeRun.real_model_called, safeResult.real_model_called, null)
  const oracleVerdictAllowed = firstDefined(rp.oracle_verdict_allowed, null)
  const requireDeviceProfile = firstDefined(rp.require_device_profile, null)
  const adapter = rp.adapter || null
  const flags = firstDefined(safeRun.flags, safeResult.flags, rp.flags, null)
  const bindingRaw = rp.request_binding || null
  const binding = {
    available: Boolean(bindingRaw || rp.root_request_sha256),
    root_request_path: bindingRaw && bindingRaw.root_request_path ? bindingRaw.root_request_path : 'request.json',
    root_request_sha256: firstDefined(rp.root_request_sha256, bindingRaw && bindingRaw.root_request_sha256, safeRun.request && safeRun.request.sha256, null),
    root_request_matches_record: bindingRaw ? bindingRaw.root_request_matches_record : null,
    root_request_replay_recorded_sha256: bindingRaw ? bindingRaw.root_request_replay_recorded_sha256 : null,
    child_request_path: bindingRaw ? bindingRaw.child_request_path : (rr && rr.evidence ? rr.evidence.request || null : null),
    child_request_sha256: bindingRaw ? bindingRaw.child_request_sha256 : null,
    evidence_request_path: bindingRaw ? bindingRaw.evidence_request_path : (rr && rr.evidence ? rr.evidence.request || null : null),
    bindings_separate: bindingRaw ? bindingRaw.bindings_separate : null,
    child_request_is_symlink: bindingRaw ? bindingRaw.child_request_is_symlink : null,
    root_request_is_symlink: bindingRaw ? bindingRaw.root_request_is_symlink : null,
    schema: bindingRaw ? bindingRaw.schema : null,
  }

  const execution = executionStatusView(executionRaw)
  const oracle = oracleStatusView(oracleRaw)
  const target = targetReproducedView(targetRaw)
  const replayStatus = replayStatusView(replayStatusRaw)
  const verdictKind = verdictKindView(verdictKindRaw)

  const isInvalidResult = verdictKindRaw === 'invalid_result' || replayStatusRaw === 'INVALID_RESULT'
  const isNotExecuted = replayStatusRaw === 'NOT_STARTED' || (replayStatusRaw === null && safeRun.state === 'VALIDATED')
  const isActive = ACTIVE_REPLAY_STATES.includes(safeRun.state) || ACTIVE_REPLAY_STATES.includes(replayStatusRaw)
  const isExecutionFailed = !isInvalidResult && oracleRaw === 'NOT_EVALUABLE' && executionRaw && executionRaw !== 'COMPLETED'
  const isNotEvaluable = !isInvalidResult && !isNotExecuted && oracleRaw === 'NOT_EVALUABLE'
  const isPreconditionMissing = oracleRaw === 'PRECONDITION_MISSING'
  const isTargetViolation = oracleRaw === 'TARGET_VIOLATION'
  const isNotReproduced = oracleRaw === 'NOT_REPRODUCED'
  const hasValidReplayResult = Boolean(rr) && !rrError && isReplayResult === true
  const hasValidOracleVerdict = hasValidReplayResult && (isTargetViolation || isNotReproduced || isPreconditionMissing)
  const hasReplayEvidence = hasValidReplayResult

  let verdictPill
  if (rrError) {
    const classified = classifyReplayResultError(rrError)
    let label = '结果不可用（Result Unavailable）'
    if (isInvalidResult) label = '无效结果 · 不构成判定（Invalid Result · Not a Verdict）'
    else if (classified.code === 'REPLAY_NOT_COMPLETED') label = '未完成 / 未执行（Not Completed / Not Executed）'
    else if (classified.code === 'REPLAY_RESULT_INVALID') label = '结果失效 · 不构成判定（Invalid Result · Not a Verdict）'
    verdictPill = {
      key: classified.code,
      label,
      tone: classified.tone,
    }
  } else if (isInvalidResult) {
    verdictPill = { key: 'INVALID_RESULT', label: '无效结果 · 不构成判定', tone: 'danger' }
  } else if (isActive || safeRun.state === 'QUEUED' || safeRun.state === 'REPLAYING') {
    verdictPill = { key: isActive ? (safeRun.state || replayStatusRaw) : 'ACTIVE', label: replayStatus.short, tone: 'warn' }
  } else if (isNotExecuted) {
    verdictPill = { key: 'NOT_EXECUTED', label: '未执行', tone: 'pending' }
  } else if (isExecutionFailed) {
    verdictPill = { key: 'EXECUTION_FAILED', label: `${execution.raw} · 未评估（Not Evaluated）`, tone: 'danger' }
  } else if (isTargetViolation) {
    verdictPill = { key: 'TARGET_VIOLATION', label: '目标违规（Target Violation）', tone: 'danger' }
  } else if (isNotReproduced) {
    verdictPill = { key: 'NOT_REPRODUCED', label: '未复现（Not Reproduced）', tone: 'ok' }
  } else if (isPreconditionMissing) {
    verdictPill = { key: 'PRECONDITION_MISSING', label: '前置缺失 · 未判定目标', tone: 'warn' }
  } else if (isNotEvaluable) {
    verdictPill = { key: 'NOT_EVALUABLE', label: '未评估（Not Evaluated）', tone: 'pending' }
  } else if (verdictKindRaw === 'adapter_error') {
    verdictPill = { key: 'ADAPTER_ERROR', label: '适配器错误', tone: 'danger' }
  } else if (verdictKindRaw === 'interrupted') {
    verdictPill = { key: 'INTERRUPTED', label: '已中断', tone: 'danger' }
  } else if (verdictKindRaw === 'oracle_verdict') {
    verdictPill = { key: 'ORACLE_VERDICT', label: 'Oracle 判定', tone: 'outline' }
  } else {
    verdictPill = { key: 'UNKNOWN', label: '未判定', tone: 'pending' }
  }

  const notEvaluableReasons = []
  if (oracleRaw === 'NOT_EVALUABLE') {
    if (isNotExecuted) {
      notEvaluableReasons.push('离线阶段未执行回放 / Oracle（Offline replay/Oracle not executed; replay.status=NOT_STARTED, is_replay_result=false）。')
    }
    if (isExecutionFailed) {
      notEvaluableReasons.push(`execution_status=${executionRaw}；Oracle 不评估（Oracle not evaluated: NOT_EVALUABLE, target_reproduced=null）。`)
    }
    if (rr && Array.isArray(rr.errors)) {
      for (const err of rr.errors) {
        if (err && (err.code || err.message)) notEvaluableReasons.push(`${err.code || 'ERROR'}：${err.message || ''}`)
      }
    }
    if (Array.isArray(safeRun.errors) && safeRun.errors.length) {
      for (const err of safeRun.errors) {
        if (err && (err.code || err.message)) notEvaluableReasons.push(`run.error ${err.code || 'ERROR'}：${err.message || ''}`)
      }
    }
    if (Array.isArray(rp.errors) && rp.errors.length) {
      for (const err of rp.errors) {
        if (err && (err.code || err.message)) notEvaluableReasons.push(`replay.error ${err.code || 'ERROR'}：${err.message || ''}`)
      }
    }
    if (!notEvaluableReasons.length && verdictKindRaw === 'not_evaluated') {
      notEvaluableReasons.push(`verdict.kind=not_evaluated；oracle_verdict_allowed=${rawScalar(oracleVerdictAllowed)}；adapter=${adapter ? adapter.name || adapter.kind : '未提供（Not Provided）'}。Oracle 判定未启用/未评估（Oracle verdict not enabled / not evaluated），target_reproduced=null（未评估 Not Evaluated）。`)
    }
    if (!notEvaluableReasons.length) {
      notEvaluableReasons.push(`oracle_status=NOT_EVALUABLE；target_reproduced=null（未评估 Not Evaluated）；verdict.kind=${verdictKindRaw || 'null'}；API 未提供更多 error 明细（no more error details from API）。`)
    }
  }

  const effectiveFlags = {
    mock: firstDefined(safeRun.mock, safeResult.mock, null),
    mock_candidate_note: 'mock 指候选来源（candidate source）；adapter.is_mock 表示回放适配器（replay adapter），两者独立（independent）。',
    device_started: deviceStarted,
    real_model_called: realModelCalled,
    replay_started: firstDefined(safeRun.replay_started, safeResult.replay_started, null),
    offline_only: firstDefined(safeRun.offline_only, safeResult.offline_only, null),
    reserved_states_entered: firstDefined(safeRun.reserved_states_entered, safeResult.reserved_states_entered, null),
    oracle_verdict_allowed: oracleVerdictAllowed,
    require_device_profile: requireDeviceProfile,
    oracle_verdict_capability: health && health.oracle_verdict_capability !== undefined ? health.oracle_verdict_capability : null,
    replay_adapter_configured: health && health.replay_adapter_configured !== undefined ? health.replay_adapter_configured : null,
    replay_real_device_enabled: health && health.replay_real_device_enabled !== undefined ? health.replay_real_device_enabled : null,
  }

  return {
    state: safeRun.state || null,
    status: safeRun.status || null,
    execution,
    oracle,
    target,
    replayStatus,
    verdictKind,
    isReplayResult,
    deviceStarted,
    fixture,
    realModelCalled,
    oracleVerdictAllowed,
    requireDeviceProfile,
    adapter,
    flags,
    effectiveFlags,
    binding,
    isInvalidResult,
    isNotExecuted,
    isActive,
    isExecutionFailed,
    isNotEvaluable,
    isPreconditionMissing,
    isTargetViolation,
    isNotReproduced,
    hasValidReplayResult,
    hasValidOracleVerdict,
    hasReplayEvidence,
    verdictPill,
    notEvaluableReasons,
    resultError: rrError ? classifyReplayResultError(rrError) : null,
    replayResultAvailable: Boolean(rr) && !rrError,
    replayResultError: rrError,
    raw: {
      execution_status: executionRaw,
      oracle_status: oracleRaw,
      target_reproduced: targetRaw,
      replay_status: replayStatusRaw,
      verdict_kind: verdictKindRaw,
      is_replay_result: isReplayResult,
      device_started: deviceStarted,
      fixture,
      real_model_called: realModelCalled,
      oracle_verdict_allowed: oracleVerdictAllowed,
    },
  }
}

function eventSummary(item) {
  if (item === null || item === undefined) return '—'
  if (typeof item === 'string') return item
  if (typeof item !== 'object') return String(item)
  const eventId = item.event_id || item.id || null
  const reason = item.reason
  let reasonText = ''
  if (typeof reason === 'string') reasonText = reason
  else if (reason && typeof reason === 'object') reasonText = reason.code ? `${reason.code}${reason.message ? ' · ' + reason.message : ''}` : JSON.stringify(reason)
  return [eventId, reasonText].filter(Boolean).join(' · ') || JSON.stringify(item)
}

export function buildEvidenceView({ replayResult, replayResultError, run, result, artifacts } = {}) {
  const rr = replayResult && typeof replayResult === 'object' ? replayResult : null
  const rrError = replayResultError || null
  const safeRun = run || {}
  const safeResult = result || {}
  const artifactList = Array.isArray(artifacts) ? artifacts : (Array.isArray(safeRun.artifacts) ? safeRun.artifacts : (Array.isArray(safeResult.artifacts) ? safeResult.artifacts : []))
  const artifactByPath = {}
  for (const artifact of artifactList) {
    if (artifact && artifact.path) artifactByPath[artifact.path] = artifact
  }
  const runId = safeRun.run_id || safeResult.run_id || ''
  if (rrError) {
    return {
      available: false,
      reason: classifyReplayResultError(rrError),
      error: rrError,
      oracleStatus: null,
      violation_details: [],
      groups: [],
      evidenceFiles: [],
      screenshot: null,
      xmlEvidence: null,
      evidencePaths: [],
      raw: null,
    }
  }
  if (!rr) {
    return {
      available: false,
      reason: null,
      error: null,
      oracleStatus: null,
      violation_details: [],
      groups: [],
      evidenceFiles: [],
      screenshot: null,
      xmlEvidence: null,
      evidencePaths: [],
      raw: null,
    }
  }
  const oracleStatus = rr.oracle_status || null
  const violationDetails = (Array.isArray(rr.violation_details) ? rr.violation_details : []).map((item, index) => {
    const v = item && typeof item === 'object' ? item : {}
    const evidencePath = v.evidence_path || ''
    return {
      index,
      observed: firstDefined(v.observed, '—'),
      expected: firstDefined(v.expected, '—'),
      step: firstDefined(v.step, '—'),
      event_id: firstDefined(v.event_id, '—'),
      pbt_id: firstDefined(v.pbt_id, '—'),
      code: firstDefined(v.code, '—'),
      context: firstDefined(v.context, '—'),
      evidence_path: evidencePath || '—',
      has_evidence_path: Boolean(evidencePath),
      is_image: isImagePath(evidencePath),
      is_text_preview: isTextPreviewPath(evidencePath),
      artifactUrl: evidencePath ? replayArtifactUrl(runId, evidencePath) : '',
      is_precondition_evidence: oracleStatus === 'PRECONDITION_MISSING',
    }
  })

  const groups = [
    { key: 'extra_violations', label: 'extra_violations', title: '额外违规', items: Array.isArray(rr.extra_violations) ? rr.extra_violations : [] },
    { key: 'unresolved_events', label: 'unresolved_events', title: '未解决事件', items: Array.isArray(rr.unresolved_events) ? rr.unresolved_events : [] },
    { key: 'skipped_events', label: 'skipped_events', title: '跳过事件（PBT 边界等）', items: Array.isArray(rr.skipped_events) ? rr.skipped_events : [] },
    { key: 'precondition_missing_events', label: 'precondition_missing_events', title: '缺失前置事件', items: Array.isArray(rr.precondition_missing_events) ? rr.precondition_missing_events : [] },
  ].map((group) => ({
    ...group,
    count: group.items.length,
    lines: group.items.map((item) => eventSummary(item)),
    rawText: (() => {
      try {
        return JSON.stringify(group.items, null, 2)
      } catch (error) {
        return String(group.items)
      }
    })(),
  }))

  const evidence = rr.evidence && typeof rr.evidence === 'object' ? rr.evidence : {}
  const evidenceFiles = (Array.isArray(evidence.files) ? evidence.files : []).map((item) => {
    const path = item && item.path ? item.path : ''
    return {
      path,
      kind: item && item.kind ? item.kind : '—',
      sha256: item && item.sha256 ? item.sha256 : '—',
      bytes: item && item.bytes !== undefined ? item.bytes : null,
      is_image: isImagePath(path),
      is_text_preview: isTextPreviewPath(path),
      artifactUrl: path ? replayArtifactUrl(runId, path) : '',
    }
  })
  const screenshotFile = evidenceFiles.find((file) => file.kind === 'replay_after_screenshot' || /(?:^|\/)replay_after\.(png|jpe?g|webp|gif)$/i.test(file.path))
    || evidenceFiles.find((file) => file.is_image && /screenshot/i.test(file.path))
  let screenshot = null
  if (screenshotFile) {
    screenshot = { path: screenshotFile.path, kind: screenshotFile.kind, artifactUrl: screenshotFile.artifactUrl, sha256: screenshotFile.sha256 }
  } else {
    const artifact = artifactByPath['replay/screenshots/replay_after.png'] || artifactByPath['screenshots/replay_after.png']
    if (artifact && artifact.path) {
      screenshot = { path: artifact.path, kind: 'replay_after_screenshot', artifactUrl: replayArtifactUrl(runId, artifact.path), sha256: artifact.sha256 || '—' }
    }
  }
  const xmlEvidence = evidenceFiles.find((file) => file.kind === 'replay_after_xml' || /(?:^|\/)replay_after\.xml$/i.test(file.path))
    || (evidence.xml_dir ? { path: `${evidence.xml_dir}/replay_after.xml`, kind: 'replay_after_xml', artifactUrl: replayArtifactUrl(runId, `${evidence.xml_dir}/replay_after.xml`) } : null)
  const evidencePaths = []
  const pushPath = (path, role) => {
    if (!path) return
    if (evidencePaths.some((item) => item.path === path)) return
    evidencePaths.push({ path, role, artifactUrl: replayArtifactUrl(runId, path), is_image: isImagePath(path) })
  }
  pushPath(evidence.manifest, 'manifest')
  pushPath(evidence.events, 'events')
  pushPath(evidence.oracle_result, 'oracle_result')
  pushPath(evidence.replay_log, 'replay_log')
  pushPath(evidence.candidate_trace, 'candidate_trace')
  pushPath(evidence.request, 'request')
  pushPath(evidence.device_profile, 'device_profile')
  pushPath(evidence.reset_xml, 'reset_xml')
  for (const file of evidenceFiles) pushPath(file.path, file.kind || 'evidence')

  return {
    available: true,
    reason: null,
    error: null,
    oracleStatus,
    violation_details: violationDetails,
    groups,
    evidenceFiles,
    screenshot,
    xmlEvidence,
    evidencePaths,
    raw: rr,
    errors: Array.isArray(rr.errors) ? rr.errors : [],
    summary: {
      violationCount: violationDetails.length,
      extraCount: groups[0].count,
      unresolvedCount: groups[1].count,
      skippedCount: groups[2].count,
      preconditionCount: groups[3].count,
      evidenceFileCount: evidenceFiles.length,
      observed: violationDetails.length ? violationDetails[0].observed : null,
      expected: violationDetails.length ? violationDetails[0].expected : null,
      step: violationDetails.length ? violationDetails[0].step : null,
    },
  }
}

export function summarizeEvidencePill(evidence, model) {
  if (evidence && evidence.error) {
    const classified = classifyReplayResultError(evidence.error)
    return { label: classified.code, tone: classified.tone }
  }
  if (!evidence || !evidence.available) {
    return { label: '无结果', tone: 'pending' }
  }
  const oracle = model ? model.oracle : oracleStatusView(evidence.oracleStatus)
  if (oracle.isTargetViolation) return { label: `TARGET_VIOLATION · ${evidence.summary.violationCount} 条证据`, tone: 'danger' }
  if (oracle.isPreconditionMissing) return { label: 'PRECONDITION_MISSING · 缺失前置', tone: 'warn' }
  if (oracle.isNotEvaluable) return { label: 'NOT_EVALUABLE · 未评估', tone: 'pending' }
  if (oracle.raw === 'NOT_REPRODUCED') return { label: 'NOT_REPRODUCED · 未复现', tone: 'ok' }
  return { label: 'RESULT AVAILABLE', tone: 'outline' }
}
