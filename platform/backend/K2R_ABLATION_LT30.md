# LT-30: K2R reducer option and raw-trace no-graph ablation

## K2R (`--reduction-adapter k2r`)

- Source of truth: existing Kea2/K2R tree at
  `D:\KEA\v1.0.3\Kea2\Reducer_kea\version_9.0\pruneStepsLog_v8.py`
  (version label `Kea2Reducer/version_9.0`, algorithm "device-replay adjudicated
  tail/script/monkey pruning + final verification").
- Platform adapter: `platform/backend/k2r_reducer.py`. It only invokes the
  existing script via `subprocess` (`pruneStepsLog_v8.py <steps.log> --output
  <out_dir> --xml-dir <xml_dir>`), never re-implements or fabricates the K2R
  algorithm and never imports/calls an LLM.
- Device guard: adapter forces `KEA_DEVICE_SERIAL` (default `emulator-5556`)
  and refuses `5554` / `emulator-5554` (`K2R_DEVICE_SERIAL_FORBIDDEN`). It also
  forces `KEA_TARGET_APP` from the package metadata.
- Fail-closed acceptance: exit code 0, `stats.json` + `step_result.log` present,
  `stats.reduce.final_verify.status == "passed"`, kept line count equals
  `stats.reduce.monkey_prune.events`, and every kept raw line maps in order to
  a normalized `event_id` (otherwise `K2R_OUTPUT_UNMAPPABLE`).
- Opt-in only: backend must be launched with `--reduction-adapter k2r
  --allow-k2r-reduction` (standalone K2R mode), or with
  `--reduction-adapter real-model --allow-real-reduction --allow-k2r-reduction`
  to expose `mock` / `real-model` / `real-model-raw` / `k2r` side by side.
  Without opt-in any `reduction_adapter: "k2r"` request is rejected with HTTP
  400 `K2R_REDUCTION_NOT_AUTHORIZED` before a run directory is created. Default
  `mock` and legacy `real-model` paths are unchanged.
- Markers: health exposes `reduction_k2r_available`, `reduction_k2r_info`,
  `reduction_adapter_kind`, `allow_k2r_reduction`; run artifacts write
  `reducer_k2r_run.json` (script path/SHA-256, version, stats summary,
  `llm_called=false`), and candidate/validation/manifest carry
  `reduction_method="k2r"`, `llm_called=false`, `k2r_run_file`.

## Raw-trace no-graph ablation (`ablation=raw_trace_no_graph`, adapter `real-model-raw`)

- Request: `{"reduction_adapter": "real-model-raw", "ablation":
  "raw_trace_no_graph"}` (or `{"ablation": "raw_trace_no_graph"}` with the
  explicit `real-model-raw` adapter). It requires the real-model backend
  opt-in; otherwise HTTP 400 `REAL_REDUCTION_NOT_AUTHORIZED` /
  `INVALID_ABLATION`, before any run directory is created.
- No graph: the NORMALIZED stage skips the graph builder entirely; neither
  `graph.json` nor `graph_build_report.json` is written; manifest/candidate/
  validation/model-call record `graph_generated=false` and `graph_sha256=null`.
  Replay is fail-closed `RAW_TRACE_REPLAY_UNSUPPORTED` (HTTP 409).
- Prompt: `platform/backend/prompts/reducer_prompt_raw_trace_v1.txt` declares
  `ABLATION MODE: raw_trace_no_graph (graph_generated=false)` and feeds raw
  `steps.log` (line-numbered, bounded), observed XML excerpts, package
  metadata and anchors; no state graph/summary/coverage is injected.
- Validation: the same 9 deterministic checks run without `graph_sha256`:
  `parse, context, non_empty, out_of_bounds, duplicates, order, anchors,
  action_guard, pbt_boundary_guard`; context checks `trace_id`,
  `raw_trace_sha256` and rejects a candidate carrying `graph_sha256` or
  `graph_generated != false`.
- UI: upload page exposes a `消融：无图直喂（raw-trace / 不生成 graph.json）`
  option when health advertises `reduction_ablation_modes_available`;
  run detail shows `消融：无图直喂（RAW-TRACE）` and the graph section shows
  `未生成 graph.json` (`graph_generated=false`).

## Tests

`tests/test_platform_lt30_k2r_ablation.py` covers K2R serial guard, fake
subprocess I/O mapping/failure, unauthorized K2R/raw 400 gates, injected K2R
API run, raw loopback success/failure, no-graph artifacts, prompt contents and
the 9 deterministic checks. `web/tests/reducer.test.mjs` covers the new
selector helpers. The LT-29 48-event smoke is recorded under
`experiments/lt30_work/raw_smoke_lt29/raw_smoke_report.json` (local, ignored).