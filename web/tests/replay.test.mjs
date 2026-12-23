// LT-WO-14 Web tests: replay 202/409/503, polling to terminal, five-state and
// Oracle evidence rendering (pure helpers + real HTTP client calls to a local
// fake server).  No real backend/device/Replayer is touched.
import assert from 'node:assert/strict'
import http from 'node:http'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import test from 'node:test'

import {
  ApiError,
  getReplayResult,
  getRun,
  startRunReplay,
  toErrorView,
} from '../src/api/client.js'
import {
  buildEvidenceView,
  buildReplayModel,
  classifyReplayResultError,
  createReplayPoller,
  executionStatusView,
  isImagePath,
  oracleStatusView,
  replayActionModel,
  replayArtifactUrl,
  replayStatusView,
  summarizeEvidencePill,
  targetReproducedView,
  verdictKindView,
} from '../src/utils/replay.js'

const HERE = dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = resolve(HERE, '..', '..')

async function loadEvidence() {
  return JSON.parse(await readFile(resolve(HERE, '..', 'docs', 'verify', 'lt14_api_evidence.json'), 'utf8'))
}

function errorFrom(response) {
  const detail = response && response.body && response.body.detail ? response.body.detail : {}
  return new ApiError(detail.message || 'error', {
    status: response.status,
    code: detail.code || `HTTP_${response.status}`,
    details: detail.details === undefined ? null : detail.details,
    kind: 'http',
  })
}

function startFakeServer() {
  const counts = { ok: 0, alwaysqueued: 0, pollerror: 0, replayPosts: 0, resultGets: 0 }
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1')
    const path = url.pathname
    const send = (status, body, headers = {}) => {
      const text = JSON.stringify(body)
      res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', ...headers })
      res.end(text)
    }
    if (req.method === 'POST' && path === '/api/runs/ok/replay') {
      counts.replayPosts += 1
      return send(202, { accepted: true, queued: true, run_id: 'ok', state: 'QUEUED', job_id: 'replay-unit-1', adapter: { kind: 'device-subprocess', name: 'local-device-replay-adapter', is_mock: false }, replay: { status: 'QUEUED', job_id: 'replay-unit-1' } }, { 'X-Run-State': 'QUEUED' })
    }
    if (req.method === 'POST' && path === '/api/runs/finished/replay') {
      return send(409, { detail: { code: 'REPLAY_ALREADY_FINISHED', message: 'replay already finished for this run; create a new run to replay again', run_id: 'finished', details: { state: 'VERDICT', replay_status: 'COMPLETED' } } })
    }
    if (req.method === 'POST' && path === '/api/runs/active/replay') {
      return send(409, { detail: { code: 'REPLAY_ALREADY_ACTIVE', message: 'replay job is already QUEUED; duplicate enqueue rejected', run_id: 'active', details: { state: 'QUEUED', replay_status: 'QUEUED' } } })
    }
    if (req.method === 'POST' && path === '/api/runs/invalidstate/replay') {
      return send(409, { detail: { code: 'RUN_NOT_VALIDATED', message: "run state 'REDUCED' is not VALIDATED; replay can only be enqueued after deterministic validation", run_id: 'invalidstate', details: { state: 'REDUCED', required_state: 'VALIDATED' } } })
    }
    if (req.method === 'POST' && path === '/api/runs/noadapter/replay') {
      return send(503, { detail: { code: 'REPLAY_ADAPTER_NOT_CONFIGURED', message: 'no replay adapter is configured; LT-WO-11A never performs device operations implicitly and requires a replay adapter', run_id: 'noadapter', details: null } })
    }
    if (req.method === 'GET' && path === '/api/runs/ok') {
      counts.ok += 1
      const n = counts.ok
      if (n === 1) {
        return send(200, { run_id: 'ok', state: 'QUEUED', status: 'replay_queued', is_replay_result: false, replay: { status: 'QUEUED', job_id: 'replay-unit-1', oracle_status: 'NOT_EVALUABLE', execution_status: null, target_reproduced: null }, verdict: null })
      }
      if (n === 2) {
        return send(200, { run_id: 'ok', state: 'REPLAYING', status: 'replay_running', is_replay_result: false, replay: { status: 'REPLAYING', job_id: 'replay-unit-1', oracle_status: 'NOT_EVALUABLE', execution_status: null, target_reproduced: null }, verdict: null })
      }
      return send(200, {
        run_id: 'ok', state: 'VERDICT', status: 'ok', is_replay_result: true, device_started: true, real_model_called: false, fixture: null,
        replay: { status: 'COMPLETED', job_id: 'replay-unit-1', execution_status: 'COMPLETED', oracle_status: 'TARGET_VIOLATION', target_reproduced: true, is_replay_result: true, oracle_verdict_allowed: true, require_device_profile: true, adapter: { kind: 'device-subprocess', name: 'local-device-replay-adapter', is_mock: false }, verdict: { kind: 'oracle_verdict', execution_status: 'COMPLETED', oracle_status: 'TARGET_VIOLATION', target_reproduced: true, is_replay_result: true, is_oracle_verdict: true } },
        verdict: { kind: 'oracle_verdict', execution_status: 'COMPLETED', oracle_status: 'TARGET_VIOLATION', target_reproduced: true, is_replay_result: true, is_oracle_verdict: true },
      })
    }
    if (req.method === 'GET' && path === '/api/runs/alwaysqueued') {
      counts.alwaysqueued += 1
      return send(200, { run_id: 'alwaysqueued', state: 'QUEUED', status: 'replay_queued', is_replay_result: false, replay: { status: 'QUEUED', oracle_status: 'NOT_EVALUABLE', execution_status: null, target_reproduced: null }, verdict: null })
    }
    if (req.method === 'GET' && path === '/api/runs/pollerror') {
      counts.pollerror += 1
      return send(500, { detail: { code: 'INTERNAL_TEST_ERROR', message: 'fake poll failure', run_id: 'pollerror', details: null } })
    }
    if (req.method === 'GET' && path === '/api/runs/notcompleted/replay-result') {
      return send(409, { detail: { code: 'REPLAY_NOT_COMPLETED', message: 'replay-result-1 is not ready (state=VALIDATED, replay_status=NOT_STARTED)', run_id: 'notcompleted', details: { state: 'VALIDATED', replay_status: 'NOT_STARTED' } } })
    }
    if (req.method === 'GET' && path === '/api/runs/unavailable/replay-result') {
      return send(409, { detail: { code: 'REPLAY_RESULT_UNAVAILABLE', message: 'no valid replay-result-1 is available (state=VERDICT, replay_status=INVALID_RESULT)', run_id: 'unavailable', details: { state: 'VERDICT', replay_status: 'INVALID_RESULT', verdict: { kind: 'invalid_result', is_replay_result: false } } } })
    }
    if (req.method === 'GET' && path === '/api/runs/invalidresult/replay-result') {
      return send(409, { detail: { code: 'REPLAY_RESULT_INVALID', message: 'replay-result-1 failed validation; not usable as a verdict', run_id: 'invalidresult', details: { errors: [{ code: 'REPLAY_SCHEMA_INVALID', message: 'schema invalid' }] } } })
    }
    if (req.method === 'GET' && path === '/api/runs/static/replay-result') {
      counts.resultGets += 1
      return send(200, { schema_version: 'replay-result-1', run_id: 'static', execution_status: 'COMPLETED', oracle_status: 'NOT_EVALUABLE', target_reproduced: null, violation_details: [], extra_violations: [], unresolved_events: [], skipped_events: [], precondition_missing_events: [] })
    }
    return send(404, { detail: { code: 'RUN_NOT_FOUND', message: `no route for ${req.method} ${path}` } })
  })
  return new Promise((resolveServer) => {
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address()
      resolveServer({ server, port, base: `http://127.0.0.1:${port}`, counts })
    })
  })
}

test('label helpers cover all oracle / execution / target states', () => {
  assert.equal(targetReproducedView(true).label, 'true · 目标复现（Target Reproduced）')
  assert.equal(targetReproducedView(false).label, 'false · 未复现（Not Reproduced）')
  assert.equal(targetReproducedView(null).short, '未评估（Not Evaluated）')
  assert.equal(targetReproducedView(null).raw, 'null')
  assert.match(oracleStatusView('TARGET_VIOLATION').label, /目标违规/)
  assert.match(oracleStatusView('NOT_REPRODUCED').label, /未复现/)
  assert.match(oracleStatusView('PRECONDITION_MISSING').label, /前置缺失/)
  assert.doesNotMatch(oracleStatusView('PRECONDITION_MISSING').label, /目标复现/)
  assert.match(oracleStatusView('NOT_EVALUABLE').label, /未评估/)
  assert.match(executionStatusView('INVALID_TRACE').label, /INVALID_TRACE/)
  assert.match(executionStatusView('EXECUTION_UNRESOLVED').label, /EXECUTION_UNRESOLVED/)
  assert.match(verdictKindView('invalid_result').label, /无效结果/)
  assert.match(replayStatusView('NOT_STARTED').label, /未执行/)
  assert.equal(isImagePath('replay/screenshots/replay_after.png'), true)
  assert.equal(isImagePath('replay/xml/replay_after.xml'), false)
  assert.equal(replayArtifactUrl('run 1', 'replay/xml/replay_after.xml'), '/api/runs/run%201/artifacts/replay/xml/replay_after.xml')
})

test('real positive stage-B shape renders five-state and Oracle evidence without raw bug_reproduced', async () => {
  const evidence = await loadEvidence()
  const run = evidence.run.lt11c_stage_b_real_v1.body
  const result = evidence.result.lt11c_stage_b_real_v1.body
  const replayResult = evidence.replay_result.lt11c_stage_b_real_v1.body
  const model = buildReplayModel({ run, result, replayResult, replayResultError: null, health: evidence.health.body })
  assert.equal(model.execution.raw, 'COMPLETED')
  assert.equal(model.oracle.raw, 'TARGET_VIOLATION')
  assert.match(model.oracle.label, /目标违规/)
  assert.equal(model.target.raw, 'true')
  assert.equal(model.target.label, 'true · 目标复现（Target Reproduced）')
  assert.equal(model.replayStatus.raw, 'COMPLETED')
  assert.equal(model.verdictKind.raw, 'oracle_verdict')
  assert.equal(model.isReplayResult, true)
  assert.equal(model.deviceStarted, true)
  assert.equal(model.realModelCalled, false)
  assert.equal(model.oracleVerdictAllowed, true)
  assert.equal(model.hasValidOracleVerdict, true)
  assert.equal(model.verdictPill.key, 'TARGET_VIOLATION')
  assert.equal(model.binding.root_request_sha256, 'eb8813a0122b0eb12da568b160d008ad29d9a6e72e35ff210f0caf3d33fa2fe2')
  assert.equal(model.binding.child_request_path, 'replay/request.json')
  assert.equal(model.binding.root_request_matches_record, true)
  assert.equal(model.binding.bindings_separate, true)
  assert.equal(model.effectiveFlags.oracle_verdict_allowed, true)
  assert.equal(model.effectiveFlags.replay_adapter_configured, false) // default read-only server health
  assert.equal(model.effectiveFlags.replay_real_device_enabled, false)
  assert.equal(model.effectiveFlags.oracle_verdict_capability, false)
  assert.equal(model.raw.fixture, null)
  assert.equal(JSON.stringify(model).includes('bug_reproduced'), false)

  const view = buildEvidenceView({ replayResult, replayResultError: null, run, result, artifacts: run.artifacts })
  assert.equal(view.available, true)
  assert.equal(view.oracleStatus, 'TARGET_VIOLATION')
  assert.equal(view.violation_details.length, 1)
  const v = view.violation_details[0]
  assert.equal(v.observed, 'f}&(')
  assert.equal(v.expected, 'f}&(<%xW')
  assert.equal(v.step, 38)
  assert.equal(v.event_id, 'wiki_rename102_v2-line-000038')
  assert.equal(v.pbt_id, 'pbt-03')
  assert.equal(v.code, 'TITLE_TRUNCATED_PREFIX')
  assert.match(v.context, /truncated item_title/)
  assert.equal(v.evidence_path, 'replay/xml/replay_after.xml')
  assert.equal(v.artifactUrl, '/api/runs/lt11c_stage_b_real_v1/artifacts/replay/xml/replay_after.xml')
  assert.equal(v.is_image, false)
  assert.equal(view.screenshot.path, 'replay/screenshots/replay_after.png')
  assert.match(view.screenshot.artifactUrl, /artifacts\/replay\/screenshots\/replay_after\.png$/)
  assert.equal(view.groups.find((g) => g.key === 'unresolved_events').count, 0)
  assert.equal(view.groups.find((g) => g.key === 'skipped_events').count, 2)
  assert.equal(view.groups.find((g) => g.key === 'extra_violations').count, 0)
  assert.equal(view.groups.find((g) => g.key === 'precondition_missing_events').count, 0)
  assert.equal(view.summary.evidenceFileCount > 20, true)
  assert.match(summarizeEvidencePill(view, model).label, /TARGET_VIOLATION/)
})

test('offline VALIDATED + 409 REPLAY_NOT_COMPLETED never renders as a verdict', async () => {
  const evidence = await loadEvidence()
  const run = evidence.run.m3_upload_ui_v1.body
  const result = evidence.result.m3_upload_ui_v1.body
  const err = evidence.replay_result.m3_upload_ui_v1
  const replayResultError = toErrorView(errorFrom(err))
  const model = buildReplayModel({ run, result, replayResult: null, replayResultError, health: evidence.health.body })
  assert.equal(model.state, 'VALIDATED')
  assert.equal(model.isNotExecuted, true)
  assert.equal(model.isReplayResult, false)
  assert.equal(model.oracle.raw, 'NOT_EVALUABLE')
  assert.equal(model.target.raw, 'null')
  assert.equal(model.target.short, '未评估（Not Evaluated）')
  assert.equal(model.replayStatus.raw, 'NOT_STARTED')
  assert.equal(model.hasValidOracleVerdict, false)
  assert.equal(model.resultError.code, 'REPLAY_NOT_COMPLETED')
  assert.match(model.resultError.title, /尚未完成|尚未执行/)
  assert.equal(model.verdictPill.tone, 'pending')
  const action = replayActionModel(run)
  assert.equal(action.canStart, true)
  assert.equal(action.label, '开始回放')
  assert.equal(action.disabled, false)
  const view = buildEvidenceView({ replayResult: null, replayResultError, run, result })
  assert.equal(view.available, false)
  assert.equal(view.reason.code, 'REPLAY_NOT_COMPLETED')
  assert.equal(view.violation_details.length, 0)
  assert.equal(classifyReplayResultError(replayResultError).tone, 'pending')
  assert.equal(replayActionModel({ state: 'VERDICT' }).canStart, false)
})

test('non-target invalid_trace and not_evaluated render actual reasons and null target', async () => {
  const evidence = await loadEvidence()
  for (const runId of ['replay_stub_invalid_trace_v1', 'replay_stub_smoke_v1']) {
    const run = evidence.run[runId].body
    const result = evidence.result[runId].body
    const replayResult = evidence.replay_result[runId].body
    const model = buildReplayModel({ run, result, replayResult, replayResultError: null, health: evidence.health.body })
    assert.equal(model.target.raw, 'null')
    assert.equal(model.target.short, '未评估（Not Evaluated）')
    assert.equal(model.oracle.raw, 'NOT_EVALUABLE')
    assert.equal(model.oracle.isNotEvaluable, true)
    assert.equal(model.oracle.isPreconditionMissing, false)
    assert.equal(model.isReplayResult, true)
    assert.equal(model.hasValidOracleVerdict, false)
    assert.equal(model.isTargetViolation, false)
    assert.notEqual(model.verdictPill.key, 'TARGET_VIOLATION')
    assert.equal(JSON.stringify(model).includes('目标复现'), false)
    if (runId === 'replay_stub_invalid_trace_v1') {
      assert.equal(model.execution.raw, 'INVALID_TRACE')
      assert.equal(model.isExecutionFailed, true)
      assert.equal(model.verdictKind.raw, 'execution_failed')
      assert.match(model.verdictPill.label, /INVALID_TRACE/)
      assert.ok(model.notEvaluableReasons.some((line) => line.includes('UNSUPPORTED_ACTION')))
      const view = buildEvidenceView({ replayResult, replayResultError: null, run, result })
      assert.equal(view.violation_details.length, 0)
      assert.equal(view.groups.find((g) => g.key === 'skipped_events').count, 6)
      assert.equal(view.screenshot, null)
    } else {
      assert.equal(model.execution.raw, 'COMPLETED')
      assert.equal(model.verdictKind.raw, 'not_evaluated')
      assert.ok(model.notEvaluableReasons.some((line) => /not_evaluated|oracle_verdict_allowed=false/.test(line)))
      assert.equal(model.hasReplayEvidence, true)
    }
  }
})

test('invalid_result: is_replay_result=false + 409 REPLAY_RESULT_UNAVAILABLE is not a verdict', async () => {
  const evidence = await loadEvidence()
  const run = evidence.run.replay_stub_invalid_result_v1.body
  const result = evidence.result.replay_stub_invalid_result_v1.body
  const err = evidence.replay_result.replay_stub_invalid_result_v1
  assert.equal(err.status, 409)
  const replayResultError = toErrorView(errorFrom(err))
  const model = buildReplayModel({ run, result, replayResult: null, replayResultError, health: evidence.health.body })
  assert.equal(model.isInvalidResult, true)
  assert.equal(model.isReplayResult, false)
  assert.equal(model.verdictKind.raw, 'invalid_result')
  assert.equal(model.execution.raw, 'null')
  assert.equal(model.target.raw, 'null')
  assert.equal(model.target.short, '未评估（Not Evaluated）')
  assert.equal(model.hasValidReplayResult, false)
  assert.equal(model.hasValidOracleVerdict, false)
  assert.equal(model.resultError.code, 'REPLAY_RESULT_UNAVAILABLE')
  assert.equal(model.resultError.tone, 'danger')
  assert.equal(model.verdictPill.tone, 'danger')
  assert.equal(replayActionModel(run).canStart, false)
  const view = buildEvidenceView({ replayResult: null, replayResultError, run, result })
  assert.equal(view.available, false)
  assert.equal(view.reason.code, 'REPLAY_RESULT_UNAVAILABLE')
  assert.equal(view.violation_details.length, 0)
  assert.equal(JSON.stringify(model).includes('目标复现'), false)
})

test('PRECONDITION_MISSING and NOT_REPRODUCED never render as target reproduced', async () => {
  const lt13 = JSON.parse(await readFile(resolve(REPO_ROOT, 'runs', 'lt13_device_replay_v81_negative_v1', 'replay-result-1.json'), 'utf8'))
  const run = {
    run_id: lt13.run_id, state: 'VERDICT', status: 'ok', is_replay_result: true, device_started: true, real_model_called: false,
    replay: { status: 'COMPLETED', execution_status: 'COMPLETED', oracle_status: 'PRECONDITION_MISSING', target_reproduced: null, oracle_verdict_allowed: true, is_replay_result: true, adapter: { is_mock: false, kind: 'device-subprocess', name: 'local-device-replay-adapter' }, verdict: { kind: 'oracle_verdict', execution_status: 'COMPLETED', oracle_status: 'PRECONDITION_MISSING', target_reproduced: null, is_replay_result: true, is_oracle_verdict: true } },
    verdict: { kind: 'oracle_verdict', execution_status: 'COMPLETED', oracle_status: 'PRECONDITION_MISSING', target_reproduced: null, is_replay_result: true, is_oracle_verdict: true },
  }
  const model = buildReplayModel({ run, result: {}, replayResult: lt13, replayResultError: null, health: { replay_adapter_configured: true, replay_real_device_enabled: true, oracle_verdict_capability: true, launch_options: { replay_adapter: 'local-device', allow_real_device: true, allow_oracle_verdict: true } } })
  assert.equal(model.oracle.raw, 'PRECONDITION_MISSING')
  assert.equal(model.isPreconditionMissing, true)
  assert.equal(model.target.raw, 'null')
  assert.equal(model.target.short, '未评估（Not Evaluated）')
  assert.equal(model.target.isTarget, null)
  assert.notEqual(model.verdictPill.key, 'TARGET_VIOLATION')
  assert.match(model.verdictPill.label, /前置缺失/)
  assert.equal(model.hasValidOracleVerdict, true)
  assert.equal(model.effectiveFlags.replay_adapter_configured, true)
  assert.equal(model.effectiveFlags.replay_real_device_enabled, true)
  assert.equal(model.effectiveFlags.oracle_verdict_capability, true)
  const view = buildEvidenceView({ replayResult: lt13, replayResultError: null, run, result: {} })
  assert.equal(view.available, true)
  assert.equal(view.violation_details.length, 0)
  assert.equal(view.groups.find((g) => g.key === 'precondition_missing_events').count, 1)
  assert.match(summarizeEvidencePill(view, model).label, /PRECONDITION_MISSING/)
  assert.doesNotMatch(summarizeEvidencePill(view, model).label, /目标复现/)
  assert.equal(JSON.stringify(model).includes('目标复现'), false)

  // NOT_REPRODUCED is an explicit false (never 未评估 / never target).
  const notRepro = { execution_status: 'COMPLETED', oracle_status: 'NOT_REPRODUCED', target_reproduced: false, violation_details: [], extra_violations: [], unresolved_events: [], skipped_events: [], precondition_missing_events: [] }
  const nrRun = { run_id: 'nr', state: 'VERDICT', is_replay_result: true, replay: { status: 'COMPLETED', execution_status: 'COMPLETED', oracle_status: 'NOT_REPRODUCED', target_reproduced: false, verdict: { kind: 'oracle_verdict', oracle_status: 'NOT_REPRODUCED', target_reproduced: false, is_replay_result: true } }, verdict: { kind: 'oracle_verdict', oracle_status: 'NOT_REPRODUCED', target_reproduced: false, is_replay_result: true } }
  const nrModel = buildReplayModel({ run: nrRun, result: {}, replayResult: notRepro, replayResultError: null })
  assert.equal(nrModel.target.raw, 'false')
  assert.equal(nrModel.target.label, 'false · 未复现（Not Reproduced）')
  assert.equal(nrModel.oracle.raw, 'NOT_REPRODUCED')
  assert.equal(nrModel.verdictPill.key, 'NOT_REPRODUCED')
})

test('HTTP primitives: 202 enqueue, 409 conflicts, 503 default, and replay-result 409 codes', async () => {
  const fake = await startFakeServer()
  try {
    const started = await startRunReplay('ok', { apiBase: fake.base })
    assert.equal(started.accepted, true)
    assert.equal(started.queued, true)
    assert.equal(started.state, 'QUEUED')
    assert.equal(started.job_id, 'replay-unit-1')
    assert.equal(fake.counts.replayPosts, 1)

    await assert.rejects(() => startRunReplay('finished', { apiBase: fake.base }), (err) => {
      assert.ok(err instanceof ApiError)
      assert.equal(err.status, 409)
      assert.equal(err.code, 'REPLAY_ALREADY_FINISHED')
      assert.match(err.message, /already finished/)
      return true
    })
    await assert.rejects(() => startRunReplay('active', { apiBase: fake.base }), (err) => {
      assert.equal(err.status, 409)
      assert.equal(err.code, 'REPLAY_ALREADY_ACTIVE')
      return true
    })
    await assert.rejects(() => startRunReplay('invalidstate', { apiBase: fake.base }), (err) => {
      assert.equal(err.status, 409)
      assert.equal(err.code, 'RUN_NOT_VALIDATED')
      return true
    })
    await assert.rejects(() => startRunReplay('noadapter', { apiBase: fake.base }), (err) => {
      assert.equal(err.status, 503)
      assert.equal(err.code, 'REPLAY_ADAPTER_NOT_CONFIGURED')
      assert.match(err.message, /no replay adapter is configured/)
      return true
    })

    const okResult = await getReplayResult('static', { apiBase: fake.base })
    assert.equal(okResult.oracle_status, 'NOT_EVALUABLE')
    assert.equal(fake.counts.resultGets, 1)

    for (const [runId, code] of [
      ['notcompleted', 'REPLAY_NOT_COMPLETED'],
      ['unavailable', 'REPLAY_RESULT_UNAVAILABLE'],
      ['invalidresult', 'REPLAY_RESULT_INVALID'],
    ]) {
      await assert.rejects(() => getReplayResult(runId, { apiBase: fake.base }), (err) => {
        assert.equal(err.status, 409)
        assert.equal(err.code, code)
        assert.ok(err.message)
        const classified = classifyReplayResultError(toErrorView(err))
        assert.equal(classified.code, code)
        assert.equal(classified.isResultError, true)
        assert.ok(classified.title)
        return true
      })
    }
  } finally {
    await new Promise((res) => fake.server.close(res))
  }
})

test('poller follows QUEUED -> REPLAYING -> VERDICT, then stops (no infinite loop)', async () => {
  const fake = await startFakeServer()
  try {
    const states = []
    const before = fake.counts.ok
    let terminalRun = null
    let pollError = null
    let resolveTerminal
    const terminalPromise = new Promise((resolve) => { resolveTerminal = resolve })
    const poller = createReplayPoller({
      fetchRun: () => getRun('ok', { apiBase: fake.base }),
      intervalMs: 5,
      maxAttempts: 20,
      timeoutMs: 5000,
      onUpdate: (run) => { states.push(run.state) },
      onTerminal: (run) => { terminalRun = run; resolveTerminal(run) },
      onError: (err) => { pollError = err; resolveTerminal(null) },
    })
    poller.start()
    await terminalPromise
    assert.equal(pollError, null)
    assert.deepEqual(states, ['QUEUED', 'REPLAYING', 'VERDICT'])
    assert.equal(terminalRun.state, 'VERDICT')
    assert.equal(terminalRun.verdict.oracle_status, 'TARGET_VIOLATION')
    assert.equal(poller.isActive(), false)
    assert.equal(poller.getStoppedReason(), 'terminal')
    assert.equal(poller.getAttempts(), 3)
    await new Promise((r) => setTimeout(r, 40))
    assert.equal(fake.counts.ok - before, 3, 'must not poll again after VERDICT')
    assert.equal(poller.isActive(), false)
  } finally {
    await new Promise((res) => fake.server.close(res))
  }
})

test('poller stops on HTTP error, max attempts, and explicit stop', async () => {
  const fake = await startFakeServer()
  try {
    // HTTP error during polling stops immediately.
    const errors = []
    let terminal = null
    let resolveErr
    const errPromise = new Promise((resolve) => { resolveErr = resolve })
    const errPoller = createReplayPoller({
      fetchRun: () => getRun('pollerror', { apiBase: fake.base }),
      intervalMs: 5,
      maxAttempts: 10,
      timeoutMs: 5000,
      onError: (err) => { errors.push(err); resolveErr(err) },
      onTerminal: (run) => { terminal = run; resolveErr(null) },
    })
    errPoller.start()
    await errPromise
    assert.equal(terminal, null)
    assert.equal(errors[0].code, 'INTERNAL_TEST_ERROR')
    assert.equal(errors[0].status, 500)
    assert.equal(errPoller.isActive(), false)
    assert.equal(errPoller.getStoppedReason(), 'error')
    const errCount = fake.counts.pollerror
    await new Promise((r) => setTimeout(r, 30))
    assert.equal(fake.counts.pollerror, errCount)

    // maxAttempts bounds a forever-QUEUED run.
    const maxErrors = []
    let resolveMax
    const maxPromise = new Promise((resolve) => { resolveMax = resolve })
    const maxPoller = createReplayPoller({
      fetchRun: () => getRun('alwaysqueued', { apiBase: fake.base }),
      intervalMs: 2,
      maxAttempts: 3,
      timeoutMs: 60000,
      onError: (err) => { maxErrors.push(err); resolveMax(err) },
      onUpdate: () => {},
    })
    maxPoller.start()
    await maxPromise
    await new Promise((r) => setTimeout(r, 20))
    assert.equal(maxPoller.isActive(), false)
    assert.equal(maxPoller.getStoppedReason(), 'max_attempts')
    assert.equal(maxPoller.getAttempts(), 3)
    assert.equal(fake.counts.alwaysqueued, 3)
    assert.equal(maxErrors[0].code, 'REPLAY_POLL_TIMEOUT')
    assert.match(maxErrors[0].message, /最大次数|不会无限循环/)

    // explicit stop cancels timer and suppresses further polling/callbacks.
    const stopUpdates = []
    let resolveFirst
    const firstPromise = new Promise((resolve) => { resolveFirst = resolve })
    const stopPoller = createReplayPoller({
      fetchRun: () => getRun('alwaysqueued', { apiBase: fake.base }),
      intervalMs: 5,
      maxAttempts: 50,
      timeoutMs: 60000,
      onUpdate: (run) => { stopUpdates.push(run.state); resolveFirst() },
    })
    const before = fake.counts.alwaysqueued
    stopPoller.start()
    await firstPromise
    assert.equal(stopPoller.stop('page-unload'), true)
    await new Promise((r) => setTimeout(r, 30))
    assert.equal(stopPoller.isActive(), false)
    assert.equal(stopPoller.getStoppedReason(), 'page-unload')
    assert.equal(fake.counts.alwaysqueued - before, 1)
  } finally {
    await new Promise((res) => fake.server.close(res))
  }
})
