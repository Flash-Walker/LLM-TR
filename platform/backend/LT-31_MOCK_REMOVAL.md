# LT-31 Mock 拆除与历史 mock 只读隔离

日期：2026-12-24（Asia/Shanghai）
范围：从平台上传页、`POST /api/runs` 可选方法、CLI 默认路径与 health 能力中移除 `mock` reducer；仅保留测试专用依赖注入 stub；历史 mock run 只读可显示并明确标记为非实验方法。

## 1. 新契约（fail-closed）

- 正式 reducer 方法仅三种：
  - `real-model`：图引导真实模型 reducer（需后端 `--reduction-adapter real-model --allow-real-reduction`）。
  - `real-model-raw`：无图 raw-trace 消融（忽略 `graph.json`，payload 可带 `ablation=raw_trace_no_graph`；同样需要 real-model opt-in）。
  - `k2r`：真实 Kea2Reducer（`pruneStepsLog_v8.py`，不调用 LLM；需后端 `--reduction-adapter k2r --allow-k2r-reduction`）。
- `POST /api/runs` 必须显式提供 `reduction_adapter`：
  - 省略 → `400 REDUCTION_METHOD_REQUIRED`，`details.default_reduction_adapter=null`、`mock_removed=true`，不创建 run 目录。
  - 显式 `mock` → `422` Pydantic literal_error（不在 choices 内）。
  - 非法值 → `422`/`400 INVALID_REDUCTION_ADAPTER`。
  - 未 opt-in 的 `real-model`/`real-model-raw` → `400 REAL_REDUCTION_NOT_AUTHORIZED`；未 opt-in 的 `k2r` → `400 K2R_REDUCTION_NOT_AUTHORIZED`；均在创建 run 目录前拒绝。
- CLI `--reduction-adapter` 默认 `none`，choices 为 `none/real-model/k2r/real-model-raw`；`--read-only` 与任何 reducer adapter / allow 互斥。
- `/api/health`：`reduction_mode_default=null`；`reduction_modes_available` 不再包含 `mock`；`reduction_adapter_default` 明示 `none`/fail-closed/`mock` 已移除且仅 test-only。
- `MockTargetRoundAdapter` 仅保留为测试依赖注入 stub：直接注入 `RunService(reduction_adapter=MockTargetRoundAdapter())` 且省略方法时，以 `selection="legacy_test_stub"` 运行；CLI、默认 `create_app`、HTTP API 均不会构造或接受 `mock`。历史 mock run 的 manifest 保持不变，`GET /api/runs` 与 `GET /api/runs/{id}` 仍只读返回 `mock=true`、`reduction.effective="mock"`，前端标记为“历史 MOCK RUN（非实验方法）/ 历史模拟（MOCK · 非实验）/ 历史离线 mock（非实验方法）”。

## 2. 代码改动

- 后端：`platform/backend/api.py`、`platform/backend/run_service.py`、`platform/backend/reducer.py`（docstring 标注 mock 为 test-only legacy stub）、`platform/backend/README.md`（顶部 LT-31 当前契约，修正默认启动/端点说明）。
- 前端：`web/src/utils/reducer.js`（过滤 mock、未配置 mode/label、payload 对 mock 返回 null、历史 `legacyMock` 标记）、`web/src/pages/index/index.vue`（移除 Mock 按钮、必须显式选择、未选择禁用提交）、`web/src/pages/runs/detail.vue` 与 `web/src/pages/runs/index.vue`（历史 mock 非实验标记）、`web/tests/reducer.test.mjs`。
- 测试夹具适配：`tests/test_platform_api.py`、`test_platform_local_replay_adapter.py`、`test_platform_lt11c.py`、`test_platform_lt15c_lock_readonly.py`、`test_platform_lt21_real_reduction.py`、`test_platform_lt22_per_run_selection.py`、`test_platform_lt30_k2r_ablation.py`、`test_platform_replay_jobs.py`；新增 `tests/test_platform_lt31_mock_removed.py`。
- Web 哈希守卫：`tests/test_web_lt14.py`、`test_web_lt15e.py`、`test_web_lt17b.py` 升级到 LT-31 revision 10；当前基线 `web/docs/verify/lt25_file_hashes.json` 仅重算 LT-31 授权改动/新增文件与重建 dist，不重签先存的外部 drift（`Replayer_Mode1.py` 与 `platform/device/{device_replay,clean_reset_binding,replay_gates}.py`）。

## 3. 改前备份（.bak + SHA256/MD5）

- 清单：`experiments/lt31_mock_removal_backups.json`（20 个备份文件：源文件、README、前端文件、测试/守卫文件），备份后缀 `.bak_mock_removed_20261224`。
- 前端改前 dist 备份：`web/dist.bak_lt31_pre_20261224_dist/`（16 文件）；改前基准备份：`web/docs/verify/lt25_file_hashes.json.bak_lt31_pre_20261224`。

## 4. 验证

- 平台回归（Python 3.9，12 个文件）：`223 tests OK`，包括 `tests.test_platform_lt31_mock_removed`（5 tests）与既有 graph/reducer/API/replay/LT11C/LT15C/LT16A/LT21/LT22/LT30。
- 前端 Node 测试：`19 tests pass`（`reducer.test.mjs` 10 + `replay.test.mjs` 9）。
- `web` 构建：`npm run build` 成功，生成新的 16 文件 `web/dist`。
- 运行服务（`127.0.0.1:8000`，PID 129672；real-model DeepSeek + K2R opt-in，replay local-device + allow-real-device + allow-oracle-verdict）：
  - `/api/health`：`reduction_mode_default=null`、`reduction_modes_available=["real-model","k2r"]`、`reduction_ablation_modes_available=["real-model-raw"]`、`allow_k2r_reduction=true`、`reduction_adapter_model=deepseek-chat`。
  - `POST /api/runs` 省略方法 → HTTP 400 `REDUCTION_METHOD_REQUIRED`；显式 `mock` → HTTP 422；两次均未创建 run 目录。
  - 历史 mock run 只读可读：`GET /api/runs` 共 36 条，`lt20_real_5556_v3` 等历史 run 返回 `mock=true`、`reduction.effective="mock"`、`label="mock"`。
  - `GET /` 返回 200；新构建 bundle 包含“mock 已从平台方法移除”与“历史 MOCK RUN（非实验方法）”。
  - health 快照：`experiments/lt31_work/backend_8000_health_lt31.json`；启动日志：`experiments/lt31_work/backend_8000_stdout.log` / `backend_8000_stderr.log`。
- 已知既有非本单失败（不静默重签）：`test_web_lt14/15e/17b` 共 6 项守卫断言失败，全部仅由 4 个先存 drift 文件导致：`D:\KEA\v1.0.3\Kea2\Reducer_kea\version_8.1\Replayer_Mode1.py`、`platform/device/device_replay.py`、`platform/device/clean_reset_binding.py`、`platform/device/replay_gates.py`。LT-31 改动/新增文件本身均已纳入 revision 10 基线并通过逐项核对；`test_web_api_contract`、`test_web_lt15b`、`test_web_m3_package` 全绿。