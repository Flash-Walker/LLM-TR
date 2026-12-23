# LLM-TR 本地网页平台 MVP 十日成果报告（v3 · LT-21 / LT-22 增补）

- 项目目录：`D:\KEA\LLM-TR`
- 报告日期：2026-12-22（Asia/Shanghai）
- 版本说明：v3 在 v2（D10 收尾，2026-12-18）基础上增补 **LT-21（真实 DeepSeek reducer → emulator-5556 → 独立 Oracle）** 与 **LT-22（Web UI reducer 模式展示 + 按 run 安全选择 mock / real-model）** 两个专章；**v1/v2 报告、v1/v2 冻结清单、历史 runs 与历史 manifest 均未改写**。
- 历史入口：`docs/LLM-TR_10日成果报告_v2.md`（SHA-256 `35dbcd4225d4647d2277b23973a65bd6698f2ccf18a4b4c139ec3979ae1ac155`）、`docs/LLM-TR_10日最终冻结清单_v2.json`（`88d3f46266ea888305bbde186041131d1a29564f8bfee60f0692a1a6e23a571d`）。
- 授权边界：只允许 DeepSeek，不接 Qwen；不触碰/不改写历史 `runs/5554`；不改写 `runs/lt21_real_ds_5556_*`；改既有源码前 `.bak` + 哈希核验；默认 mock 不变；未 opt-in 时 real-model 请求 fail-closed、禁止静默回退 mock；provider 条目名与凭据不进入前端/runs/回执。

## 1. 总结论

| 交付/增补项 | 状态 | 关键证据 |
|---|---|---|
| LT-21 真实 DeepSeek reducer 闭环 | **已完成（4 次真实 DS 运行）** | `platform/LT-21_REAL_DS_5556_RECEIPT.md`、`platform/LT-21_REAL_DS_5556_EVIDENCE.json`、`runs/lt21_real_ds_5556_{smoke_v1,v2,v3,v4}`；仅 DeepSeek（`deepseek-chat`，响应 `deepseek-flash`），无 Qwen |
| LT-22 后端按 run 选择 reducer | **已完成（fail-closed）** | `platform/backend/run_service.py`、`platform/backend/api.py`、`tests/test_platform_lt22_per_run_selection.py`（9 tests）、`platform/backend/README.md` §13.10 |
| LT-22 Web UI 展示与按 run 选择 | **已完成并重建 dist** | `web/src/utils/reducer.js`、`web/src/pages/index/index.vue`、`web/src/pages/runs/detail.vue`；`web/dist` 16 文件 / 393,201 B / 指纹 `ea95785275e27d813ce98596d32bd385acef628a0aaddfb902cfe65b4de062b3` |
| LT-22 只读 UI 展示验收（复用 v4 证据） | **PASS（未新建 run，未动设备）** | `web/docs/verify/lt22_ui_acceptance.json`、`lt22_readonly_api_evidence.json`、`lt22_upload_desktop.png`、`lt22_run_v4_desktop.png` |
| 历史产物边界 | **保持不变** | v1/v2 报告与冻结清单未改；`runs/` 历史目录未改；LT-14/LT-17/LT-15E/LT-17B 历史 manifest 字节不变 |

## 2. v1 / v2 历史基线与边界（不改写）

- v2 交付的本地网页、A/C 真机正例、负对照、D10-4 profile 不匹配负例、四份契约 schema 等均保留原样，不在本报告重新定义；v3 只新增/更新与 LT-21/LT-22 相关的文件，并在 LT-22 下重建 `web/dist`（旧 15 文件 dist 已整目录备份）。
- 旧 `web/dist`（v2 冻结）：15 文件 / 387,341 B / 指纹 `8d946646d945f839dd3febd9dfc6bbf8737896b6d84c449d2e55dc635d1b12e0`；现完整保存在 `web/dist.bak_lt22_pre_20261222_dist`（同指纹、同字节），可逐文件复原。
- LT-22 重建后的新基线：`web/dist` 16 文件 / 393,201 B / 指纹 `ea95785275e27d813ce98596d32bd385acef628a0aaddfb902cfe65b4de062b3`（规则：按路径排序 `path<TAB>sha256<TAB>bytes + LF` 取 SHA-256）。
- 历史 manifest 不可变：`lt14_file_hashes.json`（`ab683656…`）、`lt17_file_hashes.json`（`60296d69…`）、`lt15e_file_hashes.json`（`3d8b8aa7…`）、`lt17b_file_hashes.json`（`ea845a80…`）保留；当前 Web 基线升级为 `web/docs/verify/lt22_file_hashes.json`（schema `llm-tr-lt22-file-hashes-1`，revision 4，367 条，0 mismatch）。

## 3. LT-21 专章：真实 DeepSeek reducer → emulator-5556 → 独立 Oracle

### 3.1 接线与脱敏

- 后端以显式 opt-in 接线：`--reduction-adapter real-model --allow-real-reduction`（配套 `--reduction-config-source providers-file` 与 provider 选择参数）；构造 `RealModelAdapter` 并接入 `RunService(reduction_adapter=..., allow_real_reduction=True)`。
- health / `launch_options` 仅显示 `reduction_adapter=real-model`、`allow_real_reduction=true`、`reduction_adapter.provider=external-config`、模型名 `deepseek-chat`；**provider 条目名、凭据、base_url、Authorization 不写入 health / request / manifest / artifacts / 日志 / 错误 / 回执**。
- 默认仍为 mock reducer；未授权/参数不匹配时 fail-closed（LT-21 离线测试 14 例覆盖，LT-22 进一步补充按 run fail-closed）。

### 3.2 4 次真实 DeepSeek 运行

每次选 keep 均为 `wiki_rename_tutorial_r1_v1-line-000014…000019`（pbt-02，6 事件），确定性校验 9/9 PASS；设备仅使用 `emulator-5556` 教程包 `wiki_rename_tutorial_r1_v1` / `pkg_12f64c62f6454fc5` 干净重置回放；Oracle 均为 `COMPLETED / TARGET_VIOLATION / target_reproduced=true`（`TITLE_TRUNCATED_PREFIX`，line-000019，expected `:xXL<2+-`，observed `:xXL`）；回放结果 7/7 PASS；清理 `clean=true`、`ime_restored=true`、无残留 adb、5554 未占；`candidate.jsonl` SHA-256 四次均 `93f177068690a86911018218991f0e985644ca3825fd93f1a12b0e7952ba4f00`；设备 profile hash `4fdfdbd83dcfb8f78e6e8b2b75de8b96ee395f93e58178dac4257dc238b37eb0`。

| Run | 调用 ID | tokens（prompt / completion） | 耗时 | 说明 |
|---|---|---|---|---|
| `lt21_real_ds_5556_smoke_v1` | `llmcall-7231314d780d` | 10118 / 134 | 1305 ms | 单次冒烟；LT-21B/21C 修复前历史产物（保持不可变） |
| `lt21_real_ds_5556_v2` | `llmcall-9c44bf11fcf9` | 10118 / 132 | 1190 ms | 连续复跑；LT-21B/21C 修复前历史产物（保持不可变） |
| `lt21_real_ds_5556_v3` | `llmcall-80238035b30d` | 10118 / 133 | 1356 ms | 修复后复跑 |
| `lt21_real_ds_5556_v4` | `llmcall-86713afa1ecd` | 10118 / 134 | 1429 ms | 修复后最终一致证据；LT-22 只读 UI 验收复用对象 |

- v4 证据哈希：`manifest.json 51179e816a96ca5f4fd4a087b43d5f3d3f50e3d4392d2e82eceacc6a1926456f`、`reducer_model_call.json be1dffaec175a5219939ce10e347544798e27e145b6e9c6e714f20285901bf07`、`replay-result-1.json 4d59c8b7da31f6e35d815ad4be9861698462d9aaa8dd9e0d20142a313e1d9671`、`replay/oracle_result.json 2576331da64f1aa1a34738e9c75c3b5a83d91e4f4d06dd1a9b322e780e5b2a11`、`replay/candidate.jsonl 93f177068690a86911018218991f0e985644ca3825fd93f1a12b0e7952ba4f00`。

### 3.3 实跑发现并修复的两处缺陷（如实记录）

- **LT-21B（manifest `real_model_called` 被覆盖）**：replay 回填覆盖了根 `manifest.json` 的 `real_model_called`；修复为完成/非法/adapter error 三处均按 OR 合并、不再把 true 重置为 false。
- **LT-21C（run notes 仍是旧 mock 文本）**：`GET /api/runs/{id}` 的 notes 仍返回旧 mock 描述；修复为按 flags 动态生成（真实模型创建 run 时重写 `manifest.notes`），LT-22 继续沿用 `_result_notes(flags, view)`。
- **v1/v2 历史产物边界**：v1/v2 生成于 LT-21B 修复前，**未回写/未改写**；其根 manifest 的 `real_model_called` 曾被 replay 回填覆盖，真实模型调用以同 run 的 `reducer_model_call.json` 与 `manifest.mock=false` 证明；v3/v4 为修复后版本，最终验收以 v4 为准。

## 4. LT-22 专章：Web UI reducer 模式展示 + 按 run 选择

### 4.1 后端按 run 选择策略（默认 mock 不变）

- `CreateRunInput.reduction_adapter` / `CreateRunRequest.reduction_adapter: Optional[Literal["mock","real-model"]]`；省略或 `mock` 恒为离线 mock。
- 后端未同时 opt-in（`--reduction-adapter real-model --allow-real-reduction` + 外部配置）时请求 `real-model`：在加锁与创建 run 目录之前返回 400 `REAL_REDUCTION_NOT_AUTHORIZED`（details 含 requested/real_available/default/hint），**无 run 目录、无产物、不静默回退 mock**。
- 后端 opt-in 时允许显式选择 `real-model`；真实调用失败（如 HTTP 500）保持失败，不回退 mock；mock run 永不使用真实 adapter。
- 新 run 的 `request.json` 记录顶层 `reduction_adapter` 与 `server_resolved.*`，`manifest["reduction"]={requested,effective,selection,default:"mock",model,real_reduction_available}`；`GET /api/runs/{id}` 与列表摘要新增 `reduction` 视图（历史 LT-21 run 推导 `selection="legacy"`，label `real-model · deepseek-chat`，不暴露 provider）。
- health 新增：`reduction_mode_default="mock"`、`reduction_real_model_available`、`reduction_modes_available`、`reduction_per_run_selectable=true`、`reduction_selection_policy`。
- 非法值：API 层 422，服务层 `INVALID_REDUCTION_ADAPTER` 400。

### 4.2 Web UI 与 dist

- 新增 `web/src/utils/reducer.js`（`healthReducerView` / `runReducerView` / `buildRunReductionPayload`）与 `web/tests/reducer.test.mjs`（7 用例）。
- 上传页：健康卡显示当前 reducer 行（label / default / available / real_available / per_run_selectable）；新增“Reducer 模式（按本次 run 选择）”按钮（默认选中 mock；`real-model · 模型名` 仅在 `real_available` 时可用，否则禁用并重置回 mock）；创建 payload 始终显式发送 `reduction_adapter`；创建成功卡片显示 MOCK/REAL-MODEL pill 与本次 reducer 模式。
- 运行详情页：头部新增 `REDUCER · <label>` pill；概览 flags 增加 `reducer.mode/requested/selection/model`；05 健康卡显示 reducer 当前模式/模型/可选 modes/real_available 与策略；候选区文案按来源动态显示，raw panel pill 按 `candidateView.mock` 动态显示 `MOCK` / `REAL-MODEL`。
- `web/dist` 重建：`npm run build` 退出码 0；16 文件 / 393,201 B / 指纹 `ea95785275e27d813ce98596d32bd385acef628a0aaddfb902cfe65b4de062b3`；新增 `assets/reducer.ZsgFkD5g.js`，旧 15 文件位于 `web/dist.bak_lt22_pre_20261222_dist`。

### 4.3 Web 守卫与测试基线（revision 4）

- 新增当前基线 `web/docs/verify/lt22_file_hashes.json`（367 条，0 mismatch）；`tests/test_web_lt14.py`、`tests/test_web_lt15e.py`、`tests/test_web_lt17b.py` 升级为 revision 4，历史 LT-14/LT-17/LT-15E/LT-17B 清单保持字节不变；`test_web_lt17b.py` 用“LT-17B 备份 vs LT-22 改前备份”保留 LT-17B 仅 CSS 改动校验，并检查新 16 文件 dist 与 LT-22 源码。
- LT-20 既有改动的基线对齐（非 LT-22 改动）：`platform/device/device_replay.py`（`4e62eba9…`）、`platform/device/clean_reset_binding.py`（`35920908…`）、`platform/backend/local_replay_adapter.py`（`b9de09e4…`）由更早的 LT-20/LT-20C 5556 适配修改（见 `platform/device/LT-20_5556_ADAPTATION_RECEIPT.md`）；历史 LT-15E 清单保留旧哈希，revision 4 当前基线采用其当前哈希。

### 4.4 只读 UI 展示验收（复用 v4 证据，无新 run/无设备）

- 重启后端加载 LT-22（opt-in 命令仅 DeepSeek，provider 条目名脱敏），仅用 GET：
  - `/api/health`：`reduction_mode_default=mock`、`reduction_real_model_available=true`、`reduction_modes_available=[mock,real-model]`、`reduction_per_run_selectable=true`、`reduction_adapter.model=deepseek-chat`；
  - `/api/runs/lt21_real_ds_5556_v4`：`reduction.requested=real-model`、`effective=real-model`、`selection=legacy`、`mock=false`、`model=deepseek-chat`、`label="real-model · deepseek-chat"`，`mock=false`，`real_model_called=true`，`state=VERDICT`；`replay-result` 为 `COMPLETED / TARGET_VIOLATION / target_reproduced=true`。
- headless Edge 渲染：上传页显示“Reducer 模式（按本次 run 选择）”、`mock（默认，离线）`、`real-model · deepseek-chat`、`per_run_selectable`；v4 详情页显示 `REDUCER · real-model · deepseek-chat` 与 `reducer.requested/selection/model`、`legacy`；两页 DOM 均无 provider 条目名/凭据/base_url/Authorization 泄漏。
- 证据：`web/docs/verify/lt22_ui_acceptance.json`、`lt22_readonly_api_evidence.json`、`lt22_upload_desktop.png`、`lt22_run_v4_desktop.png`；验收后 v4 历史哈希未变。

## 5. 测试结果与复现

- 后端平台套件（10 个 `tests.test_platform_*` 模块，含新增 LT-22 与旧 LT-16A/LT-21）：**Ran 201 tests / OK**（旧 7 套件 150 OK + LT-22 新 9 OK + 其余）。
- 前端 Node：`node --test tests/reducer.test.mjs tests/replay.test.mjs` → **16 pass / 0 fail**（reducer 7 + replay 9）。
- Web Python 回归（6 模块：`test_web_lt14`、`test_web_api_contract`、`test_web_m3_package`、`test_web_lt15b`、`test_web_lt15e`、`test_web_lt17b`）：**Ran 43 tests / OK**；`lt22_file_hashes.json` 367 条 0 mismatch。
- 记录：`web/docs/verify/lt22_regression.json`。
- 复现后端测试：
  `C:\Users\Lenovo\AppData\Local\Programs\Python\Python39\python.exe -X utf8 -B -m unittest tests.test_platform_api tests.test_platform_graph tests.test_platform_local_replay_adapter tests.test_platform_lt11c tests.test_platform_lt15c_lock_readonly tests.test_platform_lt16a_llm_adapter tests.test_platform_lt21_real_reduction tests.test_platform_lt22_per_run_selection tests.test_platform_reducer tests.test_platform_replay_jobs`
- 只读 UI 证据复现（需以 DS opt-in 启动后端）：GET `/api/health`、`/api/runs/lt21_real_ds_5556_v4`、`/api/runs/lt21_real_ds_5556_v4/replay-result`，浏览器打开 `http://127.0.0.1:8000/#/pages/index/index` 与 `http://127.0.0.1:8000/#/pages/runs/detail?id=lt21_real_ds_5556_v4`。

## 6. 已知限制与边界（如实列出）

| 项目 | 状态与边界 |
|---|---|
| 模型范围 | 本轮仅 DeepSeek（`deepseek-chat`）；未接 Qwen（待 DS 路验证后另行授权） |
| LT-22 新真实 run | 本轮未做；只复用 LT-21 v4 做只读 UI 验收；未启动 emulator/5554、未改历史 runs |
| LT-21 v1/v2 | 修复前历史产物，保持不可变；根 manifest `real_model_called` 曾被 replay 回填覆盖，真实调用以 `reducer_model_call.json` + `mock=false` 证明；v4 为最终证据 |
| LT-21B / LT-21C | 已修复并由 v3/v4 验证；v1/v2 不回写 |
| LT-20 既有改动 | `device_replay.py` / `clean_reset_binding.py` / `local_replay_adapter.py` 由更早 LT-20/LT-20C 5556 适配修改；LT-22 只做当前基线对齐，历史 LT-15E 哈希仍保留在旧 manifest |
| provider 脱敏 | health 仅 `provider="external-config"`；provider 条目名/凭据/base_url/Authorization 不进入前端、request.json、manifest、runs、回执 |
| 运行锁文件 | `.runs.llm-tr-backend.lock`（当前 451 B，SHA-256 `123eb720…`）为运行锁文本，OS 锁已释放；不作为 run 证据 |
| runs 目录数 | 磁盘 46 个目录（含 `__device` 目录与 LT-20/LT-21 新增）；LT-21 四个根 run 与对应 `__device` 目录完整保留，不回写 |
| 录屏等 v2 遗留项 | v2 报告已列限制（mp4v 无音轨、受限 locator 未实现等）继续有效，本报告不重复改写 |

## 7. 冻结清单与追溯入口

- 本报告：`docs/LLM-TR_10日成果报告_v3.md`（本文件）。
- 最终冻结清单 v3：`docs/LLM-TR_10日最终冻结清单_v3.json`（schema `llm-tr-d10-final-freeze-3`，supersedes v2；登记新代码、回执、证据、web dist、备份哈希与历史边界）；v1/v2 清单保持字节不变。
- LT-21：`platform/LT-21_REAL_DS_5556_RECEIPT.md`、`platform/LT-21_REAL_DS_5556_EVIDENCE.json`、`platform/backend/LT-21_BACKUP_RECORD.json`、`runs/lt21_real_ds_5556_{smoke_v1,v2,v3,v4}`。
- LT-22：`platform/LT-22_WEB_UI_REDUCTION_RECEIPT.md`、`platform/LT-22_BACKUP_RECORD.json`、`web/docs/verify/lt22_build_record.json`、`lt22_backup_record.json`、`lt22_regression.json`、`lt22_ui_acceptance.json`、`lt22_readonly_api_evidence.json`、`lt22_file_hashes.json`、`lt22_upload_desktop.png`、`lt22_run_v4_desktop.png`。
- Web 启动（默认 mock）：在 `D:\KEA\LLM-TR` 执行 `py -3.9 -B platform\backend\api.py --port 8000`；需要显式 real-model 时追加 `--reduction-adapter real-model --allow-real-reduction --reduction-config-source providers-file --reduction-provider <entry>`（entry/凭据不写入产物）。