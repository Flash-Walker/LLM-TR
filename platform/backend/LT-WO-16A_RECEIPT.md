# LT-WO-16A 回执：真实 LLM reducer adapter 的离线实现（本单不真实调用模型）

- **工单**：LT-WO-16A —— 真实 LLM reducer adapter 离线实现 + `reducer.py` 接入；默认 `mock` 不变；真实 adapter 外部配置/环境变量、显式 opt-in、调用全量留痕与脱敏、解析失败/非法候选 fail-closed。
- **回执时间**：2026-12-18（Asia/Shanghai）
- **结论**：**PASS（离线实现与回归）**。本单完成真实 adapter 接口、`reducer.py`/`offline_dry_run.py`/`RunService` 显式接入、外部配置（仓库外文件或环境变量）、每次真实调用的 prompt/raw/模型/token/耗时/candidate/validation 留档、密钥与 metadata 脱敏/白名单、解析/非法候选/传输失败 fail-closed；默认 mock 行为与产物逐字节不变。**本单未读取真实 `providers.json`、未发任何真实网络请求、未调用任何真实模型、未使用任何真实凭据。**
- **LT-WO-16B 状态**：**未启动 / 待命**。收到本回执且司令部给出明确模型授权（**两个模型名 + 最大调用次数/预算**）后才启动；授权前不得真实联网调模型。
- **交付物哈希**（完整清单/逐文件 MD5+SHA-256 见 [LT-WO-16A_FILE_HASHES.json](<LLM-TR/platform/backend/LT-WO-16A_FILE_HASHES.json>)；本回执自身哈希在该清单与最终答复中给出）：

| 交付物 | 字节 | MD5 | SHA-256 |
|---|---|---|---|
| `platform/backend/llm_model_adapter.py`（新） | 31,132 | `a501461e81503e410348b5281759fd8e` | `a8724d2708be97cd684b056b040834c247c880e8e01ed294203c68c3164f05e0` |
| `platform/backend/reducer.py`（改） | 68,186 | `c79e72c08babd7ee158f5f0710f7b694` | `a1881517151f1a400d85535d3e2d555752e2fbf3b4c5621fb1f00c9d303d5671` |
| `platform/backend/offline_dry_run.py`（改） | 9,507 | `278acd253e678d287e200c106137cf27` | `92aff12ed00afb213bd6441c30681f8ae96f88a31feb914eb4fb001b9fd1a888` |
| `platform/backend/run_service.py`（改） | 144,908 | `32a9b2cc889d110a57e8f796380de1d0` | `97dc995e3f6678a2255d9bb0cae2e02de2fb91a9400e3b585a9eb3f6813d8251` |
| `platform/backend/README.md`（改） | 174,553 | `7f676ae439cfe022643e9a39a7917ed7` | `b808d9bfced64f7dc3dd46c7e7002a6953ad6a3ba19c769e16b123fad8c7592c` |
| `tests/test_platform_lt16a_llm_adapter.py`（新） | 60,897 | `7b30fc576cd3f1c86543bf9b543c89f0` | `edfc3d17ee8bd9148b3aafe0740ea4a2800df85ea5d9b99a56e4c04ac1bef99f` |
| `tests/test_platform_reducer.py`（改，仅守卫） | 34,072 | `471531d03a90c736ff67c2acb713cafe` | `dbd26727b02670b665f255dabc0d8ec875883cbf9a28028fcc5ca9cb7da328b4` |
| `platform/backend/LT-WO-16A_BACKUP_RECORD.json` | 2,753 | `9edf612168f62d4451d1d4b802b40050` | `8775447c215b6e6d70ce2a236efb17b5330c9499f8a2e692778aa5a00357d510` |
| `platform/backend/LT-WO-16A_EVIDENCE.json` | 34,850 | `2fcf0715be8f53fa7018f825e90f234b` | `4f5b918529cd2b906085ad2e4f79412841a911dec4aa59714d6f73ca78b59842` |
| 测试/演示日志目录 `platform/backend/lt16a_test_logs/`（9 文件） | 见哈希清单 | — | 逐文件见哈希清单 |

> 本回执自身不嵌入自身哈希（避免自引用）；其字节数/MD5/SHA-256 记录在 `LT-WO-16A_FILE_HASHES.json` 与最终答复中。

---

## 1. 范围与默认行为（默认 mock 不变）

1. **新增 `platform/backend/llm_model_adapter.py`**：真实模型 adapter 接口（`RealModelAdapter` / `build_real_model_adapter` / `load_real_model_config`）、仓库外配置加载、密钥脱敏、allowlist 调用记录、OpenAI-compatible HTTP transport（`urllib`，无第三方依赖）、可注入 fake transport 边界。它是后端**唯一**允许读取外部凭据与发起模型 HTTP 的模块；仅在显式真实调用路径由 `reducer.py` 惰性导入。
2. **默认 `mock` 路径完全保留**：`reducer.py`、`offline_dry_run.py` 的 `--adapter` 默认 `mock`；`RunService` 默认 `reduction_adapter=None`；默认 mock 不导入 adapter 模块、不读取任何配置/环境凭据、不触网；`reducer_prompt.txt`、`reducer_raw_response.txt`、`candidate_keep.json`、`validation.json` 与既有测试/哈希行为**逐字节不变**；**不生成** `reducer_model_call.json`。fresh-process 演示已证明默认 mock 进程中 `llm_model_adapter` 不在 `sys.modules`。
3. **真实 adapter 双重显式 opt-in（fail-closed）**：
   - CLI：`--adapter real-model` **且** `--allow-real-model`；缺少任一 → `ADAPTER_NOT_AUTHORIZED`（exit 2），在导入 adapter 模块、读取配置、写盘、联网**之前**拒绝；fresh-process 已证明未授权路径不加载 `llm_model_adapter`、不建输出目录。
   - `RunService`：注入非 mock reduction adapter 时必须显式 `allow_real_reduction=True`；否则 `create_run` 在创建 run 前抛 `ADAPTER_NOT_AUTHORIZED`（不调用模型、不写 run/产物）。
   - 真实调用必须留痕：`write=False`/`--no-write` 被拒绝（`REAL_MODEL_ARTIFACTS_REQUIRED`）；adapter 未提供调用记录时拒绝（`MODEL_CALL_METADATA_MISSING`）。
4. **入口范围**：真实调用入口为 `reducer.py`/`offline_dry_run.py` 显式 CLI 与 `RunService(..., reduction_adapter=..., allow_real_reduction=True)` 程序化注入。**`api.py` 未改**：API/HTTP 与既有 CLI 默认仍为 mock，未新增真实 reducer 的 API 开关（如 LT-16B 需经 HTTP API 触发真实 reducer，请另下工单评审鉴权/预算门禁）。
5. **本单未执行**：任何真实模型/真实网络调用、真实 `providers.json` 读取、真实凭据使用、设备/AVD/Replayer/后端服务启动、历史 run 写入、web/device 修改。

## 2. 外部配置（仓库外文件 / 环境变量）

- **外部文件**：默认 `%USERPROFILE%\.llm_probe\providers.json`（本机即 `C:\Users\Lenovo\.llm_probe\providers.json`，位于仓库外）；`--providers-config PATH` 可覆盖；`--config-source providers-file` 强制文件；`auto` 在无环境三元组时走文件。路径解析后若位于仓库内 → `ADAPTER_CONFIG_INSIDE_REPO`（读取前拒绝）；**禁止把配置/凭据放入仓库**。
- **条目结构**：沿用既有外部 probe 配置的 JSON 对象结构（顶层条目名仅用于 `--provider` 内部选择；条目提供 endpoint、模型名、凭据字段与可选采样/超时参数）。为确认结构兼容性仅查看了外部 probe 的**脚本**（非 `providers.json`）；**真实条目名、字段值、额外 metadata、endpoint、headers 不打印、不写日志、不写 `runs/`、不写入 README 或任何交付物**。
- **环境变量**：`--config-source env` 强制环境变量；`auto` 在存在模型/endpoint/凭据类环境变量时优先 env；变量名与必填项以 `llm_model_adapter.py` 顶部 `ENV_*` 常量为准（不写入 README/日志/运行产物）；缺失 → `ADAPTER_CONFIG_MISSING`，错误信息不含变量名/值。
- **显式参数**：`--provider`（file 模式必选，仅内部选择、不回显）、`--providers-config`、`--config-source auto|providers-file|env`、`--model`（覆盖模型名，支持同 endpoint/凭据切换模型，供 LT-16B 两个模型名使用）、`--temperature`、`--max-tokens`、`--timeout-seconds`。
- **无 `--api-key` 类 CLI 参数**：凭据只能来自仓库外文件或环境变量，避免进入 shell 历史/进程参数/仓库文件。
- 配置错误（缺失/坏 JSON/条目不存在/缺凭据/坏 endpoint/仓库内路径）在真实调用与产物写入前 fail-closed；错误只给通用原因，不回显凭据、条目名、metadata、路径内容、endpoint 或 JSON 内容。endpoint 仅接受 `http`/`https`，禁止内嵌凭据/query/fragment。

## 3. 每次真实 reducer 调用的记录与脱敏

真实调用产物（CLI `--out-dir` 或 `RunService` run 目录；默认 mock 不生成 call 记录）：

| 产物 | 内容 |
|---|---|
| `reducer_prompt.txt` | 渲染后的完整 prompt（与发送给模型的 prompt 一致） |
| `reducer_raw_response.txt` | 真实模型原始文本；若含凭据样内容先脱敏为 `[REDACTED]`；HTTP/传输/响应结构失败时为空字符串，错误在 call 记录 |
| `reducer_model_call.json` | 调用记录 schema `llm-tr-reducer-model-call-1`：`call_id`、模型名、`adapter` 公开元数据（泛化 `provider="external-config"`）、`config_source`、`transport`、`request`（model/temperature/max_tokens/prompt 哈希+字节/attempt=1）、起止时间、`latency_ms`、`http_status`、`status`、`finish_reason`/`truncated`、白名单 `usage`（prompt/completion/total + available）、`response_id`/`response_model`、raw 输出哈希/字节、`error`（通用脱敏错误码/消息）、`redaction`（是否发生/次数）、`outcome`（parse_ok、validation_valid、validation_status、error_codes、keep_count）、`artifacts`、`candidate_sha256`/`validation_sha256`（及字节数） |
| `candidate_keep.json` | 模型候选（`mock_run=false`、`adapter.provider="external-config"`、`model_call` 摘要、`model_call_file`；解析失败时 `keep=null` + `parse.error`） |
| `validation.json` | 确定性校验（`scope` 注明真实模型调用；`model_call_file`；解析失败/非法候选 `valid=false`） |

- **恰好一次 transport 尝试、无自动重试**；`attempt=1`。`--no-write` 对真实调用被拒绝，不存在“调用但无留痕”。
- **记录白名单**：模型名、token 计数、耗时、HTTP 状态、finish reason、response id/model、哈希、通用 `config_source`/`transport`、outcome、错误码/脱敏消息。**不记录**：真实 provider 标签/条目名、API key（原始或指纹）、凭据字段名、原始配置/metadata、endpoint/base_url、请求头、原始 HTTP 错误响应体、usage 额外 metadata（如 details/service_tier）、配置路径。
- **脱敏**：精确凭据值、常见认证头/凭据赋值模式、`sk-…` 样 token、错误消息中的 URL → `[REDACTED]`/`[endpoint]`；并移除凭据字段/头名称；应用于 raw 文本、错误消息、异常字符串、`repr`/`info`/`last_call`；raw 文本脱敏保持 JSON 结构可用。**错误响应体不落盘**（仅状态码 + 通用消息）。
- **fail-closed 留痕矩阵**：

| 情况 | 结果 |
|---|---|
| 未授权 real-model（无 `--allow-real-model` / `allow_real_reduction=False`） | `ADAPTER_NOT_AUTHORIZED`（CLI exit 2；RunService 在创建 run 前拒绝）；不导入 adapter、不读配置、不联网、无产物 |
| 真实调用 + `--no-write` | `REAL_MODEL_ARTIFACTS_REQUIRED`（exit 2），未调用、无产物 |
| 配置缺失/非法/仓库内/条目不存在/坏 endpoint | `ADAPTER_CONFIG_*`/`ADAPTER_PROVIDER_NOT_FOUND`（CLI exit 2；未调用、不落凭据/metadata）；RunService 构造/异常路径同样 fail-closed |
| JSON 解析失败 | `candidate.parse.ok=false`；`validation` 含 `MODEL_OUTPUT_NOT_JSON`；**5 产物全写**（raw 保留原文/脱敏文本；call status=ok、outcome.parse_ok=false）；CLI exit 1；RunService 停 `REDUCED`/`validation_failed` |
| 非法候选（越界/重复/乱序/丢锚点/护栏失败） | parse ok、`validation_valid=false`、error_codes 保留；**5 产物全写**；CLI exit 1；RunService `REDUCED`/`validation_failed`，不进 `VALIDATED` |
| 传输异常 / HTTP 500 / 坏 JSON 响应 / 非文本 content | call `status=error`、通用脱敏消息、`http_status`、raw 为空；`validation` 含 `MODEL_CALL_FAILED`；**5 产物全写**；CLI exit 1；RunService `REDUCED`/`validation_failed`；1 次请求、无重试；错误体不记录 |

## 4. RunService 集成（真实 reducer 的可选程序化入口）

- **默认**：`RunService` 无 adapter → mock，行为/产物/manifest/flags 与既有测试完全一致（201 项后端回归全过）。
- **真实调用成功且校验通过**：`manifest.mock=false`、`manifest.real_model_called=true`、`offline_only=true`（仍无真实设备）；`candidate` 含 `model`、`model_call`、`usage`、`latency_ms`、`call_sha256`、`model_call_file`；`validation` 带 `model_call_file`；`artifacts` 含 `reducer_model_call.json`；`request.json.server_resolved.adapter="real-model"`/`real_model=true`；`get_result` 注明真实调用留痕（不再出现 “No real model was called”）。状态到 `VALIDATED`/`status=ok`。
- **非法候选 / 解析失败 / HTTP/传输错误**：状态停 `REDUCED`、`status=validation_failed`，错误记录对应 code（如 `KEEP_OUT_OF_ORDER`、`MODEL_OUTPUT_NOT_JSON`、`MODEL_CALL_FAILED`）；真实调用记录与 prompt/raw/candidate/validation 全部保留；`mock=false`、`real_model_called=true` 如实反映已发生的真实调用。
- **未授权**：`create_run` 在创建 run 前抛 `RunServiceError ADAPTER_NOT_AUTHORIZED`；adapter transport 不被调用、无 run 目录/产物。
- `run_service.py` 异常分支对真实调用额外做一次防御性脱敏，避免异常文本中的凭据样内容进入 manifest errors。

## 5. 可复现实验命令

本单所有实验均离线；**默认 mock 可直接复现；真实 adapter 路径用临时假配置 + 注入 fake transport 或 `127.0.0.1` 本地 fake HTTP**。完整测试命令、配置说明与 LT-16B 待命命令模板见 [README.md §13.4](<LLM-TR/platform/backend/README.md>)；摘要如下：

```powershell
cd D:\KEA\LLM-TR
# 1) LT-16A 专项（18 项；临时假配置 + fake transport + 127.0.0.1 fake HTTP；不读真实 providers.json、不发真实网络）
py -3.9 -B -m unittest tests.test_platform_lt16a_llm_adapter -v
# 2) reducer 既有（32 项；默认 mock 不变、未授权 real-model 拒绝、守卫更新）
py -3.9 -B -m unittest tests.test_platform_reducer -v
# 3) 后端完整（10 模块 → 201 项；3.9.13）
py -3.9 -B -m unittest tests.test_p0 tests.test_kea2_adapter tests.test_platform_graph tests.test_platform_reducer tests.test_platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c tests.test_platform_lt15c_lock_readonly tests.test_platform_lt16a_llm_adapter
# 4) 后端完整（Anaconda Python 3.11.7，无 FastAPI：201 run / 140 passed / 61 skipped）
& 'D:\Anaconda\python.exe' -B -m unittest tests.test_p0 tests.test_kea2_adapter tests.test_platform_graph tests.test_platform_reducer tests.test_platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c tests.test_platform_lt15c_lock_readonly tests.test_platform_lt16a_llm_adapter
# 5) Web 完整（5 模块 → 37 项；3.9 与 Anaconda 均 37 OK）
py -3.9 -B -m unittest tests.test_web_lt14 tests.test_web_api_contract tests.test_web_m3_package tests.test_web_lt15b tests.test_web_lt15e
# 6) 默认 mock 离线 CLI（只读 runs/graph_smoke_v1；输出到临时目录，不写仓库 runs/）
py -3.9 -B platform\backend\reducer.py --graph runs\graph_smoke_v1\graph.json --out-dir $env:TEMP\lt16a_mock_demo
# 7) 未授权 real-model 必须 fail-closed（exit 2，无输出目录）
py -3.9 -B platform\backend\reducer.py --graph runs\graph_smoke_v1\graph.json --out-dir $env:TEMP\lt16a_unauth_demo --adapter real-model
```

- 具体覆盖用例可直接运行（示例）：`tests.test_platform_lt16a_llm_adapter.LLMAdapterUnitTests`（配置/脱敏/记录/fail-closed）、`...LLMAdapterCLILocalHTTPTests`（CLI + loopback fake HTTP）、`...RunServiceRealReductionTests`（RunService 成功/失败/未授权）。
- **离线演示**：额外的临时 loopback 演示 harness（不落仓库；与测试覆盖重复）用 `reducer.py` 子进程跑了 6 个场景：默认 mock（不加载 adapter、无 call 文件）、未授权 real-model（exit 2、不加载 adapter、无输出）、真实文件配置成功、乱序非法候选、解析失败、HTTP 500；全部 1 次请求无重试、5 产物齐全、密钥/metadata/标签扫描干净；摘要与日志见 `platform/backend/lt16a_test_logs/offline_demo_summary.json`、`offline_demo.log` 及 `LT-WO-16A_EVIDENCE.json`。等价场景均可由上述 unittest 命令复现。
- **LT-WO-16B 获授权后命令模板（本单未执行）**：`reducer.py --adapter real-model --allow-real-model --config-source providers-file --provider <provider-entry> --model <authorized-model> --out-dir runs/<lt16b_run_dir>`（或 `--config-source env` 配 `ENV_*` 环境变量）；完整模板与 `<...>` 占位符见 README §13.4。**授权前不得执行。**

## 6. 测试与回归结果（2026-12-18）

| 套件 | 解释器 | 结果 | 日志 |
|---|---|---|---|
| LT-16A 专项 | Python 3.9.13 | **18 OK**（5.464 s） | `lt16a_test_logs/lt16a_llm_adapter_py39.log` |
| reducer 既有 | Python 3.9.13 | **32 OK**（0.704 s） | `lt16a_test_logs/reducer_py39.log` |
| 后端完整（10 模块） | Python 3.9.13 | **201 OK**（111.141 s，0 skipped） | `lt16a_test_logs/backend_full_py39.log` |
| 后端完整（10 模块） | Anaconda 3.11.7（无 FastAPI） | **201 run / 140 passed / 61 skipped**（20.661 s；skip 均为既有 FastAPI 条件 skip） | `lt16a_test_logs/backend_full_anaconda.log` |
| Web 完整（5 模块） | Python 3.9.13 | **37 OK**（11.141 s） | `lt16a_test_logs/web_full_py39.log` |
| Web 完整（5 模块） | Anaconda 3.11.7 | **37 OK**（10.635 s） | `lt16a_test_logs/web_full_anaconda.log` |
| Web 基线（3 模块，不含 LT-15E 并发文件） | Python 3.9.13 | **20 OK**（9.488 s） | `lt16a_test_logs/web_baseline_py39.log` |
| 离线 loopback 演示 | Python 3.9.13 子进程 | **6/6 场景符合预期**、扫描干净 | `lt16a_test_logs/offline_demo.log` / `offline_demo_summary.json` |

- **模块计数**：p0 19、kea2 4、graph 25、reducer 32、api 37、replay 20、local-adapter 17、lt11c 18、lt15c 11、lt16a 18 = **201**；Anaconda skip 61 = API 28 + replay 13 + local-adapter 8 + lt11c 7 + lt15c 5。
- **并发工单透明披露**：执行期间 **LT-WO-15E** 并发修改了 `web/docs/verify/`（快照内 web 7 文件：5 改 + 2 增）、`platform/device/`（6 文件 + 6 备份）、`tests/test_web_lt14.py`、`tests/test_web_lt15e.py`、2 个 device 测试（+备份），并于 12:55:08 写出 `lt15e_file_hashes.json`。LT-16A 未触碰上述文件；首次 Web 完整运行（约 12:50）在 LT-15E 收尾前出现 6 项仅与 LT-15E 清单/基线相关的失败；待其完成后复跑 **37/37 OK**（两解释器）。后端完整套件在 LT-16A 最终改动后两解释器均 **201 OK**。
- **未改资产（pre/post 快照）**：`runs/` 仍 24 目录，全部既有 run（A/B/C、LT-13 等）关键文件与全量目录哈希逐字节未变、无 staging；`uploads/`（499）、`contracts/`、`packages/`、`experiments/`、`agentic_replayer/`、冻结 Replayer v8.1（`eb226d00…`）均未变；仓库根 `.runs.llm-tr-backend.lock` 未变（450 B，`d8acf78a…`，本单未触碰/删除）。`platform/backend/` 变化仅 4 个修改 + `llm_model_adapter.py` + LT-16A 日志/证据文档；`tests/` 变化含本单 1 改 1 增 + LT-15E 并发变更。
- **环境**：LT-16A 未启动后端/AVD/emulator/Replayer；无 staging/pycache；无真实网络/配置读取。

## 7. 备份、修改与新增文件

- **改前备份**（`.bak_lt16a_pre_20261218_*`，备份与当前 identical 见 `LT-WO-16A_BACKUP_RECORD.json`）：
  - `platform/backend/reducer.py`（54,723 B；pre MD5 `f91df1e2d3f9c74b7fd1114104683d17`；SHA `8be432a0…`）
  - `platform/backend/offline_dry_run.py`（6,059 B；pre MD5 `d971e420fb618385277ad0358e401e1b`；SHA `bb60dfbf…`）
  - `platform/backend/run_service.py`（140,806 B；pre MD5 `e5536a657af2581a518061ae28ecbff7`；SHA `ae9de261…`）
  - `platform/backend/README.md`（150,006 B；pre MD5 `e5c2bc5c3cbf578a5397a83880ab18a7`；SHA `1fa3e3bb…`）
  - `tests/test_platform_reducer.py`（33,195 B；pre MD5 `f3f94b493346a021790f1d0ebf04ab5a`；SHA `dd1e69ce…`）
- **修改**：`reducer.py`（真实 adapter 惰性构造、双重 opt-in、`build_real_adapter`、`evaluate_trace(allow_real_model=...)`、call 记录与 failed 留痕、`MODEL_CALL_ARTIFACT`、验证 scope、CLI 参数、`--no-write` 拒绝、错误不再触发 adapter 导入）；`offline_dry_run.py`（同组真实参数；配置前置校验；真实输出摘要）；`run_service.py`（`allow_real_reduction` 门禁、真实调用/manifest/artifacts/flags/notes、异常脱敏）；`tests/test_platform_reducer.py`（**仅**守卫放行 `llm_model_adapter.py` 的网络/环境/凭据 token；其余模块仍禁止；既有 32 项断言不变）；`README.md`（§13 与旧说明更新）。**`api.py`/`package_store.py`/replay/device/contracts/Replayer 未改。**
- **新增**：`platform/backend/llm_model_adapter.py`、`tests/test_platform_lt16a_llm_adapter.py`、`LT-WO-16A_BACKUP_RECORD.json`、`LT-WO-16A_EVIDENCE.json`、`LT-WO-16A_RECEIPT.md`、`LT-WO-16A_FILE_HASHES.json`、`lt16a_test_logs/`（9 文件）。
- **备份完整性**：5 份备份与编辑前原文一致；`identical=true`；完整 MD5/SHA-256 见备份记录与哈希清单。

## 8. 安全/合规核对

1. **未读取真实 `providers.json`**：本单从未打开 `C:\Users\Lenovo\.llm_probe\providers.json`；仅查看外部 probe 的**脚本**以确认 JSON 结构兼容性（脚本中的 provider 标签未写入任何交付物/README/日志/产物）。测试基类将默认 provider 路径重定向至临时不存在文件；所有真实 adapter 测试只使用临时假配置（仓库外）或假 env 映射。
2. **未发真实网络请求**：真实 adapter 测试只使用注入 fake transport 或 `127.0.0.1` loopback fake HTTP（强制绕过代理）；无外部主机访问；fresh-process 演示中 mock/未授权路径根本不加载网络模块。
3. **密钥/metadata 零泄露**：真实 provider 标签、密钥值、凭据字段名、条目 metadata、endpoint、headers、错误体不打印/不写日志/不写 runs/不写 README；调用记录与 CLI 输出只含白名单字段；独立静态扫描：仅 `llm_model_adapter.py` 含网络导入与凭据 token；`os.environ` 仅 `local_replay_adapter.py` + `llm_model_adapter.py`；README 无环境变量/配置键名；交付物无完整 key-like 字面量（测试凭据在运行时拼接，非真实 key）；`FAKE-*` 合成值不在日志/证据/README 中出现。
4. **脱敏测试**：覆盖凭据回显于模型文本（raw/candidate 中 `[REDACTED]` 且 JSON 有效）、传输异常字符串、HTTP 500 错误体、坏 JSON 响应体、`repr`/`info`/`last_call`、usage/response 额外 metadata（`service_tier`/`prompt_tokens_details`/`system_fingerprint`/`provider`/`metadata` 等）均不泄露。
5. **fail-closed**：未授权、`--no-write`、配置错误、解析失败、非法候选、传输/HTTP/响应结构错误均按 §3 矩阵处理；无重试、无静默成功、无“调用无留痕”。
6. **默认不误用**：默认 mock/现有测试/服务不导入真实 adapter、不读配置、不联网；任何真实调用需显式 `--adapter real-model --allow-real-model`（或 `RunService` `allow_real_reduction=True`）+ 有效外部配置。
7. **守卫变更**：`tests/test_platform_reducer.py` 的唯一网络/环境例外由仅 `local_replay_adapter.py` 扩为 `llm_model_adapter.py`；其他模块禁令保留；`test_platform_api` 的模块守卫未改并仍通过。

## 9. 边界、限制与未决项（如实披露）

1. **本单未做真实调用**：真实 provider 兼容性（响应形状/usage/错误）待 LT-16B 首次获授权调用验证；结构仅按既有外部 probe 脚本推断（未读 `providers.json`）。
2. **无自动预算/次数控制**：adapter 一次调用只发一次请求、无重试、无内建调用次数/费用上限；LT-16B 的“两个模型名、最大调用次数/预算”须由司令部授权与操作流程约束并逐次留痕。
3. **严格响应形状**：仅接受 OpenAI-compatible `choices[0].message.content` 文本；缺 usage 记 null/available=false（不伪造）；`finish_reason=length` 记 truncated=true 并仍严格解析（通常 fail-closed）；HTTP/传输错误体不记录（防泄露），仅状态码 + 通用脱敏消息。
4. **脱敏范围**：凭据值、常见 header/赋值/`sk-…` token、字段名与错误 URL 自动脱敏；模型 prose 中不可预测的敏感内容不在自动识别范围（LT-16B 可审计）；raw 文本脱敏保持 JSON 结构。
5. **`RunService` 真实入口为程序化注入**；`api.py` 未新增真实 reducer API/CLI 开关；如 LT-16B 需 HTTP API 触发，请另开工单评审。
6. **Web 完整套件与并发**：本单未改 web；LT-15E 并发完成前后 Web 状态见 §6；最终 37/37 通过不改变 LT-16A 未触碰 web/device 的事实。
7. **LT-WO-16B 待命**：收到本回执且司令部给出明确模型授权（**两个模型名、最大调用次数/预算**）后才启动；授权前不得真实联网调模型；启动时须逐次保留 prompt/raw/call/candidate/validation 并按授权限额执行。

## 10. 结论

**LT-WO-16A 离线实现、接入、脱敏/留痕、fail-closed 与回归测试全部通过（默认 mock 不变；未读取真实配置、未发真实网络/未调真实模型）。LT-WO-16B 保持待命，等待本回执验收与司令部明确模型授权（两个模型名 + 最大调用次数/预算）后再启动。**
