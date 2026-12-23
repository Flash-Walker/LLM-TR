import test from 'node:test'
import assert from 'node:assert/strict'

import {
  MOCK_MODE,
  REAL_MODEL_MODE,
  buildRunReductionPayload,
  healthReducerView,
  runReducerView,
} from '../src/utils/reducer.js'

test('healthReducerView: default mock backend exposes only mock and disables real-model', () => {
  const view = healthReducerView({
    reduction_mode_default: 'mock',
    reduction_modes_available: ['mock'],
    reduction_real_model_available: false,
    reduction_real_model_enabled: false,
    allow_real_reduction: false,
    reduction_adapter_model: null,
    reduction_per_run_selectable: true,
  })
  assert.equal(view.mode, MOCK_MODE)
  assert.equal(view.label, 'mock')
  assert.equal(view.realAvailable, false)
  assert.deepEqual(view.options, ['mock'])
  assert.equal(view.perRunSelectable, true)
})

test('healthReducerView: opt-in backend exposes real-model with model name and keeps mock default', () => {
  const view = healthReducerView({
    reduction_mode_default: 'mock',
    reduction_modes_available: ['mock', 'real-model'],
    reduction_real_model_available: true,
    reduction_real_model_enabled: true,
    allow_real_reduction: true,
    reduction_adapter_model: 'deepseek-chat',
    reduction_adapter: { name: 'real-model-adapter', kind: 'real-model', provider: 'external-config', model: 'deepseek-chat', mock: false },
  })
  assert.equal(view.mode, REAL_MODEL_MODE)
  assert.equal(view.label, 'real-model · deepseek-chat')
  assert.equal(view.defaultMode, 'mock')
  assert.equal(view.realAvailable, true)
  assert.deepEqual(view.options, ['mock', 'real-model'])
  assert.equal(JSON.stringify(view).includes('external-config'), false)
})

test('healthReducerView: missing/offline health falls back to mock-only view', () => {
  const view = healthReducerView(null)
  assert.equal(view.available, false)
  assert.equal(view.mode, MOCK_MODE)
  assert.equal(view.realAvailable, false)
  assert.deepEqual(view.options, ['mock'])
})

test('runReducerView: new reduction object drives label for mock and real-model runs', () => {
  const mockRun = runReducerView({
    reduction: { requested: 'mock', effective: 'mock', selection: 'default', mock: true, model: null, label: 'mock' },
    mock: true,
  })
  assert.deepEqual(mockRun, {
    available: true, mock: true, mode: 'mock', model: null, requested: 'mock', selection: 'default', label: 'mock',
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

test('buildRunReductionPayload sends explicit per-run choice; unknown values default to mock', () => {
  assert.deepEqual(buildRunReductionPayload('real-model'), { reduction_adapter: 'real-model' })
  assert.deepEqual(buildRunReductionPayload('mock'), { reduction_adapter: 'mock' })
  assert.deepEqual(buildRunReductionPayload('anything-else'), { reduction_adapter: 'mock' })
})