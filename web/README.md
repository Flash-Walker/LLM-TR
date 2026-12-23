# LLM-TR Web（H5，真实上传 + 本地 API + 五态回放/判定 + 独立 Oracle 证据）

**LT-WO-14 当前交付**：在 M3 上传/离线校验/列表/详情基础上，详情页新增 **“开始回放”** 与受控轮询（`QUEUED → REPLAYING → VERDICT`），完整展示**五态判定**（`execution_status` / `oracle_status` / `target_reproduced` 三态 / `replay.status` / `verdict.kind` / `is_replay_result` / `device_started` / `fixture` / `real_model_called` / `oracle_verdict_allowed` + root/child 请求绑定），并逐条展示独立 Oracle 证据（`violation_details[]`、`extra_violations`、`unresolved_events`、`skipped_events`、`precondition_missing_events`、可点击 `evidence_path` 与截图预览）。  
默认只读后端不配置 replay adapter：POST `/replay` 真实返回 **503 `REPLAY_ADAPTER_NOT_CONFIGURED`**；仅 `VALIDATED` 可触发，已结束/进行中/非 VALIDATED 的冲突返回 **409** 并真实展示错误码与 message；`GET /replay-result` 的 409 `REPLAY_NOT_COMPLETED` / `REPLAY_RESULT_UNAVAILABLE` / `REPLAY_RESULT_INVALID` 不会被渲染成有效 VERDICT。  
**LT-WO-14 不修改 `platform/device/`、`platform/backend/`、`contracts/`、既有 `runs/`、`uploads/`；不启动真实设备/AVD/Replayer、不调用真实模型。** 离线未回放运行明确标为“未执行”；`PRECONDITION_MISSING` 不渲染成“目标复现”，`NOT_EVALUABLE` 显示 `null/未评估` 与实际原因；不使用旧 raw `bug_reproduced` 替代五态。

- 日期：2026-12-17（Asia/Shanghai）
- 技术栈：uni-app（Vue 3）+ Vite 5 + H5
- 后端：官方本地 FastAPI（`platform/backend/api.py`，`127.0.0.1:8000`；默认只读，回放需显式 `--replay-adapter local-device [--allow-real-device] [--allow-oracle-verdict]`）
- 回放只读正例数据源：`runs/lt11c_stage_b_real_v1`（`COMPLETED + TARGET_VIOLATION`，由甲阶段 B 落盘，本单只读）；非目标 stub：`replay_stub_invalid_trace_v1`（`INVALID_TRACE + NOT_EVALUABLE`）、`replay_stub_invalid_result_v1`（`invalid_result`、`is_replay_result=false`）
- 设备基线：`platform/device/profiles/wiki_rename102_v2_device_profile_v1.json`（LT-WO-07B）
- 样本包：[packages/wiki_rename102_v2_platform_package.zip](../packages/wiki_rename102_v2_platform_package.zip)（说明见 [packages/README.md](../packages/README.md)）
- 完整验证记录：[docs/verify/verification.md](docs/verify/verification.md)
- LT-WO-14 API 响应证据：[docs/verify/lt14_api_evidence.json](docs/verify/lt14_api_evidence.json)；E2E 断言：[main](docs/verify/lt14_e2e_assertions_main.json) / [isolated](docs/verify/lt14_e2e_assertions_isolated.json)；文件哈希清单：[lt14_file_hashes.json](docs/verify/lt14_file_hashes.json)；备份记录：[lt14_backup_record.json](docs/verify/lt14_backup_record.json)
- M3 原始响应证据：[docs/verify/m3_official_evidence.json](docs/verify/m3_official_evidence.json)（历史）

![真实 API 正例：五态 + Oracle 证据（LT-WO-14）](docs/verify/lt14-real-positive-desktop.png)

---

## 0. LT-WO-14 增量：五态回放 / 判定与独立 Oracle 证据

### 0.1 API 接入

| API | 页面行为 |
|---|---|
| `GET /api/health` | 详情页“回放能力”与上传页 API 卡展示 `replay_adapter_configured`、`replay_real_device_enabled`、`oracle_verdict_capability`、`launch_options`，以及 adapter、policy、bind/service；默认只读后端均为 `false` / `replay_adapter=none`。历史 VERDICT 按其落盘 replay-result 展示，不因当前 health 能力改写。 |
| `GET /api/runs` | 列表展示 state/status、`replay.status`、`verdict.kind`、Oracle 五态与 target 三态、`is_replay_result`；离线未回放运行明确标为“回放未执行”（`replay.status=NOT_STARTED`）；`is_replay_result=false`/`invalid_result` 标为无效结果。 |
| `GET /api/runs/{id}`、`/result` | 读取 state、state_history、replay 摘要、verdict、`is_replay_result`、`device_started`、`real_model_called`、flags 等；详情页展示根/子请求绑定（root `request.json` 与 child `replay/request.json` 分离）与有效 flags。 |
| `POST /api/runs/{id}/replay` | 仅 `state=VALIDATED` 时“开始回放”可点击；成功 **202** 后显示 job_id/queued 并开始受控轮询；**409**（`REPLAY_ALREADY_ACTIVE` / `REPLAY_ALREADY_FINISHED` / `RUN_NOT_VALIDATED` 等真实响应）与默认 **503 `REPLAY_ADAPTER_NOT_CONFIGURED`** 真实显示 code、HTTP 状态、message、details。 |
| `GET /api/runs/{id}/replay-result` | 200 展示完整对象；409 `REPLAY_NOT_COMPLETED`（未执行/未完成）、`REPLAY_RESULT_UNAVAILABLE`（如 invalid_result）、`REPLAY_RESULT_INVALID`（失效）分别显示错误码/标题/原因/明细，绝不渲染为有效 VERDICT，也不展示伪造的 violation evidence。 |
| `GET /api/runs/{id}/artifacts/{path}` | `violation_details[].evidence_path`、XML、JSONL、截图等证据可点击预览/新窗口打开；截图（`replay_after_screenshot` 或 `replay_after.png`）内联预览并校验 sha256。 |

### 0.2 轮询与停止条件

- 202 后轮询 `GET /api/runs/{id}`（1.2s 间隔）：实时更新 `QUEUED → REPLAYING → VERDICT`；详情页显示轮询中状态、已请求次数与 POLL TRACE（202 accepted / poll / terminal / stop）。
- **停止条件**：进入终态 `VERDICT`（或 replay.status 终态）、轮询请求出错、到达最大次数（150）或总时限（240s）、用户点“停止轮询”、页面 `onHide`/`onUnload`；停止后不再调度定时器（有上限，不会死循环）。
- 进入终态后自动刷新 detail 与 replay-result：有效结果展示证据；adapter_error/invalid_result 等无可解析结果时展示 409 的真实错误，不伪造判定。
- 页面直接打开 `QUEUED`/`REPLAYING` 运行会自动恢复轮询；进入终态/出错/离开即停。

### 0.3 五态与证据渲染规则

- `execution_status`：原样显示（含 `INVALID_TRACE`、`PRECONDITION_MISSING` 等非 `COMPLETED` 状态）与中文释义；`oracle_status` 完整支持 `TARGET_VIOLATION` / `NOT_REPRODUCED` / `PRECONDITION_MISSING` / `NOT_EVALUABLE`；`target_reproduced` 三态：`true`（目标复现）/`false`（未复现）/`null`（**未评估**）；并展示 `replay.status`、`verdict.kind`、`is_replay_result`、`device_started`、`fixture`（API 未返回时为 null）、`real_model_called`、`oracle_verdict_allowed`、adapter、root/child 请求绑定、flags。
- `PRECONDITION_MISSING`：显示“前置缺失 · 未达成目标判定”；`target_reproduced` 保持 `null/未评估`；证据标题为“缺失前置证据（非目标违规）”；**不渲染为“目标复现”**。`NOT_REPRODUCED` 显示 `false/未复现`。
- `NOT_EVALUABLE`：显示“未评估”、`target_reproduced=null（未评估）`与**实际原因**（如 `UNSUPPORTED_ACTION`、`execution_status=INVALID_TRACE`、`verdict.kind=not_evaluated` 且 `oracle_verdict_allowed=false`、`REPLAY_ADAPTER_ERROR` 等；原因来自 API 的 errors/verdict/adapter/flags）。
- `invalid_result` / `is_replay_result=false`：明确标为“无效结果 · 不构成判定”；`GET /replay-result` 409 错误独立展示；不显示 violation 证据。
- `violation_details[]` 逐条展示 `observed`、`expected`、`step`、`event_id`、`pbt_id`、`code`、`context`、可点击 `evidence_path`（预览内容 / 新窗口打开）；同时展示 `extra_violations`、`unresolved_events`、`skipped_events`、`precondition_missing_events`、`replay-result.errors`、`evidence.files`（滚动列表，可预览/打开）与截图内联预览。
- 旧 raw `bug_reproduced` 不参与展示或判定；页面只以 API 五态 + 落盘 `replay-result-1` + 独立 Oracle 证据为准。
- 离线未回放运行（`m3_upload_ui_v1` 等）：`execution_status=null`、`oracle_status=NOT_EVALUABLE`、`target=null`、`replay.status=NOT_STARTED`、`verdict.kind=null`、`is_replay_result=false`；错误面板显示 `REPLAY_NOT_COMPLETED · HTTP 409` 并明确“未执行”；“开始回放”按钮可用，点击默认后端真实得到 503。

### 0.4 截图（LT-WO-14）

| 场景 | 桌面 | 移动端 |
|---|---|---|
| 运行列表（当前文案/状态） | [lt14-runs-ledger-desktop.png](docs/verify/lt14-runs-ledger-desktop.png) | [lt14-runs-ledger-mobile.png](docs/verify/lt14-runs-ledger-mobile.png) |
| 上传页 health 能力标志 | [lt14-upload-health-desktop.png](docs/verify/lt14-upload-health-desktop.png) | — |
| 离线 VALIDATED（未执行 + 409 NOT_COMPLETED） | [lt14-offline-validated-desktop.png](docs/verify/lt14-offline-validated-desktop.png) | [lt14-offline-validated-mobile.png](docs/verify/lt14-offline-validated-mobile.png) |
| 默认后端 503（点击开始回放） | [lt14-default-503-desktop.png](docs/verify/lt14-default-503-desktop.png) | [lt14-default-503-mobile.png](docs/verify/lt14-default-503-mobile.png) |
| 真实 API 正例 `TARGET_VIOLATION` | [lt14-real-positive-desktop.png](docs/verify/lt14-real-positive-desktop.png) | [lt14-real-positive-mobile.png](docs/verify/lt14-real-positive-mobile.png) |
| 证据点击预览（XML） | [lt14-real-positive-evidence-preview-desktop.png](docs/verify/lt14-real-positive-evidence-preview-desktop.png) | — |
| 非 `TARGET_VIOLATION`：`INVALID_TRACE + NOT_EVALUABLE` | [lt14-non-target-invalid-trace-desktop.png](docs/verify/lt14-non-target-invalid-trace-desktop.png) | [lt14-non-target-invalid-trace-mobile.png](docs/verify/lt14-non-target-invalid-trace-mobile.png) |
| 失效态：`invalid_result` + 409 `REPLAY_RESULT_UNAVAILABLE` | [lt14-invalid-result-desktop.png](docs/verify/lt14-invalid-result-desktop.png) | [lt14-invalid-result-mobile.png](docs/verify/lt14-invalid-result-mobile.png) |
| 隔离后端 8001：真实 202→轮询→终态 `ADAPTER_ERROR` | [lt14-isolated-polling-terminal-desktop.png](docs/verify/lt14-isolated-polling-terminal-desktop.png) | — |
| 隔离后端 8001：真实 409 冲突展示 | [lt14-conflict-409-desktop.png](docs/verify/lt14-conflict-409-desktop.png) | — |

> 截图说明：详情页截图捕获 `#replay` 区块；为避免吸顶 `.section-nav` 在元素截图中遮挡，截图时仅注入 `display:none`（不改产品样式）。隔离 8001 使用临时 runs 根目录副本与 `local-device`（`allow_real_device=False`），adapter 在创建设备/子 run 前 fail-closed；不触碰既有 `runs/`，未启动设备/Replayer。

### 0.5 LT-WO-14 验证摘要

- `npm run build`（新增 alias，保留 `build:h5`）= `uni build --outDir dist`：**通过**，退出码 0；`web/dist` 15 文件 / 386,188 B。
- 浏览器（Edge headless，Puppeteer-core）：**main 14 场景 + isolated 4 场景全部断言通过，`page_errors=0`**；预期 console 资源错误仅为真实 409/503 响应（offline 1×409、503 2 次、invalid_result 1×409）。
- E2E 覆盖：运行列表文案/离线未执行/五态标签；上传页 health 四标志；离线 VALIDATED + `REPLAY_NOT_COMPLETED 409`；默认后端点击 → `REPLAY_ADAPTER_NOT_CONFIGURED 503` 且不启动轮询；`lt11c_stage_b_real_v1` 正例（五态、绑定、flags、violation 全字段、截图预览）；XML 证据点击预览；stub `INVALID_TRACE + NOT_EVALUABLE`；`invalid_result` + `is_replay_result=false` + 409 UNAVAILABLE；运行列表/公开 API 均未修改。
- 轮询 E2E：隔离 8001 真实 POST → 202 → 自动轮询至 `VERDICT`（`ADAPTER_ERROR`，`device_started=false`、无 `__device` child run、无设备）；真实 409 冲突（页面已加载 VALIDATED，后端已终态，点击“开始回放”得到 `REPLAY_ALREADY_FINISHED · HTTP 409` 并展示真实 message）；Puppeteer 路由拦截 harness 验证 `QUEUED→REPLAYING→VERDICT` 三段 DOM 实时更新、3 次 poll + 1 次终态刷新后停止；页面卸载后不再轮询。
- Node 测试（`node --test web/tests/replay.test.mjs`）：**9/9 通过**，覆盖 202 / 409（ACTIVE/FINISHED/NOT_VALIDATED）/ 503、三个 replay-result 409 代码、轮询至终态/错误/最大次数/显式停止、五态与证据渲染、PRECONDITION_MISSING / NOT_REPRODUCED / NOT_EVALUABLE、invalid_result/is_replay_result=false。
- Python Web 测试：`tests/test_web_lt14.py` + 既有 `test_web_api_contract.py` / `test_web_m3_package.py`；命令与计数见 [verification.md](docs/verify/verification.md) 与最终回执。
- API 响应证据：`lt14_api_evidence.json` 由默认 8000 只读后端抓取（health、runs、5 个 run 的 detail/result/replay-result、POST 503/409、XML/PNG/JSONL 产物），未修改任何 run；正例 SHA-256 与既有 `runs/lt11c_stage_b_real_v1/replay-result-1.json` 一致（`3b4d59d2…4bdd`）。
- 备份与范围：改前备份 `.bak_lt14_pre_20261217_*`（含 `web/dist` 15 文件）及哈希见 `lt14_backup_record.json`；`platform/device/`、`platform/backend/`、`contracts/`、既有 runs/uploads 哈希复核未变；完整清单 `lt14_file_hashes.json`。

### 0.6 LT-WO-14 已知边界

1. **默认只读后端无法在 UI 中完成真实回放**：默认 8000 返回 503；真实 202/轮询/409 的 UI 验证使用隔离 8001（临时 runs 副本 + `local-device` 但 `allow_real_device=False`，真实 adapter 在设备前 fail-closed）与 Puppeteer 路由拦截 harness；未启动设备/Replayer。真实 `TARGET_VIOLATION` 来自既有 `lt11c_stage_b_real_v1` 只读数据。
2. **`REPLAY_RESULT_INVALID` 无现有 run 可直接产生**：UI 分支、错误码与 message 展示由 Node 测试（fake 409）与静态/渲染断言覆盖；真实 API 证据覆盖 `REPLAY_NOT_COMPLETED` 与 `REPLAY_RESULT_UNAVAILABLE`。
3. **`PRECONDITION_MISSING` 无后端 run 正例**：五态/证据渲染由真实 LT-13 `replay-result-1.json`（只读）经 Node 测试验证；未修改/新增 runs；页面不将其渲染为目标复现。
4. **fixture 字段**：现有 run API 未返回 `fixture`（`null`）；页面如实显示 `null` 与说明，不推断/伪造。
5. **旧 raw `bug_reproduced`**：页面不读取；历史 stub raw 仅保留在既有 run 文件与 legacy 说明中。
6. **M3 历史局限**：P0 `scroll_left_right`、VC 仅哈希不执行、包缓存/重复上传等 M3 记录仍见下文；LT-WO-14 未改后端/上传逻辑。

---

## 1. 页面与真实 API 对应（M3）

| 页面 | 路由 | 调用的真实 API | 展示内容 |
|---|---|---|---|
| **上传页** | `pages/index/index` | `GET /api/health`、`POST /api/packages`、`POST /api/runs` | API 在线/离线、上传限制、拖入/选择 `.zip`、保留真实 File/tempFilePath、包校验摘要、创建运行结果、真实错误 |
| **运行列表页** | `pages/runs/index` | `GET /api/runs` | 真实 `run_id`、trace/state/status、`UPLOADED PACKAGE`、MOCK CANDIDATE、节点/keep 数、校验 PASS/FAIL、回放/判定阶段、Oracle 五态与 target 三态、`is_replay_result`；离线未回放标“回放未执行”；空列表/加载/错误 |
| **运行详情页** | `pages/runs/detail?id=<run_id>` | `GET /api/runs/{id}`、`/result`、`/replay-result`、`POST /replay`、`GET /api/health`、`/artifacts/{path}` | 包溯源、状态历史、图摘要、coverage、candidate、validation（9/9）、**回放能力/开始回放/轮询**、**五态判定与根/子绑定**、**独立 Oracle 证据（violation_details/异常分组/截图预览/证据文件）**、请求与产物 |

### 上传页（主流程）

1. **选择或拖入 `.zip`**  
   - 点击打开文件选择器；桌面端也可直接拖入 dropzone。  
   - 选择器返回真实 `File`（uni-app H5 的 tempFiles 即 File），并保留 `tempFilePath`（blob URL）；拖放使用原生 `dataTransfer.files`。**不是只记录文件名/大小。**
2. **上传校验**：`POST /api/packages`，`FormData` 字段名 `file`；成功后展示：
   - `package_id`、`trace_id`、`sha256`、`bytes`、`source_filename`、上传时间；
   - 包校验 `7 / 7 PASS`（`zip_safety`、`zip_limits`、`required_files`、`device_profile`、`canonical`、`vc_violation_checks`、`trace_organization`）；
   - events / XML 映射、`device_profile_hash`、`canonical_sha256`、`vc/violation_checks.py` 哈希（`executed=false`）与 P0 编译提示（如有）。
3. **创建运行**：先展示包结果，再自动调用 `POST /api/runs`，携带 `package_id`（可选 `run_id`、`note`）；成功后展示运行卡：`VALIDATED`、图 12 节点/17 边/3 自环、coverage `56 / 14 / 0` 与 `50 / 14 / 0`、candidate mock 6 keep、validation `9 / 9 PASS`、replay 未执行。
4. **同一页再次创建**：包已上传时按钮变为“用已上传包创建运行”，不会重复上传；修改 `run_id` 可创建另一条运行；相同 `run_id` 会真实触发 409 `RUN_ID_EXISTS` 并显示。  
   - 刷新页面后包状态不保留；同一 zip 重新上传会按后端设计返回 409 `PACKAGE_EXISTS`（显示真实错误；已有运行仍在列表/详情页）。
5. **错误展示**：缺文件（`PACKAGE_FILE_MISSING`，客户端）、非法/缺失包内容（422，如 `DEVICE_PROFILE_HASH_MISMATCH`、`MISSING_XML`/`MISSING_APK`…）、重复 run_id（409）、重复包（409）、后端离线（`API_UNREACHABLE`）均显示真实 code、HTTP 状态、message 与 details。
6. **调试次要入口**：服务端固定样本路径入口保留为默认折叠的“DEBUG / SECONDARY — 服务端登记样本”，不接收本地文件、不上传 package；不占用主流程。

### 运行列表页

- 进入/返回页面调用 `GET /api/runs`；只渲染 API 返回的真实 runs，无静态占位。
- 真实上传的运行显示 `UPLOADED PACKAGE` 标签；`source` 显示在 meta 行。
- 空列表显示“还没有运行记录”；不可达/4xx 显示真实错误与重试；离线未回放运行标“回放未执行/未执行”；QUEUED/REPLAYING/VERDICT 已接入，按 API 显示 replay.status、verdict.kind、Oracle 五态与 target 三态（`null → 未评估`）。

### 运行详情页

- 调用 `GET /api/runs/{run_id}`、`/result` 与 artifact URL；展示：
  - 头部 `UPLOADED PACKAGE` 标签、`package_id`/`package_sha256` 简短摘要；
  - **graph** 摘要：12 节点/17 边/3 自环、transitions、signature、13/13 业务断言、graph SHA；
  - **coverage**：all events `56 / 14 / 0`、action events `50 / 14 / 0`、按事件类型分区（全部来自 API）；
  - **candidate**：`MOCK RUN`、mock adapter、keep IDs（6 条）、rationale、原始响应；
  - **validation**：`9 / 9 PASS` 横幅 + 9 项检查明细；
  - **replay/verdict（LT-WO-14 已接入）**：`GET /api/health` 能力标志；仅 `VALIDATED` 可“开始回放”，202 后受控轮询 `QUEUED → REPLAYING → VERDICT`；完整五态（`execution_status`/`oracle_status`/`target_reproduced` 三态/`replay.status`/`verdict.kind`/`is_replay_result`/`device_started`/`fixture`/`real_model_called`/`oracle_verdict_allowed`）、root/child 绑定、有效 flags；`GET /replay-result` 200 展示独立 Oracle 证据，409 错误分别展示；`PRECONDITION_MISSING` 不渲染为目标复现，`NOT_EVALUABLE` 显示未评估与实际原因；详见 §0；
  - **request/artifacts**：`source=uploaded_package`、`package_id`、`package_sha256`、`device_profile_hash`、normalized/source_map 哈希、解压/组织路径、全部产物（含 SHA-256/字节数/打开）与证据文件预览。
- 缺少 `?id=`、未知 run（404）、API 不可达均显示真实错误；部分 artifact 失败保留摘要并逐项报错。

---

## 2. API base 与 `VITE_API_BASE`

- 默认 API base：**`http://127.0.0.1:8000`**（`src/api/client.js` 的 `DEFAULT_API_BASE`）。
- 可用 `VITE_API_BASE` 覆盖，例如 `VITE_API_BASE=http://127.0.0.1:8001`。
- 特殊值 `VITE_API_BASE=.`（或空）表示同源相对路径，供 Vite dev proxy 转发到 8000。
- 前端源码与构建产物只包含本机 loopback URL（`tests/test_web_api_contract.py` 锁定）。

---

## 3. 启动与上传步骤（M3 正式路径）

### 环境

| 项 | 本机实测 |
|---|---|
| Node.js / npm | `v24.21.0` / `11.19.0`（`package.json` engines: node ≥ 22.12.0） |
| 后端 Python | Python 3.9.13，FastAPI 0.119.0 / uvicorn 0.37.0 / httpx 0.28.1 |
| HBuilderX | 已安装；D1–D5 均未打开 GUI，构建/预览使用 npm CLI |
| 浏览器 | 本机 Microsoft Edge（headless 验证） |

### 正式启动（已用于 M3 E2E）

```powershell
# 1) 构建 H5（产物 web/dist）
cd D:\KEA\LLM-TR\web
npm install
npm run build        # LT-WO-14 起支持；等价于 npm run build:h5

# 2) 在仓库根目录以默认方式启动官方后端（仅 127.0.0.1:8000，托管 web/dist；默认只读，POST /replay -> 503）
cd D:\KEA\LLM-TR
& 'C:\Users\Lenovo\AppData\Local\Programs\Python\Python39\python.exe' -X utf8 platform\backend\api.py
# 打开：http://127.0.0.1:8000/
```

### 上传步骤

1. 打开 `http://127.0.0.1:8000/`；右上 API 状态应为 `ONLINE`（`http://127.0.0.1:8000`，服务 `llm-tr-backend`）。  
2. 在上传页拖入或选择：[packages/wiki_rename102_v2_platform_package.zip](../packages/wiki_rename102_v2_platform_package.zip)。  
3. 可选填写 `run_id`（M3 使用 `m3_upload_ui_v1`）与 note；点击 **“上传 .zip 并创建运行”**。  
4. 预期：包卡 `package_id=pkg_cfde57d5823e9a96`、`7 / 7 PASS`；运行卡 `VALIDATED`、12/17/3、coverage `56 / 14 / 0` 与 `50 / 14 / 0`、candidate mock 6、validation `9 / 9 PASS`、replay 未执行。  
5. 点击“查看本次运行”或“打开运行列表”；刷新后运行仍在。

M3 正式 E2E 已生成证据：`runs/m3_upload_ui_v1/`（8 文件）、`uploads/pkg_cfde57d5823e9a96/`、[docs/verify/m3_official_evidence.json](docs/verify/m3_official_evidence.json)。

### 可选：Vite dev 预览（非 M3 验收路径）

后端没有 CORS 中间件；从 `http://127.0.0.1:5173` 直接请求默认 `http://127.0.0.1:8000` 会被浏览器拦截。开发预览请使用同源代理：

```powershell
# 终端 1（仓库根目录）：启动官方后端
& 'C:\Users\Lenovo\AppData\Local\Programs\Python\Python39\python.exe' -X utf8 platform\backend\api.py

# 终端 2：
cd D:\KEA\LLM-TR\web
$env:VITE_API_BASE = '.'
npm run dev:h5
# 打开 http://127.0.0.1:5173/
```

- `vite.config.js` 已将 `/api` 代理到 `http://127.0.0.1:8000`；页面仍只访问本机。
- 注意：dev 代理下的上传链路未纳入 M3 正式验收；正式验收使用 8000 同源路径。
- 若需不经代理直连其他本地端口：`VITE_API_BASE=http://127.0.0.1:<port>`。

### 可选：HBuilderX

- 项目为 uni-app CLI/Vite 结构（`src/manifest.json` 中 `vueVersion: "3"`、`src/pages.json`、`vite.config.js`），可导入；**HBuilderX GUI/自带运行链未实测**。已验证 npm CLI 构建与正式后端托管。

### 构建命令

```powershell
cd D:\KEA\LLM-TR\web
npm run build        # 等价于 npm run build:h5（LT-WO-14 新增 alias）
# Compiler version: 5.39（vue3）
# DONE Build complete. → web/dist
```

---

## 4. API 不可用 / 空数据 / 错误降级

| 情形 | 页面行为 |
|---|---|
| API 不可达（上传页） | health 显示 `OFFLINE` + 连接错误；选择文件并提交显示 `API_UNREACHABLE`（含 URL/原因）；不显示 package/run 卡。 |
| API 不可达（列表/详情） | 列表显示“无法读取运行列表”+ `API_UNREACHABLE`/重试；详情显示“读取运行详情失败”；无假数据。 |
| 空列表（API 正常、0 条） | 显示“还没有运行记录”与“去创建运行”；计数为 0。 |
| 未选择文件提交 | 客户端 `PACKAGE_FILE_MISSING`，不发上传请求。 |
| zip 校验失败 | 显示后端真实 code/HTTP/message/details（如 422 `DEVICE_PROFILE_HASH_MISMATCH`、`MISSING_XML` + 缺失清单）。 |
| 重复 run_id | 409 `RUN_ID_EXISTS`；保留已上传包卡、清除旧成功卡，不覆盖原运行。 |
| 重复 zip 上传 | 409 `PACKAGE_EXISTS`（后端不覆盖包/运行）；显示真实错误。 |
| 缺少/未知 run | 缺少 `?id=` 显示“缺少 run_id”；404 显示真实 `RUN_NOT_FOUND`。 |
| 部分 artifact 失败 | 保留 detail/result 摘要，逐项显示失败 artifact 的真实错误。 |

---

## 5. 验证记录（M3 正式后端，2026-12-17）

| 验证 | 结果 |
|---|---|
| `npm run build:h5` | 通过；`DONE Build complete.`；退出码 0；`web/dist` |
| 官方后端启动 | `-X utf8 platform\backend\api.py`；仅监听 `127.0.0.1:8000`；`llm-tr-backend v0.3.0`、`mock_only=true`、`web_dist_mounted=true` |
| 正式浏览器 E2E（Edge，Desktop 1440 / Mobile 390） | **26/26 检查通过**；`pageErrors=0`；3 条预期资源错误（故意触发 1×409 + 2×422），无意外 console error；见 [verification.md](docs/verify/verification.md) |
| 主流程 | `POST /api/packages → 201`（`pkg_cfde57d5823e9a96`，7/7 PASS）；`POST /api/runs → 201`（`m3_upload_ui_v1`，`VALIDATED`） |
| 运行核对 | 图 12/17/3（13/13 业务断言）；coverage 56/14/0 与 50/14/0；candidate mock 6 keep；validation 9/9 PASS；replay `NOT_STARTED`/`null`/`NOT_EVALUABLE`/`null`；8 产物；`source_package` 指向 `uploads/pkg_cfde…/extracted` |
| 刷新持久化 | 详情 F5 后仍存在；列表刷新后仍存在（`GET /api/runs` 返回 3 条，含既有 2 条） |
| 错误探针 | 409 `RUN_ID_EXISTS`、409 `PACKAGE_EXISTS`、422 `DEVICE_PROFILE_HASH_MISMATCH`、422 `MISSING_XML` 均真实返回并在 UI/证据中记录 |
| 移动端 | 上传/列表/详情 `scrollWidth=390`，无页面级横向溢出 |
| API 离线（静态 4173 + 8000 关闭） | **9/9 通过**；上传/列表/详情显示真实 `API_UNREACHABLE`；无假数据；仅 loopback |
| 静态/包测试 | `tests/test_web_*.py` **16 tests OK**（web 契约 9 + 包完整性 7） |
| 官方后端合同测试 | `tests.test_platform_api` **35 tests OK** |
| 包完整性 | zip 64,999,523 B / SHA-256 `cfde57d5…baa8`；244 条目；240 源文件逐字节一致；源包未改；`platform_package.json` 记录勘误 |

完整命令、原始响应、失败探针与文件哈希见 [docs/verify/verification.md](docs/verify/verification.md) 与 [docs/verify/m3_official_evidence.json](docs/verify/m3_official_evidence.json)。

---

## 6. 已知限制 / 待解决

1. **包复用与重复上传**：同一 zip 再次上传返回 409 `PACKAGE_EXISTS`（后端设计，不覆盖）；页面只能在当前会话内复用已上传包。刷新页面后要再建运行，需要先查看/复用已有运行（当前没有包列表 UI；后端已有 `GET /api/packages/{package_id}`）。
2. **P0 编译限制**：`validation.p0_compile` 记录 `UNSUPPORTED_ACTION`（`scroll_left_right`，event line 4），不阻止上传/离线运行；回放/判定需显式配置 adapter 并在详情页触发（LT-WO-14）；默认只读后端 503；M3 阶段未做设备回放。
3. **VC 脚本**：`vc/violation_checks.py` 仅计算 SHA-256，从不 import/执行；页面显示 `executed=false`。
4. **API 仅 mock 候选**：candidate 来自离线 mock adapter；页面显示 `MOCK CANDIDATE` / `MOCK RUN`；`real_model_called=false`；回放适配器 `is_mock` 与候选 mock 相互独立。
5. **回放/判定已接入（LT-WO-14）**：仅 `VALIDATED` 可触发；默认只读后端 503；已验证 202→`QUEUED→REPLAYING→VERDICT`、409 冲突、409 replay-result（NOT_COMPLETED/UNAVAILABLE/INVALID）与五态/证据渲染；真实设备执行仍需显式 `--replay-adapter local-device --allow-real-device`，本单未启动设备/Replayer。`PRECONDITION_MISSING` 不作为目标复现、`NOT_EVALUABLE` 显示未评估与实际原因。
6. **版本勘误**：源 `manifest.json` 与 `canonical.json` 的 `2.12.0/149` 是已知错误元数据，已保留原样并在 `platform_package.json` 标注；实际 APK 为 `2.7.50550-alpha-2025-11-17 / 50550`。
7. **开发预览 CORS**：5173 需 `VITE_API_BASE=.` + 代理；该链路上传未纳入 M3 验收。若 8000 被占用，可用 `api.py --port 8001` 的默认只读服务；页面 API base 为构建期值，跨端口验证需 `VITE_API_BASE=.`（同源）或对应端口构建。
8. **HBuilderX GUI 未实测**；npm CLI 已验证。
9. **运行目录与上传缓存**：M3 在仓库 `runs/m3_upload_ui_v1/` 与 `uploads/pkg_cfde57d5823e9a96/` 生成正式证据；LT-WO-14 未修改既有 runs/uploads，验证使用只读既有 run + 临时目录副本；未清理 `uploads/`（后端不提供删除/GC）。
10. **LT-WO-14 截图/隔离说明**：详情页截图为 `#replay` 元素截图（截图时隐藏吸顶导航）；隔离 8001 使用临时 runs 副本与 `allow_real_device=False` 的 local-device adapter（fail-closed，不启动设备/子 run）；Puppeteer 路由拦截 harness 仅验证轮询时序，不产出交付判定截图。

---

## 7. 目录结构（M3）

```text
LLM-TR/
├─ packages/
│  ├─ wiki_rename102_v2_platform_package.zip       # 64,999,523 B; sha256 cfde57d5…baa8
│  ├─ wiki_rename102_v2_platform_package.build.json
│  ├─ build_package.py
│  └─ README.md
├─ runs/m3_upload_ui_v1/                           # M3 正式 E2E 证据（8 文件）
├─ uploads/pkg_cfde57d5823e9a96/                   # 上传包缓存（source.zip/extracted/organized/package.json）
└─ web/
   ├─ index.html / package.json / package-lock.json / .env.example
   ├─ vite.config.js                               # 5173 + /api 代理 + 忽略编辑器临时文件
   ├─ README.md
   ├─ src/
   │  ├─ api/client.js                             # 默认 base、VITE_API_BASE、上传/运行/回放 POST+replay-result、ApiError
   │  ├─ utils/format.js
   │  ├─ utils/replay.js                           # LT-WO-14 五态/证据视图 + 有界轮询器（Node 可测）
   │  ├─ components/{ConsoleHeader,StatePanel}.vue
   │  └─ pages/
   │     ├─ index/index.vue                        # 真实上传 + 包摘要 + 创建运行 + health 能力 + 折叠调试入口
   │     └─ runs/{index,detail}.vue                # 列表（状态/五态摘要）/详情（回放/五态/Oracle 证据）
   ├─ tests/replay.test.mjs                        # LT-WO-14 Node 测试（202/409/503、轮询、五态/证据）
   ├─ docs/verify/
   │  ├─ verification.md                           # M3 + LT-WO-14 验证记录
   │  ├─ m3_official_evidence.json                 # M3 真实响应与错误探针（历史）
   │  ├─ lt14_api_evidence.json                    # LT-WO-14 只读 API 响应证据
   │  ├─ lt14_e2e_assertions_{main,isolated}.json  # LT-WO-14 E2E 断言
   │  ├─ lt14_capture_api.py                       # API 证据采集脚本（只读）
   │  ├─ lt14_backup_record.json / lt14_file_hashes.json
   │  ├─ m3-*.png                                  # M3 截图（历史）
   │  └─ lt14-*.png                                # LT-WO-14 桌面/移动端/错误/隔离截图
   └─ dist/                                        # npm run build（=build:h5）产物
```

`tests/test_web_lt14.py` 为 LT-WO-14 Web 契约/证据测试（位于仓库 `tests/`，与既有 Web 测试并列）；默认后端只读验证命令与全部计数见 [verification.md](docs/verify/verification.md)。

## 8. M3 截图

| 桌面 | 移动端 |
|---|---|
| ![上传页](docs/verify/m3-upload-initial.png) | ![上传页移动](docs/verify/m3-upload-mobile.png) |
| ![上传成功](docs/verify/m3-upload-success.png) | ![运行列表移动](docs/verify/m3-runs-mobile.png) |
| ![运行列表](docs/verify/m3-runs.png) | ![运行详情移动](docs/verify/m3-detail-mobile.png) |
| ![运行详情](docs/verify/m3-detail.png) | — |

错误/离线：[重复 run_id](docs/verify/m3-upload-duplicate-run-id.png)、[device_profile hash 错误](docs/verify/m3-upload-bad-hash.png)、[离线上传](docs/verify/m3-offline-upload.png)、[离线列表](docs/verify/m3-offline-runs.png)、[离线详情](docs/verify/m3-offline-detail.png)。
