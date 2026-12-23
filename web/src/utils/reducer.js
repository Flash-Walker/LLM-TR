// LT-22 reducer mode helpers shared by the upload page and the run detail page.
// They only transform public API fields (never credentials or provider entry labels).

export const MOCK_MODE = 'mock'
export const REAL_MODEL_MODE = 'real-model'

export function healthReducerView(health) {
  const h = health || {}
  const options = Array.isArray(h.reduction_modes_available) && h.reduction_modes_available.length
    ? h.reduction_modes_available.filter((item) => item === MOCK_MODE || item === REAL_MODEL_MODE)
    : [MOCK_MODE]
  const realEnabled = h.reduction_real_model_enabled === true && h.allow_real_reduction === true
  const realAvailable = h.reduction_real_model_available === true
  const model = h.reduction_adapter_model
    || (h.reduction_adapter && h.reduction_adapter.model)
    || ''
  const mode = realEnabled ? REAL_MODEL_MODE : MOCK_MODE
  const label = mode === MOCK_MODE ? MOCK_MODE : `real-model · ${model || '—'}`
  return {
    available: Boolean(health),
    options: options.length ? options : [MOCK_MODE],
    realAvailable,
    mode,
    model: model || null,
    label,
    defaultMode: h.reduction_mode_default || MOCK_MODE,
    perRunSelectable: h.reduction_per_run_selectable === true,
    policy: h.reduction_selection_policy || '',
  }
}

export function runReducerView(run) {
  const reduction = run && run.reduction ? run.reduction : null
  if (reduction && reduction.label) {
    const mock = reduction.mock === true
    return {
      available: true,
      mock,
      mode: reduction.effective || (mock ? MOCK_MODE : REAL_MODEL_MODE),
      model: reduction.model || null,
      requested: reduction.requested || reduction.effective || MOCK_MODE,
      selection: reduction.selection || 'legacy',
      label: reduction.label,
    }
  }
  // Legacy responses (before LT-22) or incomplete payloads: derive from documented flags only.
  const candidate = run && run.candidate ? run.candidate : null
  const adapter = candidate && candidate.adapter ? candidate.adapter : {}
  const mock = Boolean(
    (run && run.mock !== false)
    && adapter.mock !== false
    && adapter.kind !== REAL_MODEL_MODE
  )
  const model = (candidate && candidate.model) || adapter.model || null
  return {
    available: Boolean(run),
    mock,
    mode: mock ? MOCK_MODE : REAL_MODEL_MODE,
    model,
    requested: mock ? MOCK_MODE : REAL_MODEL_MODE,
    selection: 'legacy',
    label: mock ? MOCK_MODE : (model ? `real-model · ${model}` : REAL_MODEL_MODE),
  }
}

export function buildRunReductionPayload(mode) {
  return { reduction_adapter: mode === REAL_MODEL_MODE ? REAL_MODEL_MODE : MOCK_MODE }
}