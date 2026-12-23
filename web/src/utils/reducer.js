// LT-22 reducer mode helpers shared by the upload page and the run detail page.
// They only transform public API fields (never credentials or provider entry labels).

export const MOCK_MODE = 'mock'
export const REAL_MODEL_MODE = 'real-model'
export const K2R_MODE = 'k2r'
export const REAL_MODEL_RAW_MODE = 'real-model-raw'
export const RAW_ABLATION_MODE = 'raw_trace_no_graph'
export const RAW_TRACE_MODE = 'raw-trace'

function isRawReduction(reduction, run) {
  return Boolean(
    (reduction && (reduction.effective === REAL_MODEL_RAW_MODE || reduction.ablation === RAW_ABLATION_MODE || reduction.graph_generated === false))
    || (run && run.graph_generated === false)
  )
}

function isK2RReduction(reduction, run) {
  return Boolean(
    (reduction && (reduction.effective === K2R_MODE || reduction.method === K2R_MODE || reduction.mode === K2R_MODE))
    || (run && run.reduction && run.reduction.kind === K2R_MODE)
  )
}

export function healthReducerView(health) {
  const h = health || {}
  const baseOptions = Array.isArray(h.reduction_modes_available) && h.reduction_modes_available.length
    ? h.reduction_modes_available.filter((item) => item === MOCK_MODE || item === REAL_MODEL_MODE || item === K2R_MODE)
    : [MOCK_MODE]
  const ablationOptions = Array.isArray(h.reduction_ablation_modes_available)
    ? h.reduction_ablation_modes_available.filter((item) => item === REAL_MODEL_RAW_MODE)
    : []
  const options = Array.from(new Set([...(baseOptions.length ? baseOptions : [MOCK_MODE]), ...ablationOptions]))
  const realEnabled = h.reduction_real_model_enabled === true && h.allow_real_reduction === true
  const realAvailable = h.reduction_real_model_available === true
  const k2rEnabled = h.allow_k2r_reduction === true && Boolean(h.reduction_adapter && h.reduction_adapter.kind === K2R_MODE)
  const k2rAvailable = h.reduction_k2r_available === true || options.includes(K2R_MODE)
  const rawAvailable = h.reduction_ablation_modes_available
    ? ablationOptions.includes(REAL_MODEL_RAW_MODE)
    : options.includes(REAL_MODEL_RAW_MODE)
  const model = h.reduction_adapter_model
    || (h.reduction_adapter && h.reduction_adapter.model)
    || ''
  const mode = k2rEnabled ? K2R_MODE : (realEnabled ? REAL_MODEL_MODE : MOCK_MODE)
  const label = mode === MOCK_MODE
    ? MOCK_MODE
    : (mode === K2R_MODE ? `k2r · ${model || 'Kea2Reducer'} (no LLM)` : `real-model · ${model || '—'}`)
  return {
    available: Boolean(health),
    options: options.length ? options : [MOCK_MODE],
    realAvailable,
    k2rAvailable,
    rawAvailable,
    mode,
    model: model || null,
    label,
    defaultMode: h.reduction_mode_default || MOCK_MODE,
    perRunSelectable: h.reduction_per_run_selectable === true,
    policy: h.reduction_selection_policy || '',
    rawMode: REAL_MODEL_RAW_MODE,
    rawAblation: RAW_ABLATION_MODE,
  }
}

export function runReducerView(run) {
  const reduction = run && run.reduction ? run.reduction : null
  if (reduction && reduction.label) {
    const mock = reduction.mock === true
    const view = {
      available: true,
      mock,
      mode: reduction.effective || (mock ? MOCK_MODE : REAL_MODEL_MODE),
      model: reduction.model || null,
      requested: reduction.requested || reduction.effective || MOCK_MODE,
      selection: reduction.selection || 'legacy',
      label: reduction.label,
    }
    // LT-30: only add new fields for k2r/raw runs; legacy mock/real shape is unchanged.
    if (isRawReduction(reduction, run)) {
      view.kind = reduction.kind || REAL_MODEL_MODE
      view.method = REAL_MODEL_RAW_MODE
      view.mode = RAW_TRACE_MODE
      view.ablation = RAW_ABLATION_MODE
      view.graphGenerated = false
      view.llmCalled = reduction.llm_called === true
      view.rawTraceSha256 = reduction.raw_trace_sha256 || (run && run.raw_trace_sha256) || null
    } else if (isK2RReduction(reduction, run)) {
      view.kind = K2R_MODE
      view.method = K2R_MODE
      view.mode = K2R_MODE
      view.ablation = null
      view.graphGenerated = true
      view.llmCalled = false
      view.version = reduction.version || null
      view.sourceScript = reduction.source_script || null
      view.sourceScriptSha256 = reduction.source_script_sha256 || null
    }
    return view
  }
  // Legacy responses (before LT-22) or incomplete payloads: derive from documented flags only.
  const candidate = run && run.candidate ? run.candidate : null
  const adapter = candidate && candidate.adapter ? candidate.adapter : {}
  const raw = isRawReduction(reduction, run) || adapter.mode === RAW_TRACE_MODE || adapter.ablation === RAW_ABLATION_MODE
  const k2r = !raw && (adapter.kind === K2R_MODE || isK2RReduction(reduction, run))
  const mock = Boolean(
    (run && run.mock !== false)
    && adapter.mock !== false
    && adapter.kind !== REAL_MODEL_MODE
    && adapter.kind !== K2R_MODE
    && adapter.kind !== REAL_MODEL_RAW_MODE
    && !raw
    && !k2r
  )
  const model = (candidate && candidate.model) || adapter.model || null
  const base = {
    available: Boolean(run),
    mock,
    mode: mock ? MOCK_MODE : (k2r ? K2R_MODE : (raw ? RAW_TRACE_MODE : REAL_MODEL_MODE)),
    model,
    requested: mock ? MOCK_MODE : (k2r ? K2R_MODE : (raw ? REAL_MODEL_RAW_MODE : REAL_MODEL_MODE)),
    selection: 'legacy',
    label: mock
      ? MOCK_MODE
      : (k2r
        ? (model ? `k2r · ${model} (no LLM)` : 'k2r · Kea2Reducer (no LLM)')
        : (raw
          ? `消融：无图直喂 (raw-trace, ${model || 'real-model'})`
          : (model ? `real-model · ${model}` : REAL_MODEL_MODE))),
  }
  if (raw) {
    base.kind = REAL_MODEL_MODE
    base.method = REAL_MODEL_RAW_MODE
    base.ablation = RAW_ABLATION_MODE
    base.graphGenerated = false
    base.llmCalled = true
    base.rawTraceSha256 = (run && run.raw_trace_sha256) || (candidate && candidate.raw_trace_sha256) || null
  } else if (k2r) {
    base.kind = K2R_MODE
    base.method = K2R_MODE
    base.ablation = null
    base.graphGenerated = true
    base.llmCalled = false
  }
  return base
}

export function buildRunReductionPayload(mode) {
  if (mode === REAL_MODEL_RAW_MODE) {
    return { reduction_adapter: REAL_MODEL_RAW_MODE, ablation: RAW_ABLATION_MODE }
  }
  if (mode === K2R_MODE) {
    return { reduction_adapter: K2R_MODE }
  }
  return { reduction_adapter: mode === REAL_MODEL_MODE ? REAL_MODEL_MODE : MOCK_MODE }
}