import test from 'node:test'
import assert from 'node:assert/strict'

import {
  MOCK_MODE,
  REAL_MODEL_MODE,
  buildRunReductionPayload,
  healthReducerView,
  runReducerView,
} from '../src/utils/reducer.js'

test('healthReducerView: unconfigured backend exposes no reducer modes and no mock fallback', () => {
  const view = healthReducerView({
    reduction_mode_default: null,
    reduction_modes_available: [],
    reduction_ablation_modes_available: [],
    reduction_real_model_available: false,
    reduction_real_model_enabled: false,
    allow_real_reduction: false,
    reduction_adapter_model: null,
    reduction_per_run_selectable: true,
  })
  assert.equal(view.mode, '')
  assert.equal(view.label, '未配置 reducer 方法')
  assert.equal(view.realAvailable, false)
  assert.equal(view.k2rAvailable, false)
  assert.equal(view.rawAvailable, false)
  assert.deepEqual(view.options, [])
  assert.equal(view.defaultMode, '')
  assert.equal(view.perRunSelectable, true)
})

test('healthReducerView: opt-in backend exposes real-model with model name and no default mode', () => {
  const view = healthReducerView({
    reduction_mode_default: null,
    reduction_modes_available: ['real-model'],
    reduction_real_model_available: true,
    reduction_real_model_enabled: true,
    allow_real_reduction: true,
    reduction_adapter_model: 'deepseek-chat',
    reduction_adapter: { name: 'real-model-adapter', kind: 'real-model', provider: 'external-config', model: 'deepseek-chat', mock: false },
  })
  assert.equal(view.mode, REAL_MODEL_MODE)
  assert.equal(view.label, 'real-model · deepseek-chat')
  assert.equal(view.defaultMode, '')
  assert.equal(view.realAvailable, true)
  assert.deepEqual(view.options, ['real-model'])
  assert.equal(JSON.stringify(view).includes('external-config'), false)
})

test('healthReducerView: missing/offline health falls back to no options (never mock)', () => {
  const view = healthReducerView(null)
  assert.equal(view.available, false)
  assert.equal(view.mode, '')
  assert.equal(view.realAvailable, false)
  assert.deepEqual(view.options, [])
  assert.equal(view.label, '未配置 reducer 方法')
})

test('runReducerView: new reduction object drives label for historical mock and real-model runs', () => {
  const mockRun = runReducerView({
    reduction: { requested: 'mock', effective: 'mock', selection: 'default', mock: true, model: null, label: 'mock' },
    mock: true,
  })
  assert.deepEqual(mockRun, {
    available: true, mock: true, legacyMock: true, mode: 'mock', model: null, requested: 'mock', selection: 'default', label: 'mock',
  })
  const realRun = runReducerView({
    reduction: {
      requested: 'real-model', effective: 'real-model', selection: 'explicit', mock: false,
      model: 'deepseek-chat', label: 'real-model · deepseek-chat',
    },
    mock: false,
  })
  assert.equal(realRun.mock, false)
  assert.equal(realRun.mode, REAL_MODEL_MODE)
  assert.equal(realRun.model, 'deepseek-chat')
  assert.equal(realRun.selection, 'explicit')
  assert.equal(realRun.label, 'real-model · deepseek-chat')
})

test('runReducerView: legacy LT-21 manifest detail (no reduction object) derives real-model from candidate', () => {
  const view = runReducerView({
    mock: false,
    real_model_called: true,
    candidate: {
      mock: false,
      model: 'deepseek-chat',
      adapter: { name: 'real-model-adapter', kind: 'real-model', provider: 'external-config', model: 'deepseek-chat', mock: false },
    },
  })
  assert.equal(view.available, true)
  assert.equal(view.mock, false)
  assert.equal(view.mode, REAL_MODEL_MODE)
  assert.equal(view.model, 'deepseek-chat')
  assert.equal(view.selection, 'legacy')
  assert.equal(view.label, 'real-model · deepseek-chat')
})

test('runReducerView: legacy mock run stays mock', () => {
  const view = runReducerView({ mock: true, candidate: { mock: true, adapter: { kind: 'mock', mock: true } } })
  assert.equal(view.mock, true)
  assert.equal(view.label, 'mock')
  assert.equal(view.requested, 'mock')
})

test('buildRunReductionPayload sends explicit per-run choice; mock/unknown are rejected', () => {
  assert.deepEqual(buildRunReductionPayload('real-model'), { reduction_adapter: 'real-model' })
  assert.equal(buildRunReductionPayload('mock'), null)
  assert.equal(buildRunReductionPayload('anything-else'), null)
  assert.equal(buildRunReductionPayload(''), null)
})

test('healthReducerView: LT-30/LT-31 exposes k2r and raw-trace ablation without mock', () => {
  const k2r = healthReducerView({
    reduction_mode_default: null,
    reduction_modes_available: ['k2r'],
    reduction_real_model_enabled: false,
    allow_real_reduction: false,
    allow_k2r_reduction: true,
    reduction_k2r_available: true,
    reduction_adapter: { kind: 'k2r', mock: false },
    reduction_adapter_model: 'Kea2Reducer-v9.0',
  })
  assert.equal(k2r.k2rAvailable, true)
  assert.equal(k2r.rawAvailable, false)
  assert.equal(k2r.realAvailable, false)
  assert.deepEqual(k2r.options, ['k2r'])
  assert.equal(k2r.mode, 'k2r')

  const realRaw = healthReducerView({
    reduction_modes_available: ['real-model'],
    reduction_ablation_modes_available: ['real-model-raw'],
    reduction_real_model_available: true,
    reduction_real_model_enabled: true,
    allow_real_reduction: true,
    reduction_adapter_model: 'deepseek-chat',
  })
  assert.equal(realRaw.rawAvailable, true)
  assert.equal(realRaw.k2rAvailable, false)
  assert.deepEqual(realRaw.options, ['real-model', 'real-model-raw'])
  assert.equal(realRaw.rawMode, 'real-model-raw')
  assert.equal(realRaw.rawAblation, 'raw_trace_no_graph')
  assert.equal(realRaw.options.includes(MOCK_MODE), false)
})

test('runReducerView: LT-30 k2r and raw-trace runs carry explicit method/graph/LLM flags', () => {
  const k2r = runReducerView({
    mock: false,
    real_model_called: false,
    reduction: {
      requested: 'k2r', effective: 'k2r', selection: 'explicit', mock: false,
      model: 'Kea2Reducer-v9.0', label: 'k2r · Kea2Reducer-v9.0 (no LLM)', kind: 'k2r',
      method: 'k2r', mode: 'k2r', graph_generated: true, llm_called: false,
    },
  })
  assert.equal(k2r.mock, false)
  assert.equal(k2r.method, 'k2r')
  assert.equal(k2r.graphGenerated, true)
  assert.equal(k2r.llmCalled, false)

  const raw = runReducerView({
    mock: false,
    real_model_called: true,
    graph_generated: false,
    raw_trace_sha256: 'abc123',
    reduction: {
      requested: 'real-model-raw', effective: 'real-model-raw', selection: 'explicit', mock: false,
      model: 'deepseek-chat', label: '消融：无图直喂 (raw-trace, deepseek-chat)',
      kind: 'real-model', method: 'real-model-raw', mode: 'raw-trace',
      ablation: 'raw_trace_no_graph', graph_generated: false, llm_called: true,
    },
  })
  assert.equal(raw.mock, false)
  assert.equal(raw.method, 'real-model-raw')
  assert.equal(raw.mode, 'raw-trace')
  assert.equal(raw.ablation, 'raw_trace_no_graph')
  assert.equal(raw.graphGenerated, false)
  assert.equal(raw.llmCalled, true)
  assert.equal(raw.rawTraceSha256, 'abc123')
  assert.ok(raw.label.includes('消融：无图直喂'))
})

test('buildRunReductionPayload: LT-30 k2r and raw-trace payloads are explicit and fail-closed', () => {
  assert.deepEqual(buildRunReductionPayload('k2r'), { reduction_adapter: 'k2r' })
  assert.deepEqual(buildRunReductionPayload('real-model-raw'), {
    reduction_adapter: 'real-model-raw', ablation: 'raw_trace_no_graph',
  })
})