# LLM-TR backend（离线图构建 + 真实模型 / K2R reducer + 本地 FastAPI）

> **LT-31 当前契约（2026-12-24，mock 已从平台方法移除）**：`POST /api/runs` 必须显式选择 `reduction_adapter`：`real-model`（图引导真实模型）、`real-model-raw`（无图 raw-trace 消融，跳过 `graph.json`）、`k2r`（真实 Kea2Reducer，不调用 LLM）。**不提供 `mock` 方法，也没有默认 mock 回退**：省略方法 → 400 `REDUCTION_METHOD_REQUIRED`（不创建 run 目录）；显式 `reduction_adapter="mock"` → 422 schema 拒绝；未 opt-in 的 `real-model`/`real-model-raw` → 400 `REAL_REDUCTION_NOT_AUTHORIZED`；未 opt-in 的 `k2r` → 400 `K2R_REDUCTION_NOT_AUTHORIZED`。CLI `--reduction-adapter` 默认 `none`，choices 仅为 `none/real-model/k2r/real-model-raw`；`/api/health` 的 `reduction_mode_default=null`、`reduction_modes_available` 不再包含 `mock`、`reduction_adapter_default` 明示无 reducer/fail-closed。`MockTargetRoundAdapter` 仅保留为**测试专用依赖注入 stub**（`RunService(reduction_adapter=MockTargetRoundAdapter())` 且仅在直接注入时以 `selection="legacy_test_stub"` 运行）；历史 mock run 仍可由 `/api/runs`、`/api/runs/{id}` 只读显示，前端明确标注“历史 MOCK RUN（非实验方法）/ 历史模拟（MOCK · 非实验）/ 历史离线 mock（非实验方法）”，不计入实验方法。以下 §6 及 LT-21/LT-22 历史段落中出现的“默认 mock”均指 LT-31 之前的旧契约，以本段为准。

本目录为 LT-WO-05（graph builder）、LT-WO-06A（离线 reducer 骨架与确定性校验器）、LT-WO-08（本地 FastAPI 主程序 / 运行状态机）、**LT-WO-08B**（真实 Trace 包上传/校验/运行闭环 + Python 3.9 运行时统一）、**LT-WO-11A**（本地回放任务编排 + 状态机 + replay-result-1 入口）、**LT-WO-11B**（LocalReplayAdapter / 稳定 profile 口径 / Oracle 门禁）、**LT-WO-11C 阶段 A**（root/child request 分离绑定、staging 启动清理、CLI 显式 opt-in、真实 LT-12B v2 产物离线摄入）、**LT-WO-15C**（共享 `runs_root` 进程级 OS 文件锁单写保护、`--runs-root` 隔离、`--read-only` 只读观察者）与 **LT-WO-16A**（真实 LLM reducer adapter 的离线实现：默认 mock 不变，真实 adapter 仅显式 opt-in + 外部配置，调用全量留痕/脱敏；本单不读取真实 provider 配置、不发真实网络请求）的交付物。图/缩减/校验模块只依赖 Python 标准库；API 层依赖本机 `py -3.9` 已安装的 FastAPI/uvicorn。**当前平台默认不配置 reducer，创建运行必须显式选择 real-model/real-model-raw/k2r；mock 仅测试注入 stub，历史 mock run 只读保留。**

> **LT-WO-08B 增量速览**：`POST /api/packages`（multipart `file`）安全解压并校验上传包；`POST /api/runs` 支持 `package_id`（`organize_trace` + 显式 `source_package` + mock reducer + 校验）；运行 flags 改为从 manifest 读取；`agentic_replayer/errors.py` 加 `from __future__ import annotations` 后 py3.9 全量测试统一。详见 [§8](#8-真实-trace-包上传闭环lt-wo-08b)。
>
> **LT-WO-11A 增量速览**：状态机扩展 `VALIDATED → QUEUED → REPLAYING → VERDICT`；`POST /api/runs/{run_id}/replay` + `GET /api/runs/{run_id}/replay-result`；单进程串行后台 worker；可插拔 `ReplayAdapter` 边界（默认未配置 → 503 `REPLAY_ADAPTER_NOT_CONFIGURED`）；仅测试 stub adapter 验证；`replay-result-1` 按冻结契约 + 业务不变量校验；重启时 QUEUED/REPLAYING 任务 fail-closed 标记 `INTERRUPTED`。本轮不启动 AVD、不运行 Replayer、不调用真实模型/独立 Oracle。详见 [§9](#9-lt-wo-11a-回放任务编排d6d7-前半)。
>
> **LT-WO-11B 增量速览**：`device_profile` 校验改用 LT-WO-07B 稳定字段 hash（忽略 `captured_at`/`notes`/`profile_hash`，live `b7edd35b…`/baseline `1b1411be…` 均通过；改任一稳定字段即拒）；新增 `LocalReplayAdapter`（`is_mock=False`，子进程调用乙 `device_replay.py`；子 run `<backend>__device`；证据复制到后端 `replay/` 并改写 `replay-result-1`；真实执行默认 `allow_real_device=False`，本轮仅 fake runner/假脚本离线验证）；Oracle 默认拒绝、显式 `allow_oracle_verdict=True`+非 mock 才接受；只读验证实际 LT-10/LT-12 audit 产物通过；备份整改见 `LT-WO-11A_REMEDIATION.md`。**本轮不启动真实设备，真实联调留 LT-WO-11C**。详见 [§10](#10-lt-wo-11b-本地真实回放适配器与设备结果接入fake-runner-离线验证)。
>
> **LT-WO-11C 阶段 A 增量速览**：① 后端根 `request.json` 哈希与设备子请求（`evidence.request`→`replay/request.json`）**分开绑定并 fail-closed 校验**；adapter-backed 结果 `evidence.request` 只能指向 `replay/request.json`；旧 11A stub / 原始乙 child run 显式兼容路径已写清。② 服务启动/恢复前清理 runs root 下符合自身命名规则的孤立 `.replay_staging_*.tmp`（校验路径、拒绝符号链接、结果写入 health）。③ `api.py` 新增显式 opt-in：`--replay-adapter local-device`、`--allow-real-device`、`--allow-oracle-verdict`；默认仍无 adapter（503/fail-closed），真实设备默认关闭，mock/stub 永不接受 Oracle；health 如实报告能力；仍只监听 `127.0.0.1`。④ 用 fake runner 只读复制真实 `runs/lt12b_replay_v81_positive_v2/` 走完整链路：默认拒绝（`INVALID_RESULT`、无根结果）；显式允许 → `COMPLETED + TARGET_VIOLATION`、`target_reproduced=true`、violation 字段保留、`replay/` 证据与哈希全部通过；原 LT-12B run 未改。**本阶段仍不启动真实设备/AVD/Replayer/LLM**；详见 [§11](#11-lt-wo-11c-阶段-a离线加固与真实-lt-12b-v2-产物摄入) 与 [LT-WO-11C_STAGE_A_REMEDIATION.md](<LLM-TR/platform/backend/LT-WO-11C_STAGE_A_REMEDIATION.md>)。

> **LT-WO-15C 增量速览（本单不跑真机）**：① 所有可能写 `runs_root` 的后端实例在 staging 清理 / replay 恢复 / worker / 对外服务**之前**先取得该 `runs_root` 的**进程级 OS 文件锁**（`msvcrt.locking` / `fcntl.flock`，锁文件为 `runs_root` 同级的隐藏兄弟文件 `.<runs_root.name>.llm-tr-backend.lock`，绝不放入任何 run 目录）；第二个可写后端同 root 启动即失败 `RUNS_ROOT_LOCKED`（`run_server`/CLI exit 3），不清理 staging、不恢复、不改任何 run 文件。② 新增 `--runs-root PATH`（默认仍 `runs/`）与 `--read-only`：只读观察者不取写锁、不清 staging、不跑 recovery、不启 worker；只允许 GET/HEAD（写请求统一 403 `READ_ONLY`）；health 暴露 `read_only=true`、`auto_recover_replay=false`、`runs_root`；`--read-only` 与 `--replay-adapter local-device` / `--allow-real-device` / `--allow-oracle-verdict` 互斥并拒绝启动。③ 进程退出/异常结束由 OS 自动释放锁，遗留锁文件/PID 文本不会阻止正常重启；单实例重启仍按原 fail-closed 规则把遗留 QUEUED/REPLAYING 恢复为 `INTERRUPTED`（replaying 为 `INFRA_ERROR`），单实例 staging 清理照常。④ 新增 11 项回归测试（`tests/test_platform_lt15c_lock_readonly.py`）复现 LT-15A 事故并证明修复；本单未改 `runs/lt15_repeat_real_v2*`、`runs/lt11c_stage_b_real_v1*`、`platform/device/`、契约或冻结 Replayer，不启动 AVD/设备/Replayer/真实 LLM。详见 [§12](#12-lt-wo-15c共享-runs_root-单写保护与只读观察者) 与 [LT-WO-15C_RECEIPT.md](<LLM-TR/platform/backend/LT-WO-15C_RECEIPT.md>)。
>
> **LT-WO-21 增量速览（后端 API 接线真实模型 reducer 的显式 opt-in 路径，仅离线实现与离线单测）**：`api.py` 新增 `--reduction-adapter {mock,real-model}`（默认 `mock`）、`--allow-real-reduction` 及 `--reduction-provider`/`--reduction-model`/`--reduction-providers-config`/`--reduction-config-source` 透传；`real-model` 与 `allow-real-reduction` 必须成对出现且与 `--read-only` 互斥，否则启动选项校验 fail-closed（`main` parser.error exit 2、`run_server` 返回 2、`build_app_from_args` 抛 `ValueError`）。仅在显式 real-model + allow 路径惰性导入并调用 `reducer.build_real_adapter(...)` 构造适配器再传入 `RunService`；默认 mock 路径不导入 `llm_model_adapter`、不读配置；构造失败即启动失败，不回退 mock。`/api/health` 只暴露 reducer 侧布尔门禁、泛化 adapter 信息与模型名；provider 条目名/凭据/endpoint 不进入 health、`launch_options`、产物、日志或错误消息。离线单测 `tests/test_platform_lt21_real_reduction.py` 覆盖默认不加载、未授权/错配/只读冲突拒绝、loopback fake 走通 VALIDATED、HTTP 500/解析失败 fail-closed、缺配置/缺条目启动失败、provider 名不泄漏；临时 providers 文件位于系统 temp（仓库之外），不写仓库 `runs/`。
>
> **LT-WO-16A 增量速览（本单不真实调用模型）**：新增 `platform/backend/llm_model_adapter.py`（唯一允许读取外部凭据/发起模型 HTTP 的模块，惰性导入）并接入 `reducer.py`、`offline_dry_run.py` 与 `RunService`（显式 `allow_real_reduction=True` 注入）。默认 adapter 仍为 `mock`，行为与产物**逐字节不变**（不生成 `reducer_model_call.json`，不读取任何 provider 配置/环境凭据，不触网）。真实 adapter 采用**双重显式 opt-in**：`--adapter real-model --allow-real-model`（`RunService` 为 `allow_real_reduction=True`）+ 外部配置（仓库外 `%USERPROFILE%\.llm_probe\providers.json` 或环境变量；环境变量名见 `llm_model_adapter.py` 顶部 `ENV_*` 常量，不在本 README 展开；支持 `--provider`/`--providers-config`/`--config-source`/`--model` 等显式参数）。每次真实 reducer 调用写 `reducer_prompt.txt`、`reducer_raw_response.txt`、`reducer_model_call.json`（模型名、token 用量、耗时、HTTP 状态、finish_reason、脱敏结果/错误、outcome 等白名单字段）、`candidate_keep.json`、`validation.json`；解析失败/非法候选/传输错误一律 **fail-closed**（CLI exit 1 或 `RunService` 停在 `REDUCED`/`validation_failed`，全部留痕、不重试）。真实 provider 标签、密钥、条目 metadata、endpoint/headers 与错误响应体**从不打印、不写日志、不写入 `runs/`、不写入本 README**；错误/原始文本做脱敏。本单仅用临时假 provider 配置、注入 fake transport 与 `127.0.0.1` 本地 fake HTTP 做离线测试（**未读取真实 `providers.json`、未发真实网络请求**）；真实模型调用、两个模型名与调用次数/预算见待命的 LT-WO-16B，未获授权前不启动。详见 [§13](#13-lt-wo-16a真实-llm-reducer-adapter-的离线实现) 与 [LT-WO-16A_RECEIPT.md](<LLM-TR/platform/backend/LT-WO-16A_RECEIPT.md>)。
>
> **导入约定**：项目根目录存在名为 `platform/` 的目录，因此不要写 `import platform`（会与标准库冲突），也不要在 `platform/` 下放 `__init__.py`。请直接运行脚本，或把 `platform/backend` 加入 `sys.path` 后 `import graph_builder` / `import reducer`。测试文件已按此处理。

## 1. 一键离线 dry-run（推荐）

```powershell
cd D:\KEA\LLM-TR
python platform\backend\offline_dry_run.py --out-dir runs\graph_smoke_v1
```

（本机 PATH 的 `python` 是 WindowsApps 占位符时，改用项目自带解释器 `C:\Users\Lenovo\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`。）

产物（`runs/graph_smoke_v1/`）：

| 文件 | 说明 |
|---|---|
| `graph.json` | 真实 `graph-1` 图（`wiki_rename102_v2`，70 事件） |
| `graph_build_report.json` | 构建审计：节点/边/自环数、64 条动作事件建边决策、签名文本碰撞组（含 `cc3bda1eca`）、schema 校验、13 条业务断言 |
| `reducer_prompt.txt` | 渲染后的 reducer prompt（v1） |
| `reducer_raw_response.txt` | mock 适配器原始输出（**不是真实模型输出**）；仅显式 real-model 调用时为真实模型原始文本（必要时脱敏） |
| `candidate_keep.json` | mock 候选 keep 集合（`mock_run=true`）；真实调用时 `mock_run=false` 并带 `model_call` 摘要 |
| `validation.json` | 确定性校验结果（解析/越界/重复/乱序/锚点/护栏）；真实调用时 `scope` 注明发生过真实模型调用 |
| `reducer_model_call.json` | **仅真实调用生成**：调用记录白名单（模型名、token 用量、耗时、HTTP 状态、finish_reason、outcome、哈希等）；默认 mock 不生成 |

退出码：`0` = 图与候选均通过；`1` = 候选校验失败或真实调用解析/传输失败（fail-closed，仍保留 prompt/raw/call/candidate/validation 留痕）；`2` = 输入/配置/授权错误。默认 adapter 为 `mock`；显式 `--adapter real-model` 还必须同时提供 `--allow-real-model` 与仓库外配置，否则在读取配置/写盘/联网前以 `ADAPTER_NOT_AUTHORIZED` 拒绝（exit 2，不创建输出目录/文件）；真实调用强制留痕（`--no-write` 被拒绝）。LT-WO-16A 本单不执行真实调用，LT-WO-16B 待授权。详见 §13。

## 2. 分步命令

```powershell
# 仅构图 + 审计报告
python platform\backend\graph_builder.py
# 仅 reducer（读取现有 graph.json；默认 canonical 第三轮锚点；mock 适配器）
python platform\backend\reducer.py
# 校验已有产物、不写盘
python platform\backend\graph_builder.py --no-write
python platform\backend\reducer.py --no-write
```

`graph_builder.py` 默认输入：
- `experiments/wiki_rename102_v2/organized/normalized.jsonl`、`source_map.jsonl`
- `experiments/wiki_rename102_v2/canonical.json`（提供 `trace_id`、`steps.log` 哈希、源包路径）
- 源包 XML：`canonical.package.directory`（`D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\xml\`）
- 契约：`contracts/graph-1.schema.json`

## 3. 图语义（与 `contracts/README.md` §2 一致）

- 签名：一帧 XML 所有元素的非空 `resource-id` 去重排序、以 `\n` 连接、MD5 前 10 位（含 `com.android.systemui` 节点，不做 package 过滤）。
- `state_id`：`S01..` 按首次观测顺序（事件按 `source_line_1based`，同一事件先 pre 后 post）。
- `visit_count`：观测到该状态的不同事件数（`state_id`/`pre_state_id`/`post_state_id` 去重）；`first_event` 为最早观测事件。
- `edges`：仅 event-level **action** 事件且 pre/post 状态齐备时建边；按 `(from,to)` 聚合，自环保留并镜像到 `self_loops`。
- `event_state`：每事件一条；`event_level` 有状态；`boundary_only` / `missing` 的 `state_id`/`pre_state_id`/`post_state_id` 全为 `null`，不沿用上一帧、不补边。
- `boundary_only` / `missing` 判定：无 event-level XML 且**至少一个** PBT 边界帧可解析 → `boundary_only`（未解析的边界引用在 `boundary_only_details[].boundary_context` 中显式标 `resolved=false`，例如只有 start 边界可读而 end 缺失）；期望的 event-level 帧缺失，或边界上下文全部不可解析 → `missing`。两种情况都不会产生状态/边。
- `coverage`：必含 `by_event_type`。本样本：70 事件 = 56/14/0（50 Monkey + 6 ScriptInfo / 14 Script / 0 missing）；64 动作事件 = 50/14/0（0 个 Script 有 event-level XML）。
- 已知盲区：resource-id-only 签名会合并内容不同但结构相同的状态；本样本 54 个 detailed 捕获仅 12 个唯一签名，`cc3bda1eca` 同时覆盖初始态与 3 个 PBT 结束态（含截断标题）；图不是 Oracle。

## 4. Reducer 校验规则（`validation.json`）

| 检查 | 规则 | 失败码 |
|---|---|---|
| `parse` | 严格解析 JSON（对象含 `keep`，或顶层数组；容忍模型常见的 fenced 代码块及其前后说明文字；无 fence 时拒绝前后夹杂文本；不做任意文本中的贪婪 JSON 抽取） | `MODEL_OUTPUT_NOT_JSON` / `MODEL_OUTPUT_SCHEMA` / `KEEP_NOT_STRING` / `MODEL_OUTPUT_EMPTY` |
| `context` | candidate 的 `trace_id`、`graph_sha256` 必须匹配图 | `TRACE_ID_MISMATCH` / `GRAPH_HASH_MISMATCH` |
| `non_empty` | `keep` 非空 | `KEEP_EMPTY` |
| `out_of_bounds` | 每个 ID 必须存在于 trace | `KEEP_OUT_OF_BOUNDS` |
| `duplicates` | 不允许重复 ID | `KEEP_DUPLICATE` |
| `order` | 必须按 `source_line_1based` 升序（等值由重复检查处理） | `KEEP_OUT_OF_ORDER` |
| `anchors` | 必须包含全部锚点；配置锚点必须存在 | `ANCHOR_MISSING` / `ANCHOR_UNKNOWN` |
| `action_guard` | 至少保留一个 `action != null` 的可执行事件 | `KEEP_NO_ACTION_EVENT` |
| `pbt_boundary_guard` | 若保留某 PBT 轮（`pbt_id`）的事件，必须同时保留该轮至少一个边界标记（`pbt_start`/`pbt_pass`/`pbt_fail`） | `KEEP_PBT_ROUND_UNBOUNDED` |

- 锚点默认由 `canonical.target` 的第三轮派生：`third_round_source_line_1based`（key input，36）+ `third_round_fail_boundary_line_1based`（fail boundary，38）+ 同 `pbt_id` 的包裹 `pbt_start`（round start，33）；可用 `--anchors id1,id2` 显式覆盖。
- 校验器**不强制最小性**（只检查上述约束）；是否最小由 LLM/评审与回放结果判断。
- mock 适配器策略（`mock-target-round-v1`）：保留锚点所在 PBT 轮（本样本 `pbt-03`，源第 33–38 行，共 6 事件）+ 轮外锚点；输出明确标记 `mock_run=true`，**不代表真实模型判断**。
- prompt 中 app 基线使用勘误后的 `org.wikipedia.alpha 2.7.50550-alpha-2025-11-17 (versionCode 50550)`；不传播 manifest/历史 ENV 中已知错误的 `2.12.0/149`（见 `docs/sample_metadata_erratum_v1.md`）。

## 5. 测试

```powershell
cd D:\KEA\LLM-TR
# 图 + reducer（stdlib；3.9 与自带 3.12 均可）
python -m unittest tests.test_platform_graph tests.test_platform_reducer -v
# P0 + kea2（3.9 与 3.12 均可；errors.py 兼容修正后统一）
py -3.9 -m unittest tests.test_p0 tests.test_kea2_adapter -v            # 23 tests
# API（必须用装有 FastAPI/httpx 的 py -3.9；3.12 下 HTTP 用例自动 skip）
py -3.9 -m unittest tests.test_platform_replay_jobs -v                  # 20 tests (7 pure + 13 HTTP)
py -3.9 -m unittest tests.test_platform_local_replay_adapter -v         # 17 tests (9 pure + 8 HTTP; LT-WO-11B)
py -3.9 -m unittest tests.test_platform_lt11c -v                        # 18 tests (11 pure + 7 HTTP; LT-WO-11C 阶段 A)
py -3.9 -m unittest tests.test_platform_api -v                          # 37 tests (9 pure + 28 HTTP)
py -3.9 -m unittest tests.test_platform_graph tests.test_platform_reducer tests.test_platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c -v   # 149 tests
# LT-WO-15C（本单；不跑真机；纯锁/观察者/重启 + HTTP/CLI）
py -3.9 -B -m unittest tests.test_platform_lt15c_lock_readonly -v       # 11 tests (6 pure + 5 HTTP/CLI; LT-WO-15C)
# 后端全量（P0/kea2 + platform_* + LT-WO-15C；本单实测：3.9 183 OK；Anaconda 183 run OK skipped=61）
py -3.9 -B -m unittest tests.test_p0 tests.test_kea2_adapter tests.test_platform_graph tests.test_platform_reducer tests.test_platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c tests.test_platform_lt15c_lock_readonly
D:\Anaconda\python.exe -B -m unittest tests.test_p0 tests.test_kea2_adapter tests.test_platform_graph tests.test_platform_reducer tests.test_platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c tests.test_platform_lt15c_lock_readonly   # Anaconda 3.11 无 FastAPI/httpx：HTTP/CLI 61 项按设计 skip
# Web 相关 27 项（LT-14 11 + API 契约 9 + 包完整性 7；LT-WO-15C 实测 27 OK；另含 LT-15B 4 项共 31）
py -3.9 -B -m unittest tests.test_web_lt14 tests.test_web_api_contract tests.test_web_m3_package
# 全量（以下为 2026-12-17 19:21 +08 历史快照；含乙 LT-12B/12C 与 web/device 测试，且可能继续加测试/重建 web dist）
python -m unittest discover -s tests                     # 自带 3.12：318 run, OK (skipped=60: 28 API + 13 replay + 8 local-adapter + 7 lt11c + 4 条件 skip)
py -3.9 -m unittest discover -s tests                    # 3.9：318 run, OK (skipped=4 条件 skip)
```

> **并发测试说明（19:21 快照）**：乙在 LT-WO-10/09B/12/12B/12C 期间持续新增测试；全量现为 **318 run OK**（3.12 skipped=60；3.9 skipped=4；含乙 LT-12C 的 19 项并发测试），P0/kea2、平台 graph/reducer/API/replay/local-adapter/lt11c、device、乙的 web/oracle/lt12c 测试全部通过。各子集实测：`py -3.9 -m unittest tests.test_platform_api` → **37 OK**；`... test_platform_replay_jobs` → **20 OK**；`... test_platform_local_replay_adapter` → **17 OK**；`... test_platform_lt11c` → **18 OK**（3.12：11 pure 运行 + 7 HTTP skip）；`... platform_graph platform_reducer platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter` → **131 OK**（再加 `test_platform_lt11c` → **149 OK**）；`tests.test_p0 tests.test_kea2_adapter` → **23 OK**（3.9 与 3.12 均）。乙继续加测试时计数会变化，重跑以实际输出为准。LT-WO-11A/11B/11C 自身子集：replay 20、local-adapter 17、lt11c 18、API 37、平台+API+replay+local-adapter 131、加 lt11c 149、P0+kea2 23。

- `tests/test_platform_graph.py`：stdlib Draft 2020-12 子集校验器、真实图 schema 校验与变异拒绝、12 节点 / 17 边 / 3 自环、边集合与自环镜像、coverage 分区与 `by_event_type`、visit_count/first_event、事件→状态映射、签名碰撞组、缺失帧/部分捕获/边界-only 合成用例、CLI 与可复现性。
- `tests/test_platform_reducer.py`：锚点派生与 prompt、解析器正反例、越界/重复/乱序/丢锚点/空 keep/动作护栏/PBT 边界护栏、上下文不一致、mock 适配器端到端、坏输出保留、CLI 默认 mock/未授权 real-model 拒绝、产物确定性、无网络/无 provider key 访问守卫（LT-WO-16A 起仅对显式 opt-in 的 `llm_model_adapter.py` 放行网络/环境变量/凭据相关 token，其余后端模块仍禁止）。
- `tests/test_platform_lt16a_llm_adapter.py`（18 个用例；LT-WO-16A 新增，全部离线）：默认 mock 不加载配置/不生成 call 记录/产物不变；未授权 real-model（CLI/`offline_dry_run`/`evaluate_trace`/注入 adapter/`RunService`）在配置读取与联网前拒绝；仓库外临时 provider 配置与环境变量（变量名见 `ENV_*` 常量）两条路径，`--model` 覆盖与 `auto` 来源选择；外部配置路径必须在仓库外、缺失/坏 JSON/provider 条目不存在/缺凭据/坏 endpoint 等错误脱敏；注入 fake transport 与 `127.0.0.1` 本地 fake HTTP 两条真实 transport 路径；模型名/token/耗时/HTTP 状态/outcome 与 prompt/raw/candidate/validation/call 留档；非法候选（乱序）与 JSON 解析失败 fail-closed 留痕；HTTP 500/传输异常/坏 JSON 响应 fail-closed 且错误体/密钥/字段名/条目 metadata 不泄露；usage 与 response metadata 白名单；`RunService` 真实调用成功（`mock=false`/`real_model_called=true`）、非法候选与 HTTP 错误停在 `REDUCED`/`validation_failed`、未授权拒绝；`offline_dry_run` 真实 adapter 本地 fake HTTP。**全部使用临时假配置/fake transport/loopback，不读取真实 `providers.json`、不发真实网络**。
- `tests/test_platform_api.py`（37 个用例 = 9 个 pure `RunService` + 28 个 HTTP）：LT-WO-08/08B 全部用例；9 个 pure 用例在 3.12 也运行，28 个 HTTP 用例在 3.12 显式 skip。
- `tests/test_platform_replay_jobs.py`（20 个用例 = 7 个 pure validator/边界扫描 + 13 个 HTTP/worker）：stub 合法 COMPLETED+NOT_EVALUABLE → QUEUED→REPLAYING→VERDICT + replay-result 读取；INVALID_TRACE / EXECUTION_UNRESOLVED / INFRA_ERROR / DEVICE_MISMATCH / PRECONDITION_MISSING 不伪成功；无效 schema/越界 evidence/坏 hash/不变量冲突/旧 bug_reproduced/stub Oracle 声明 → INVALID_RESULT 且不暴露；未 VALIDATED 入队拒绝、默认无 adapter 503、缺 device profile 409、重复入队 409、并发串行、重启恢复 fail-closed、活跃任务崩溃恢复并丢弃陈旧 worker、结果篡改后 `is_replay_result=false`（含篡改合法执行失败结果时顶层 `status` 也翻转为 `replay_invalid_result`）；adapter 证据写入边界（`manifest.json`/`replay-result-1.json` 受保护、`../` 逃逸拒绝）；Oracle 判定能力门禁（默认拒绝含非 mock adapter；mock 即使启用也拒绝；显式 `allow_oracle_verdict=True`+非 mock 才走未来 Oracle 路径）；worker 意外异常 fail-closed（QUEUED 时直接 `ADAPTER_ERROR`+`failed_from=QUEUED` 不卡死；REPLAYING 时 `ADAPTER_ERROR` 且清理陈旧结果）。7 个 pure 用例在 3.12 也运行，13 个 HTTP 用例在 3.12 显式 skip。
- `tests/test_platform_local_replay_adapter.py`（17 个用例 = 9 pure + 8 HTTP；LT-WO-11B 新增）：LT-WO-07B 稳定哈希规则（20 字段；逐一篡改 20 字段、缺/多字段、坏 JSON、坏/缺冻结 hash；LT-10 live 自存 `b7edd35b…`/v90 `38f1249f…` 与 baseline 均通过）；实际 `runs/lt10_replay_v81_v1`、`runs/lt12_oracle_audit_v81_v1` 只读校验；`LocalReplayAdapter` + fake runner E2E：LT-10 COMPLETED+NOT_EVALUABLE、LT-12 audit EXECUTION_UNRESOLVED+NOT_EVALUABLE、TARGET_VIOLATION 门禁正反、10 类非法 child 结果、子进程失败/超时/缺结果/子目录已存在/profile 预检失败/真实设备门禁、串行调用、合成包推导无硬编码。9 pure 在 3.12 也运行，8 HTTP 在 3.12 显式 skip。
- `tests/test_platform_lt11c.py`（18 个用例 = 11 pure + 7 HTTP；LT-WO-11C 阶段 A 新增）：root/child request 分离绑定（根请求篡改、子请求篡改、记录不一致/缺失、adapter-backed `evidence.request` 指向别处拒绝、无 evidence.request 的 LT-10 兼容、legacy stub 显式兼容、raw child run 无后端记录兼容）；启动 staging 清理（精确命名、foreign/malformed 保留、文件/符号链接/内部符号链接拒绝、记录结果、恢复前清理）；CLI opt-in/health/默认 503/非法组合拒绝/loopback；真实 LT-12B v2 产物经 fake runner 离线摄入（默认拒绝、显式允许、violation 字段/44 证据文件/哈希/root-child 分离绑定、root/child 篡改读侧 fail-closed 与恢复、evidence.request 路径拒绝、入队前根篡改 409）。11 pure 在 3.12 也运行，7 HTTP 在 3.12 显式 skip。
- `tests/test_platform_lt15c_lock_readonly.py`（11 个用例 = 6 pure + 5 HTTP/CLI；LT-WO-15C 新增）：`RunsRootSingleWriterTests`（6 pure）— 第二个可写 `RunService`/API 同 `runs_root` 失败 `RUNS_ROOT_LOCKED` 且 QUEUED/REPLAYING manifest 逐字节不变、staging 未被清理/无 `REPLAY_INTERRUPTED`；只读观察者同 root 共存、不取锁/不清 staging/不恢复/不启 worker、直接写调用 403 `READ_ONLY`；真实重启（关闭旧实例、遗留锁文件/PID 文本不阻塞）后 QUEUED/REPLAYING 恢复为 `INTERRUPTED`（REPLAYING=`INFRA_ERROR`）且 staging 清理正常；独立 `runs_root` 互不可见/互不影响；legacy 陈旧锁文件不阻塞；子进程存活时阻止、异常 kill/正常退出后 OS 自动释放锁。`ReadOnlyObserverHttpAndCliTests`（5 HTTP/CLI）— 第二个可写 app 失败 + 只读观察者 health（`read_only=true`/`auto_recover_replay=false`/`runs_root`）、GET/HEAD 可读、POST/PUT/PATCH/DELETE/OPTIONS 统一 403 `READ_ONLY`、活跃 run 与 staging/manifest 逐字节无副作用；`--read-only --runs-root` 不创建锁文件且不恢复/不清理；独立 `--runs-root` 服务不可见/不影响首 root；`--read-only` 与 local-device/allow-real-device/allow-oracle-verdict 互斥（`run_server` exit 2 `READ_ONLY_OPTIONS_CONFLICT`、`main` exit 2）；第二个可写 CLI 启动 `run_server` 返回 3 + `RUNS_ROOT_LOCKED` 且无端口绑定/无 run 改动。6 pure 在无 FastAPI 解释器也运行，5 HTTP/CLI 自动 skip。
- `tests/test_platform_lt31_mock_removed.py`（5 个用例；LT-31 新增）：CLI reducer 默认 `none` 且 choices 不含 `mock`；服务层省略方法 → `REDUCTION_METHOD_REQUIRED`、显式 `mock` → `INVALID_REDUCTION_ADAPTER` 且均不创建 run 目录；显式测试 stub 注入标记 `legacy_test_stub`；默认 backend health `reduction_mode_default=null`/`reduction_modes_available=[]`；HTTP `mock` 422 / 省略 400；重启后历史 mock run 只读可列出/可读详情，且不能新建 mock run。
- **py3.9 运行时统一**：LT-WO-08B 仅修改 `agentic_replayer/errors.py`（首行加 `from __future__ import annotations`；备份 `agentic_replayer/errors.py.bak_20261217_py39`）；LT-WO-11B 修改 `tests/test_platform_reducer.py` 的“后端模块不触网/不读 provider key”守卫，仅对 `local_replay_adapter.py` 放行 `subprocess`/`os.environ`（仍禁止任何网络/provider 模块与 token；备份 `tests/test_platform_reducer.py.bak_lt11b_pre_20261217_reducer_test`）；并修改 `tests/test_platform_replay_jobs.py` 仅添加旧 11A stub 的显式 `require_device_profile=False` 兼容参数（20 项不变；备份 `tests/test_platform_replay_jobs.py.bak_lt11b_pre_20261217_replay_tests`）。**LT-WO-11C** 修改 `replay_validation.py`/`run_service.py`/`api.py`/`README.md`/`tests/test_platform_replay_jobs.py`（前 5 份备份 `*.bak_lt11c_pre_20261217_*`，见 [LT-WO-11C_STAGE_A_REMEDIATION.md](<LLM-TR/platform/backend/LT-WO-11C_STAGE_A_REMEDIATION.md>)）；新增 `tests/test_platform_lt11c.py` 与整改记录。P0/kea2 23 测试与全量 318 测试现可在 py3.9 通过（仅 4 个条件 skip）；3.12 对照为 318 run OK (skipped=60)。测试数随队友新增测试会变化，重跑以实际输出为准。

## 6. 本地 FastAPI API（LT-WO-08）

### 6.1 运行环境与依赖（实测）

| 项 | 值 |
|---|---|
| 解释器 | `C:\Users\Lenovo\AppData\Local\Programs\Python\Python39\python.exe`（Python 3.9.13） |
| 依赖 | fastapi 0.119.0、pydantic 2.12.0、starlette 0.48.0、uvicorn 0.37.0、httpx 0.28.1（TestClient 用）、anyio 4.11.0 |
| 其他 | 3.9 无 jsonschema/pytest；未联网安装任何包；`graph_builder`/`reducer`/`offline_dry_run` 已实测可在 3.9 导入并运行，产物与 3.12 字节一致（仅 report 中运行路径不同）；`multipart`（python-multipart 兼容包）0.0.20 已安装，用于 `multipart/form-data` |
| 3.12 | 自带 Python 3.12.14 无 FastAPI；用于 graph/reducer/P0/replay-validator/staging-cleanup/root-binding 测试。API 28 + replay 13 + local-adapter 8 + lt11c 7 个 HTTP 用例在该解释器自动 skip（另 4 个条件 skip，共 60） |
| 3.9 统一 | 仅授权修改 `agentic_replayer/errors.py`：首行 `from __future__ import annotations`；改前 645 B / MD5 `b2963c38222eaf8b784e96e78a41240e` / SHA-256 `652ce9f3…1846`，改后 681 B / MD5 `27ba173d696377f0e9a93073366c6619` / SHA-256 `1a39e631…e94f`；备份 `agentic_replayer/errors.py.bak_20261217_py39`。未改 `agentic_replayer/` 其他文件 |

> 兼容修正：`Path.write_text(..., newline=...)` 仅 Python 3.10+ 支持；`graph_builder.py`/`reducer.py` 的写盘辅助已改为 `open(..., newline="\n")`，使 API 能在 3.9 下执行且产物保持 LF/字节不变。`agentic_replayer/errors.py` 加 future import 后 P0/kea2 与全量测试在 3.9 通过（`from __future__ import annotations` 对 3.12 无行为变化）。

### 6.2 启动（仅 127.0.0.1:8000）

```powershell
cd D:\KEA\LLM-TR
# 默认（LT-31 起）：无 replay adapter（POST /replay → 503），无 reducer adapter（POST /api/runs 省略方法 → 400 REDUCTION_METHOD_REQUIRED，fail-closed）
py -3.9 platform\backend\api.py
# 或显式：
& 'C:\Users\Lenovo\AppData\Local\Programs\Python\Python39\python.exe' -X utf8 platform\backend\api.py

# LT-WO-11C 显式生产 opt-in（默认关闭；测试/本阶段不实际启动设备）：
py -3.9 platform\backend\api.py --replay-adapter local-device
py -3.9 platform\backend\api.py --replay-adapter local-device --allow-real-device
py -3.9 platform\backend\api.py --replay-adapter local-device --allow-real-device --allow-oracle-verdict

# LT-31 reducer 显式 opt-in（无默认 reducer；mock 已移除；provider 条目名/凭据/endpoint 不进 health/产物/日志/错误）：
py -3.9 platform\backend\api.py --reduction-adapter real-model --allow-real-reduction \
  --reduction-provider <ENTRY> --reduction-providers-config <PATH-outside-repo> \
  --reduction-config-source providers-file --reduction-model <MODEL>
# 或 K2R（无 LLM）：--reduction-adapter k2r --allow-k2r-reduction；或 --reduction-adapter real-model --allow-real-reduction 后按 run 选择 real-model-raw 消融
```

- 监听地址固定为 **`127.0.0.1:8000`**（`BIND_HOST`/`BIND_PORT` 常量；启动器没有 `--host` 参数，传 `--host 0.0.0.0` 会被 argparse 拒绝；`run_server()` 也不接受自定义 host）。仅 `--port` 可改（默认 8000），地址始终回环。
- 不要使用 `uvicorn --host 0.0.0.0 ...`；本工单唯一支持的启动方式是上面的 `api.py`。
- 实测监听：`Get-NetTCPConnection -LocalPort 8000 -State Listen` → `LocalAddress=127.0.0.1`。
- 启动后：UI `http://127.0.0.1:8000/`（静态托管 `web/dist`）、Swagger `http://127.0.0.1:8000/api/docs`、OpenAPI `/api/openapi.json`。
- **LT-WO-11C 启动选项/门禁**（默认全部关闭，fail-closed）：
  - 默认（无 `--replay-adapter`）：`replay_adapter=None` → `POST /api/runs/{id}/replay` 返回 503 `REPLAY_ADAPTER_NOT_CONFIGURED`；health：`replay_adapter_configured=false`、`device_adapter=false`、`mock_only=true`、`offline_only=true`、`oracle_verdict_capability=false`。
  - `--replay-adapter local-device`：构造 `LocalReplayAdapter(allow_real_device=False)`；replay 已接线但真实设备仍关闭（执行前拒绝 `LOCAL_REPLAY_REAL_DEVICE_NOT_ENABLED`）；health `replay_adapter_configured=true`、`replay_device_adapter_configured=true`、`replay_real_device_enabled=false`、`mock_only=false`、`offline_only=true`。
  - `--allow-real-device`：必须与 `--replay-adapter local-device` 同时给出，否则 `LAUNCH_OPTIONS_INVALID`（exit 2）；开启后 `replay_real_device_enabled=true`、`offline_only=false`；仅构造/health 不会启动设备，真实执行仍只在 replay 入队后发生。**本阶段未做真实设备联调**。
  - `--allow-oracle-verdict`：必须同时 `--replay-adapter local-device` + `--allow-real-device`（否则拒绝）；开启后 `oracle_verdict_capability=true`；`mock_accepts_oracle_verdict` 恒为 `false`；mock/stub 永不接受 Oracle。测试通过注入 fake runner 验证门禁正反；生产 CLI 不提供 mock 选项。
  - 启动时清理 runs root 下孤立 `.replay_staging_*.tmp`（见 §11.3）；结果记录于 `service.staging_cleanup_result` 与 `/api/health` 的 `replay_staging_cleanup`。
  - **LT-31 reducer 选项**（默认 `--reduction-adapter none`，fail-closed；mock 已从平台方法移除）：`--reduction-adapter` 可选 `none`/`real-model`/`k2r`/`real-model-raw`；`real-model` 必须与 `--allow-real-reduction` 成对出现；`--allow-real-reduction` 也要求 `--reduction-adapter real-model` 且 `--read-only` 互斥；K2R 需 `--reduction-adapter k2r --allow-k2r-reduction`。`--reduction-provider`/`--reduction-model`/`--reduction-providers-config`/`--reduction-config-source {auto,providers-file,env}` 仅为命令行选择：provider 条目名、凭据、endpoint 绝不写入 health、`launch_options`、产物、日志或错误消息；health 只暴露布尔门禁、泛化 adapter 信息与模型名。真实 reducer adapter 仅在显式 real-model + allow 路径惰性构造，构造失败即启动失败（不回退 mock）。`MockTargetRoundAdapter` 只允许测试代码直接注入 `RunService`/`create_app`，CLI/默认 `create_app` 均不构造。历史 mock run 保持只读可显示。

### 6.3 端点

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 状态、版本（Python/FastAPI/Pydantic/Starlette/uvicorn）、绑定策略、支持 trace（server sample + 已上传包）、状态机/转移表、replay 能力（`replay_supported`、`replay_adapter_configured`、`replay_adapter` 元数据、`replay_adapter_is_mock`、`replay_device_adapter_configured`、`replay_real_device_enabled`、`replay_real_device_policy`、`replay_device_profile_required`、`replay_root_request_binding`/`_policy`、`replay_staging_cleanup`、`oracle_verdict_capability`/`oracle_verdict_enabled`/`oracle_verdict_policy`、`mock_accepts_oracle_verdict`、reducer 侧 `reduction_adapter_configured`/`reduction_adapter`/`reduction_adapter_is_mock`/`reduction_real_model_enabled`/`reduction_adapter_model`/`allow_real_reduction`/`reduction_adapter_default`、`launch_options`）、offline/mock/real-model 能力标志、`uploads_root`/限制、`web_dist_mounted`。**11C 起 `oracle_verdict_capability` 表示真实可接受能力**（`allow_oracle_verdict=True` **且** 已配置非 mock adapter）；mock/stub 即使传 `allow_oracle_verdict=True` 也为 `false` |
| POST | `/api/packages` | **multipart/form-data**，字段 `file` 为 `.zip`；安全解压+校验+`organize_trace` 缓存；201 + `package_id`/`trace_id`/`sha256`/`bytes`/`validation`/`package`/`links`；`Location`/`X-Package-Id`/`X-Package-Trace-Id`；详见 §8 |
| GET | `/api/packages/{package_id}` | 返回 `uploads/<package_id>/package.json`（含校验结果、文件统计、organized 哈希）；未知/非法 id → 404 `PACKAGE_NOT_FOUND` |
| POST | `/api/runs` | 创建运行并**同步串行**执行 graph builder → 显式选择的 reducer（`real-model`/`real-model-raw`/`k2r`）→ 确定性校验；201 + 运行详情；`Location`/`X-Run-State`/`X-Run-Status` 响应头。支持 `package_id`（`source=uploaded_package`）或省略（固定样本 `source=server_sample`）。**LT-31：`reduction_adapter` 必填**；省略 → 400 `REDUCTION_METHOD_REQUIRED`；`mock` → 422（不创建 run 目录） |
| GET | `/api/runs` | 运行列表（扫描 `runs_root` 中带 `llm-tr-run-manifest-1` 的运行目录；按创建时间倒序）；含 summary/count/states/flags/source/provenance |
| GET | `/api/runs/{run_id}` | 运行详情：状态机历史、图/候选/校验摘要、artifact 列表（含 sha256/bytes/url）、**replay 摘要**（status/execution_status/oracle_status/target_reproduced/verdict/adapter/progress/errors/validation、`root_request_sha256`、`request_binding`（记录值）、`request_binding_current`（读侧当前根/子请求哈希））、`is_replay_result`、`replay_result_path/sha256`、source/package 溯源 |
| GET | `/api/runs/{run_id}/result` | 离线结果（`llm-tr-offline-run-result-1`），并带 replay 摘要；`is_replay_result` 仅在 manifest 指向的 `replay-result-1.json` 存在且通过完整校验时为 true（`result_kind=replay-result`）；flags 从 manifest 读取；`target_reproduced`/`oracle_status` 来自真实 replay-result-1（离线/未完成时为 `null`/`NOT_EVALUABLE`）；含完整 candidate/validation 与图摘要 |
| POST | `/api/runs/{run_id}/replay` | 仅 `state=VALIDATED` 且已配置 replay adapter、运行带冻结 `device_profile_hash`、**根 `request.json` 与记录哈希一致**时可入队；**202** `{accepted,queued,run_id,state:"QUEUED",job_id,adapter,replay,links}`（`replay` 含 `root_request_sha256` / `request_binding`）；重复入队 409 `REPLAY_ALREADY_ACTIVE` / `REPLAY_ALREADY_FINISHED`；未验证 409 `RUN_NOT_VALIDATED`；无 adapter 503 `REPLAY_ADAPTER_NOT_CONFIGURED`；缺 device profile 409 `REPLAY_DEVICE_PROFILE_REQUIRED`；根请求缺失/被篡改/记录非法 409 `REPLAY_ROOT_REQUEST_HASH_MISSING`/`REPLAY_ROOT_REQUEST_HASH_MISMATCH`（LT-WO-11C）；详见 §9/§11 |
| GET | `/api/runs/{run_id}/replay-result` | 完成且 `replay-result-1.json` 通过校验时返回该契约对象；未完成 409 `REPLAY_NOT_COMPLETED`；无有效结果 409 `REPLAY_RESULT_UNAVAILABLE`；结果文件存在但校验失败 409 `REPLAY_RESULT_INVALID`；未知运行 404 |
| GET | `/api/runs/{run_id}/artifacts/{path:path}` | 读取运行目录内任意产物（JSON/TXT 等），`Cache-Control: no-store`；路径越界 400/404 |
| GET | `/api/docs`、`/api/openapi.json` | OpenAPI 文档 |
| GET | `/` 及静态路径 | 只读挂载 `web/dist`（`StaticFiles(html=True)`）；缺失时 `GET /` 返回 503 `WEB_DIST_MISSING`；`/api/*` 不被静态挂载遮蔽；未知 `/api/*` 返回 JSON 404 `API_NOT_FOUND` |

**POST /api/runs 请求体**（最小 JSON；LT-31 起 `reduction_adapter` 必填；`package_id` 使用已上传包，否则使用服务端固定样本；不接受客户端文件路径）：

```json
{"run_id": "pkg-run-001", "package_id": "pkg_6e452bb662ae4264", "trace_id": "wiki_rename102_v2", "reduction_adapter": "real-model", "anchors": ["...optional event ids..."], "note": "optional note"}
```

- `reduction_adapter` 仅允许 `real-model` / `real-model-raw` / `k2r`；省略 → 400 `REDUCTION_METHOD_REQUIRED`；`mock` → 422；其他值 → 422/400 `INVALID_REDUCTION_ADAPTER`；未获对应 opt-in → 400 `REAL_REDUCTION_NOT_AUTHORIZED` / `K2R_REDUCTION_NOT_AUTHORIZED`。任何失败都不创建 run 目录，也不静默回退。
- 历史 mock run 保持只读：`GET /api/runs` 与 `GET /api/runs/{id}` 仍返回 `mock=true` 与 `reduction.effective="mock"`，前端显示为历史 MOCK（非实验方法）。

- `run_id` 可省略（自动生成 `run-<UTC>-<6hex>`）；须匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`；另拒绝尾部 `.` 与 Windows 设备别名（`NUL`、`CON`、`COM1`…及其 `NUL.txt`/`con.tar.gz` 形式）→ 422 `INVALID_RUN_ID`。
- `package_id` 省略 → `source=server_sample`（服务端固定样本）；提供 → `source=uploaded_package`，从 `uploads/<package_id>/extracted` + `organized` 读取；非法格式 → 422 `INVALID_PACKAGE_ID`；不存在 → 404 `PACKAGE_NOT_FOUND`；缓存损坏 → 409 `PACKAGE_CACHE_CORRUPT`。
- `trace_id`：server_sample 时省略取 canonical `wiki_rename102_v2`，其他值 → 400 `TRACE_NOT_SUPPORTED`；uploaded_package 时省略取包 canonical 的 `trace_id`，与包不一致 → 400 `TRACE_ID_MISMATCH`。
- `anchors` 省略时由对应 canonical 第三轮派生（server sample 为 33/36/38）；未知 event id → 422 `ANCHOR_UNKNOWN`。
- 多余字段 / 类型错误 → FastAPI 422；重复 `run_id` → 409 `RUN_ID_EXISTS`（不覆盖已有目录）；非法 `run_id` → 422 `INVALID_RUN_ID`。

### 6.4 状态机与运行目录

- 离线流水线严格推进 **`UPLOADED → NORMALIZED → REDUCED → VALIDATED`**（不跳步/不回退）；LT-WO-11A 起，仅 replay 任务可继续 **`VALIDATED → QUEUED → REPLAYING → VERDICT`**（见 §9）。离线运行不进入 QUEUED/REPLAYING/VERDICT（`reserved_states_entered=false`）；状态机 helper 按 `STATE_TRANSITIONS` 严格校验，拒绝跳步、回退与未知目标。`reserved_states` 字段名保留兼容（等价 `replay_states`）。
- 校验失败（例如测试注入的 mock stub 返回乱序 keep）：状态停在 **`REDUCED`**、`status="validation_failed"`，`state_history` 不含 `VALIDATED`，`result_ready=false`，`manifest.errors[0].stage="validation"`；不会伪造 VALIDATED。
- 流水线异常（测试注入 raising mock stub 覆盖）：记录 `manifest.errors`、`status="error"`；若异常发生在 reducer 阶段，状态停在 `NORMALIZED`、无 candidate/validation，返回 500 `RUN_PIPELINE_ERROR` + `run_id`；已完成阶段的产物与状态保留在磁盘；错误运行仍出现在列表（不隐藏、不计为 VALIDATED）。
- 成功运行目录（`runs/<run_id>/`）恰好包含 8 个文件：
  `request.json`、`manifest.json`、`graph.json`、`graph_build_report.json`、`reducer_prompt.txt`、`reducer_raw_response.txt`、`candidate_keep.json`、`validation.json`。
- `manifest.json`（`llm-tr-run-manifest-1`）：state/status（+`offline_pipeline_status`）、state_history、输入哈希、图摘要、candidate/validation 摘要、artifact 哈希、replay 状态/时间戳/progress/verdict/校验摘要、flags（offline_only/mock/real_model_called/device_started/replay_started/reserved_states_entered）、reserved_states、source/package 溯源（package_id、package_sha256、device_profile_hash、normalized_sha256、source_map_sha256、source_package）。
- **flags 来源（LT-WO-08B/11A）**：`GET /api/runs`、`GET /api/runs/{run_id}`、`GET /api/runs/{run_id}/result` 的 `offline_only`/`mock`/`real_model_called`/`device_started`/`replay_started`/`reserved_states_entered` **全部从 manifest 读取**；旧 manifest 缺字段时按离线默认值（`offline_only=true, mock=true, 其余 false`）兼容。离线运行：`offline_only=true, mock=true, real_model_called=false, device_started=false, replay_started=false, reserved_states_entered=false`。入队 replay 后 `offline_only=false`、`reserved_states_entered=true`；进入 REPLAYING 后 `replay_started=true`；`device_started`/`real_model_called` 来自 adapter 结果 metadata（stub 与 fake runner 恒为 false；仅真实 `LocalReplayAdapter` 执行 `device_replay.py` 时 `device_started=true`，`real_model_called` 恒 false；adapter 错误可经异常 `device_started` 如实传播）。`is_replay_result`（list/detail/result）**仅当 manifest 指向的 `replay-result-1.json` 存在且通过完整校验时为 true**；`result_kind` 相应为 `replay-result` 或 `offline-reduction-only`。
- mock 标记：`candidate_keep.json` `mock_run=true`、`adapter.mock=true`、`note="NOT a real model response..."`；`validation.json` 为确定性 keep 校验（9 项检查），不是回放/Oracle 结论。
- 持久化：所有查询均从磁盘 `manifest.json` 重读；新的 app/service 实例（或浏览器刷新）仍能列出/读取既有运行；`runs/api_smoke_v1/` 为本次 curl 冒烟运行。
- 原子/串行：`POST /api/runs` 在进程内 `threading.Lock` 下串行执行；manifest/JSON 用临时文件 + `replace` 原子写；`run_dir.mkdir(exist_ok=False)` 防止并发覆盖。

### 6.5 路径安全

- `run_id` 仅允许单段安全字符，并拒绝 Windows 设备别名/尾点；`artifacts` 仅接受相对 POSIX 路径：拒绝前导 `/`、`\`、`:`（盘符）、空段、`.`/`..` 段、NUL，并在 `resolve()` 后校验仍位于运行目录内（防符号链接逃逸）；越界 → 400 `INVALID_ARTIFACT_PATH`，不存在 → 404 `ARTIFACT_NOT_FOUND`，未知运行 → 404 `RUN_NOT_FOUND`。（符号链接逃逸为 `resolve()+relative_to` 代码级防护；当前 Windows 权限下无法创建符号链接做真实用例，已用运行目录外 decoy + 编码/反斜杠/盘符路径覆盖。）
- 实测（`curl --path-as-is`）：`../manifest.json`、`..%2Fmanifest.json`、`%2e%2e%2fmanifest.json`、`..%5Cmanifest.json`、`C:%5CWindows%5Cwin.ini` 均返回 400，不泄露运行目录外内容。

### 6.6 curl 冒烟（实际执行摘要）

```powershell
# 建议把 JSON 写入临时文件再 --data-binary "@file"（Windows PowerShell 5.1 会吞掉内联 JSON 的引号）
'{"run_id":"api_smoke_v1","note":"LT-WO-08 curl smoke; offline mock only"}' |
  Set-Content -Encoding ASCII $env:TEMP\create_body.json
curl.exe -s -D headers.txt -H 'Content-Type: application/json' --data-binary "@$env:TEMP\create_body.json" http://127.0.0.1:8000/api/runs
curl.exe -s http://127.0.0.1:8000/api/runs
curl.exe -s http://127.0.0.1:8000/api/runs/api_smoke_v1
curl.exe -s http://127.0.0.1:8000/api/runs/api_smoke_v1/result
curl.exe -s http://127.0.0.1:8000/api/runs/api_smoke_v1/artifacts/graph.json
curl.exe -s http://127.0.0.1:8000/api/runs/api_smoke_v1/artifacts/validation.json
```

冒烟结果（2026-12-17 13:13，当时 `web/dist` 为 13:13 构建快照）：`POST → 201`（`X-Run-State: VALIDATED`，`Location: /api/runs/api_smoke_v1`）；`GET /api/runs → count=1`；`GET /result → is_replay_result=false, replay.status=NOT_STARTED, oracle_status=NOT_EVALUABLE, target_reproduced=null, validation.valid=true, keep=行33–38`（后续补丁在 `/result` 顶层增加 real_model_called/device_started/replay_started/reserved_states_entered 标志与 reserved_states；冒烟产物未变）；`graph.json` 12 节点/17 边/3 自环，sha256 `4121c5f2…db3d` 与 `runs/graph_smoke_v1/graph.json` 一致；`POST` 同 `run_id` 再次提交 → `409 RUN_ID_EXISTS`；`GET /` → 200 `web/dist` 首页；`GET /api/nope` → 404 `API_NOT_FOUND`。
>
> 并发说明：冒烟后乙在 13:19、13:25、13:27:37、14:07:52 并发重建了 `web/dist`（`web/src` 同期更新；**14:07:52 当前构建** index `bdf3ec429015…` / `index-DuNKaaNI.js` / `index-DoA8drdR.css`，与冒烟时 `5b04fee4…` 不同）；LT-WO-08 未修改 `web/`，静态挂载始终读取当前 `web/dist`（`api_module.app` 挂载目录实测为 `D:\KEA\LLM-TR\web\dist`）；测试为避免与重建竞态，对 `web/dist` 做临时快照后再验证只读挂载与资源可达。

### 6.7 未做 / 边界

- LT-WO-08 原不支持 multipart；**LT-WO-08B 已新增 `POST /api/packages`（见 §8）**；上传页由乙接入。不做运行取消/重跑/删除；不做鉴权（仅回环监听）。
- 不调用真实模型、不启动设备、不运行 Replayer/独立 Oracle；LT-WO-11A 提供 replay 编排与 stub 验证入口，真实设备回放由 LT-WO-11B 通过 `replay_adapter` 注入（默认拒绝 `REPLAY_ADAPTER_NOT_CONFIGURED`）。`result` 仅在存在**通过校验的** `replay-result-1.json` 时 `is_replay_result=true`，否则不得当作 replay-result 使用。
- `web/dist` 仅只读挂载；**LT-WO-08 代码未修改 `web/`**，但 `web/dist` 由并发前端工作（乙）在 13:19/13:25/13:27:37/14:07:52 重建，故当前 dist（14:07:52，`bdf3ec42…`）与冒烟时（13:13）快照不同；静态测试使用 dist 临时快照以避免竞态。未做 history 路由 fallback（前端使用 hash 路由）。
- 单进程内存锁串行化创建；多 worker/多进程并发不在本轮范围。pipeline 异常/校验失败分支通过测试专用 mock stub 覆盖（构造器注入，不走 API；生产默认始终是 `MockTargetRoundAdapter`）。
- 已知小边界：错误方法访问已知 API 路径返回 404 `API_NOT_FOUND`（非 405）；无鉴权；符号链接逃逸仅代码级防护；`/api/runs` 只列出带 `llm-tr-run-manifest-1` 的 API 运行（历史 `p0-offline-example-r1` 等不计入）。

## 7. 边界与未做事项

- 不调用真实模型、不联网、不读 provider key；`--adapter real-*` 会以 `ADAPTER_NOT_AUTHORIZED` 拒绝。
- 不启动设备、不做回放、不做独立 Oracle 判定；`validation.json` 只是候选 keep 的确定性校验，不是回放结论。
- `graph.json` 不含墙钟时间戳，重复构建字节一致；`candidate_keep.json` 的 `raw_output_file`/`prompt_file` 为运行目录内相对文件名。
- 后续 D4–D5 的 FastAPI/状态机可复用 `graph_builder.build_from_paths`、`reducer.run_reducer`、`contract_validation.validate_instance`。

## 8. 真实 Trace 包上传闭环（LT-WO-08B）

### 8.1 运行时统一（仅改 `agentic_replayer/errors.py`）

| 项 | 值 |
|---|---|
| 备份 | `agentic_replayer/errors.py.bak_20261217_py39`（645 B，MD5 `b2963c38222eaf8b784e96e78a41240e`，SHA-256 `652ce9f394ed0162139f161cd1f90a80905d938f12d6d4ff3013a6405d1b1846`） |
| 修改前 | 645 B，MD5 `b2963c38222eaf8b784e96e78a41240e`，SHA-256 `652ce9f394ed0162139f161cd1f90a80905d938f12d6d4ff3013a6405d1b1846` |
| 修改后 | 681 B，MD5 `27ba173d696377f0e9a93073366c6619`，SHA-256 `1a39e6316850adfffa5f0bc033dda62bd79879af17478eeb7aededf13078e94f` |
| 改动 | 首行加 `from __future__ import annotations` + 一个空行；其余逐字节不变；`agentic_replayer/` 下其他文件未改 |
| 验证 | py3.9：`tests.test_p0 tests.test_kea2_adapter` → 23 tests OK；全量 discover → **318 run OK (skipped=4)**（19:21 当前快照，含乙 LT-12C 并发测试）。py3.12 对照：P0+kea2 23 OK；全量 → **318 run OK (skipped=60)** |

### 8.2 `POST /api/packages` 上传合同

- 请求：`Content-Type: multipart/form-data`，字段名 **`file`**，值为 `.zip`；`filename` 必填且以 `.zip` 结尾（仅取 basename 记录，不参与落盘路径）；无 `file` 字段 → FastAPI 422。
- 限制（默认 `PackageLimits`，可经 `RunService(package_limits=...)`/`create_app(package_limits=...)` 注入用于测试）：

| 限制 | 默认值 | 说明 |
|---|---:|---|
| 上传 zip 总字节 | **256 MiB**（268,435,456） | 流式读取，超限 → 413 `PACKAGE_TOO_LARGE` |
| 解压后总字节 | **512 MiB**（536,870,912） | 先按声明大小预检，解压时再累计；超限 → 413 `ZIP_EXTRACTED_TOO_LARGE` |
| 条目数 | 5,000 | `ZIP_TOO_MANY_ENTRIES` |
| 单条目解压大小 | 128 MiB | `ZIP_ENTRY_TOO_LARGE`（65 MB 样本 apk 58.3 MB 可过） |
| 压缩比 | 200×（条目 ≥ 1 MiB 时） | `ZIP_SUSPICIOUS_COMPRESSION`（zip bomb 防护） |
| 路径/段长度 | 条目名 ≤1024 / 段 ≤255；**完整解压路径（staging 绝对路径 + 条目）≤240 字符**（Windows MAX_PATH 安全余量） | `ZIP_UNSAFE_PATH`（超完整路径限制在创建文件/目录**之前**拒绝，返回结构化 400，不触发 OS 500；实测 255 字符根文件名与 312+ 字符嵌套路径均 400） |

- 安全解压（全部 fail-closed，先解到 `uploads/.staging/upload-<token>/`，校验+组织成功后再原子改名 `uploads/<package_id>/`；失败清理 staging，不留下 `uploads/<package_id>/`）：
  - 拒绝：绝对路径（前导 `/`）、`..`、`.`/空段、反斜杠（含 zip 中央目录**原始条目名**中的 `\`）、盘符/`:`、NUL/控制字符、Windows 保留名（`NUL`、`CON`、`COM1`…及 `NUL.txt`/`con.tar.gz` 形式）、尾点/尾空格段、符号链接条目（`S_IFLNK`）、非普通文件/目录条目、重复条目（大小写不敏感）、文件被当作父目录的路径冲突、加密条目、不支持的压缩方法。
  - 布局：允许**单层根文件夹**（自动剥离，如 `wrapper/steps.log` → `extracted/steps.log`）或**平铺**（`steps.log` 在根）；混放/其它布局按平铺解压后由必填检查拒绝。
  - 解压后目标路径再做 `resolve()` + `relative_to(extracted_root)` 复核。
- 必填校验（缺失项统一 422，`detail.code` 取首个缺失项的专属码，`detail.details.missing` 列出全部）：

| 必填项 | 缺失/错误码 | 校验内容 |
|---|---|---|
| `steps.log` | `MISSING_STEPS_LOG` / `EMPTY_STEPS_LOG` | 存在且非空；SHA-256 记录 |
| `xml/` 且 ≥1 `.xml` | `MISSING_XML` | 递归计数 `.xml`（大小写不敏感） |
| `app/` 且 ≥1 `.apk` | `MISSING_APK` | 递归计数 `.apk`；记录每个 APK 路径/字节/SHA-256 |
| `device_profile.json` | `MISSING_DEVICE_PROFILE` / `DEVICE_PROFILE_INVALID_JSON` / `DEVICE_PROFILE_SCHEMA_INVALID` / `DEVICE_PROFILE_HASH_MISMATCH` | 按 `contracts/device-profile-1.schema.json` 用内置子集校验器校验；按合同算法复算 `profile_hash`：删去 `profile_hash` 后 `json.dumps(ensure_ascii=False, sort_keys=True, separators=(",",":"))` UTF-8 的 SHA-256；不一致即拒 |
| `canonical.json` | `MISSING_CANONICAL` / `CANONICAL_INVALID_JSON` / `CANONICAL_FIELD_MISSING` / `CANONICAL_TRACE_ID_INVALID` | 至少含 `trace_id`（匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`）、`package`（非空对象）、`oracle_boundary`（非空对象）、`qualification_rule`（非空字符串；**接受顶层或 `preconditions_and_reset.qualification_rule`**，记录 `qualification_rule_source`） |
| `vc/violation_checks.py` | `MISSING_VC_VIOLATION_CHECKS` / `EMPTY_VC_VIOLATION_CHECKS` | 存在且非空；只读字节记录 SHA-256，**永不 import/exec**（测试用首行 `raise SystemExit(...)` 证明未执行） |
| 轨迹可组织 | `TRACE_ORGANIZATION_FAILED` / `TRACE_ORGANIZATION_INCONSISTENT` | 调用 `agentic_replayer.kea2_adapter.organize_trace(extracted, trace_id, organized)`；失败 422；报告与落盘 `normalized.jsonl`/`source_map.jsonl` 哈希必须一致 |

- `package_id`：`pkg_<上传 zip 的 sha256 前 16 hex>`（内容可重复识别；完整 sha256 存于 `package.json` 与运行溯源）。相同 zip 再次上传 → **409 `PACKAGE_EXISTS`**（不覆盖包/运行）；同前缀不同内容（极低概率）→ 409 `PACKAGE_ID_COLLISION`；现有 `uploads/<id>/` 永不覆盖。
- 落盘结构：

```
uploads/<package_id>/
  source.zip                       # 上传原字节（sha256/bytes 记录；65 MB 样本约 65 MB）
  extracted/                       # 平铺或剥根后的包内容（steps.log、xml/、app/、device_profile.json、canonical.json、vc/…）
  organized/
    normalized.jsonl               # organize_trace 产物（SHA-256 记录）
    source_map.jsonl               # organize_trace 产物（SHA-256 记录）
    organization_report.json
    source.steps.log
  package.json                     # schema=llm-tr-package-1
```

- `package.json` 主要字段：`schema`、`package_id`、`trace_id`、`source_filename`、`sha256`、`bytes`、`created_at`、`layout`、`validation`（`valid/status/checks[7]/errors/trace_id/device_profile_hash/canonical_sha256/qualification_rule(_source)/vc_violation_checks_sha256/vc_violation_checks_executed=false/normalized_sha256/source_map_sha256/organization_report_sha256/events/event_types/xml_captures/p0_compile/lossless_checks_passed/zip`）、`files`（`extracted` 统计、`steps_log`、`xml`、`app`（含 APK sha256）、`device_profile`、`canonical`、`vc_violation_checks`、`zip`）、`organized`、`source_zip`、`notes`。
- 响应（201，`Location: /api/packages/<id>`、`X-Package-Id`、`X-Package-Trace-Id`）：`package_id`、`trace_id`、`sha256`、`bytes`、`source_filename`、`created_at`、`validation`（摘要+完整检查）、`package`（完整 package.json）、`links`（`self`/`runs`/`upload`）。
- `GET /api/packages/{package_id}`：返回 `package.json`；非法/未知 → 404 `PACKAGE_NOT_FOUND`。
- 错误状态：400 = zip 格式/路径/文件名类（含 `ZIP_UNSAFE_PATH`、`ZIP_EXTRACTION_FAILED`、`ZIP_INTEGRITY_ERROR`）；413 = 大小/条目/压缩比限制；409 = 重复/冲突/缓存损坏；422 = 必填项/内容校验/组织失败；404 = 包不存在；500 = 存储/合同加载异常（如 `PACKAGE_STORAGE_ERROR`，已结构化 JSON 而非裸 500 文本）。
- 压缩流损坏：坏 deflate/lzma 流（`zlib.error`/`lzma.LZMAError`）、CRC 错、尺寸不符均映射为 **400 `ZIP_INTEGRITY_ERROR`**（不裸 500）；提取写入/创建文件的 OS 错误 → 400 `ZIP_EXTRACTION_FAILED`；外层存储 OS 错误 → JSON 500 `PACKAGE_STORAGE_ERROR`；staging 始终清理。
- 前端（乙）接入要点：`uni.uploadFile`/`fetch` 以 `FormData` 字段 `file` 提交 zip；展示 `validation.checks` 与 `detail.code`；成功后将 `package_id` 传给 `POST /api/runs`；遇到 409 `PACKAGE_EXISTS` 可用 `details.existing_url` 直接 `GET` 既有包；不要执行 `vc/violation_checks.py`；65 MB 包上传+校验实测约 2.2 s（本机）。

### 8.3 `package_id` 运行与真实包冒烟

- `POST /api/runs` 带 `package_id`：从 `uploads/<package_id>/extracted` + `organized` 读取；`organize_trace` 已在**上传时**生成并缓存；运行前复核 `normalized.jsonl`、`source_map.jsonl`、`canonical.json`、`device_profile.json`、`steps.log` 的哈希（与 package.json 不一致 → 409 `PACKAGE_CACHE_CORRUPT`），其余解压文件（XML/APK/vc 等）不在运行前重算（XML 由 graph builder 读取并影响 graph hash；package.json 本身视为可信缓存索引）；`graph_builder.build_from_paths(..., source_package=extracted)` 显式传解压目录（不使用 canonical 中旧 `package.directory`）；`reducer.run_reducer(..., normalized_path=organized/normalized.jsonl, canonical_path=extracted/canonical.json)`；状态机仍只到 `VALIDATED`，不进入保留状态。
- 溯源字段：`request.json` 顶层记录 `source`（`uploaded_package` 或 `server_sample`）、`package_id`、`package_sha256`、`device_profile_hash`、`normalized_sha256`、`source_map_sha256`，`source_package` 位于 `request.json.server_resolved.source_package`；`manifest.json`、detail、result、list 顶层记录上述全部（含 `source_package`）；manifest 另有 `package` 块（含 `organized_dir`/`extracted_dir`）与 `inputs`（graph builder 记录，含 steps 哈希匹配）。旧运行（无这些字段）回退 `source=server_sample`、`package_id=null`。
- 实包冒烟（2026-12-17 14:00，源包只读；在临时目录复制源包 240 文件 89,136,274 B，附加 `canonical.json`（experiments 原样）、`device_profile.json`（`platform/device/profiles/wiki_rename102_v2_device_profile_v1.json` 原样）、`vc/violation_checks.py`（首行 `raise SystemExit(...)` 的测试夹具）后打包 243 文件；**源包 0 修改**，哈希复核一致）：

| 项 | 值 |
|---|---|
| 上传 zip | 64,984,254 B，sha256 `6e452bb662ae4264be49efd9ec8aa36d9435686b954095229a147369c59e62dd`；`POST /api/packages` → **201**（2.18 s），`package_id=pkg_6e452bb662ae4264`，`trace_id=wiki_rename102_v2` |
| 上传 validation | 7/7 PASS；events=70（Monkey 50 / ScriptInfo 6 / Script 14）；normalized `21bf1d6d…f8390`、source_map `6964e226…a25a1`（与 `experiments/.../organized` 一致）；profile_hash `1b1411be…8402`；vc sha `3be3cf67…fc8c`、未执行；`p0_compile=UNSUPPORTED_ACTION scroll_left_right`（如预期）；extracted 243 文件 / 7 目录 / 89,144,328 B；APK sha `fa74af46…d9e1`；layout flat |
| 运行 | `{"run_id":"run_upload_smoke_v1","package_id":"pkg_6e452bb662ae4264","note":"LT-WO-08B real-package upload smoke"}` → **201**（0.20 s），`state=VALIDATED`，`status=ok`，history 4 段，`reserved_states_entered=false` |
| 运行图 | `graph.json` sha256 **`4121c5f2518b34fab71a60761ecea0231f89a0c8e901ae7fd01c9ed3e520db3d`**（= `runs/graph_smoke_v1/graph.json`，逐字节一致）；12 节点/17 边/3 自环；coverage 56/14/0（动作 50/14/0）；13/13 业务断言；`source_package` 实际值为绝对路径 `D:\KEA\LLM-TR\uploads\pkg_6e452bb662ae4264\extracted`（非 canonical 旧路径） |
| 运行产物（`runs/run_upload_smoke_v1/`，恰好 8 文件） | `graph.json` `4121c5f2…db3d`；`candidate_keep.json` `e613d66b…281c`；`validation.json` `74a65a26…2f4b`；`reducer_prompt.txt` `fb9718c6…b69c`；`reducer_raw_response.txt` `1797a001…5f80`（以上 5 项与 graph_smoke **逐字节一致**）；`graph_build_report.json` 115,503 B `9f2b82b4…44e3`（仅路径/溯源不同）；`manifest.json` 10,858 B `93a0e904…110b`；`request.json` 1,682 B `4d71d33a…a84b` |
| 溯源 | manifest/request 均记录 `source=uploaded_package`、`package_id`、`package_sha256=6e452bb6…62dd`、`device_profile_hash=1b1411be…8402`、`normalized_sha256=21bf1d6d…f8390`、`source_map_sha256=6964e226…a25a1`；`source_package=D:\KEA\LLM-TR\uploads\pkg_6e452bb662ae4264\extracted`；report inputs steps sha 匹配 `7bc19caf…6e2a` |
| 重复上传 | 同 zip 再 `POST /api/packages` → **409 `PACKAGE_EXISTS`**（`existing_url=/api/packages/pkg_6e452bb662ae4264`），不覆盖 |
| 列表/结果 | `/api/runs`：`run_upload_smoke_v1`（VALIDATED, uploaded_package）、`api_smoke_v1`（VALIDATED, server_sample）；`/result`：`is_replay_result=false`、`result_kind=offline-reduction-only`、flags 全为离线 mock、`replay NOT_STARTED/NOT_EVALUABLE/null` |
| 既有内容 | `runs/api_smoke_v1`、`runs/graph_smoke_v1`、`runs/device_smoke_v1`、`runs/p0-offline-example-r1` 哈希/内容未变；源包 240 文件/89,136,274 B 未变；**LT-WO-08B 未修改** `experiments/`、`contracts/`、`platform/device/`、`web/`（`platform/device` 与 `web/` 由队友并发修改：platform/device 13:34、web 13:58–14:07） |
| 联合验收旁证（乙，非本工单产物） | 乙用平台包 `packages/wiki_rename102_v2_platform_package.zip`（64,999,523 B，sha `cfde57d5…`）经本 API 完成 M3 真实上传：`uploads/pkg_cfde57d5823e9a96` + `runs/m3_upload_ui_v1`（VALIDATED，`source=uploaded_package`，8 文件，graph `4121c5f2…`，keep 6，validation true；note “LT-WO-09B M3 formal real-zip upload E2E”）；证明上传合同与前端上传页对接可用 |

### 8.4 LT-WO-08B 边界与未决

- 上传校验比最小必填清单更严：必须能通过 `organize_trace`（即 steps.log/XML/screenshots 结构有效）才会入库；`p0_compile` 失败（如本样本 `scroll_left_right`）**不阻止**上传/运行，记录在 validation。
- `canonical.json` 只校验必需字段存在/类型/trace_id 格式；不校验完整 canonical 语义；`device_profile.json` 仅按合同 schema+hash 校验，不做设备实测一致性；APK 只统计/哈希，不验签/版本；`vc/violation_checks.py` 仅哈希、不执行、不解析。
- zip 原始条目名检查（反斜杠）会把整个 zip 读入内存做中央目录扫描；65 MB 实测无问题；超大包受 256 MiB 上传上限约束。
- multipart 由 FastAPI 先落临时文件再进入 256 MiB 流式限制；不防超大请求体占用磁盘/时间（本地回环场景）；未加总请求超时。
- `uploads/` 保留 `source.zip` + `extracted/`（约 2× 包体积）；不提供删除/GC/列表端点（仅 GET 单包 + 运行与 health）；重传相同包 409，需人工清理或换包。
- `package_id` 取 16 hex 前缀；碰撞时 409 `PACKAGE_ID_COLLISION`，不覆盖。
- `validation.gui_actions` 当前为 null（organize_report 未提供该汇总；以 `event_types`/`events` 为准）。
- 前端上传页（`web/`）由乙接入；本工单未修改 `web/`；`web/dist` 当前为乙 14:07:52 构建（`bdf3ec42…`），仍可能继续重建，`health.web_dist_mounted` 在重建瞬间可能短暂为 false（挂载本身在启动时建立；静态测试使用 dist 快照）。
- 仍不调用真实模型、不启动设备、不做回放/Oracle；`QUEUED/REPLAYING/VERDICT` 未进入；`/result` 非 `replay-result-1`。
- 测试计数为 19:21 快照（API 37、replay 20、local-adapter 17、lt11c 18、平台/API/replay/local-adapter 131、加 lt11c 149、全量 318；3.12 skip 60、3.9 skip 4；含乙 LT-12C 并发测试）；乙继续加测试/更新上传页时会变化，重跑以实际输出为准。

## 9. LT-WO-11A 回放任务编排（D6–D7 前半）

> 本轮**不启动 AVD、不运行 Replayer、不调用真实模型/独立 Oracle**。服务默认**没有** replay adapter；只有测试专用 `StubReplayAdapter` 被用来验证编排/状态机/校验/恢复。`platform/device` 未被导入；`replay_adapter.py`/`replay_validation.py` 不 import 任何 `agentic_replayer` 或 `platform.device` 模块。

### 9.1 状态机与入队规则

```
UPLOADED → NORMALIZED → REDUCED → VALIDATED → QUEUED → REPLAYING → VERDICT
(初始) → UPLOADED；VERDICT 为终态；无其它边；离线流水线不会进入 QUEUED/REPLAYING/VERDICT
```
- `STATE_TRANSITIONS` 严格校验；跳步/回退/未知目标 → `INVALID_STATE_TRANSITION`。所有状态变化写入 `state_history`（含 `at`/`detail`，replay 步骤附 `job_id`/`execution_status`/`oracle_status`/`target_reproduced`）并落盘 `manifest.json`。
- `POST /api/runs/{run_id}/replay`（**202**）：
  - 仅 `state=VALIDATED`；否则 409 `RUN_NOT_VALIDATED`（details 给当前状态）。
  - 默认未配置 adapter → **503 `REPLAY_ADAPTER_NOT_CONFIGURED`**（不改状态、不启动 worker、不触碰设备）。
  - 运行必须带冻结 `device_profile_hash`（上传包运行）；server-sample 运行无 profile → 409 `REPLAY_DEVICE_PROFILE_REQUIRED`。
  - `QUEUED`/`REPLAYING` 重复入队 → 409 `REPLAY_ALREADY_ACTIVE`；`VERDICT` 后再次入队 → 409 `REPLAY_ALREADY_FINISHED`（不做自动重跑，需新建 run）。
  - 成功响应：`{accepted:true, queued:true, run_id, state:"QUEUED", job_id, adapter:{name,kind,is_mock,version}, replay:<QUEUED block>, links}`；响应头 `Location: /api/runs/{id}/replay-result`、`X-Run-State: QUEUED`。
  - 入队即写：`state=QUEUED`、`offline_only=false`、`reserved_states_entered=true`、`replay_started=false`、`offline_pipeline_status=原 status("ok")`、`status="replay_queued"`、`replay.status=QUEUED`、`job_id`、`attempt=1`、`queued_at`、`progress`。
- worker 启动：`QUEUED → REPLAYING`（`replay_started=true`、`status="replay_running"`、`started_at`、`progress={"stage":"starting"}`）；adapter 执行期间可通过 `progress_callback` 落盘进度（`replay.progress`）。
- 终态 `VERDICT`：见 §9.5；只有写盘完成/被拒绝后才进入。

### 9.2 单进程串行后台 worker、并发与重启恢复

- 每个 `RunService` 持有 1 个 daemon worker 线程 + FIFO `queue.Queue`，**同一时刻最多执行 1 个 replay 作业**；第二个 run 在其间保持 `QUEUED`，等第一个结束后才开始（测试断言 `max_active=1` 与 `start A → end A → start B → end B` 顺序）。
- 进度/状态全部落盘（`manifest.replay.progress/status/timestamps`）；`GET` 轮询即可读取。读写并发健壮性：manifest/evidence/replay-result 采用临时文件 + 重试式原子 `replace`（规避 Windows 读并发 sharing violation）；artifact 列表跳过 `*.tmp` 并对替换竞态容错。
- 重启恢复（`RunService.__init__` 自动执行，`auto_recover_replay=True`）：扫描 `runs/` 中本 schema 的运行；对停留在 `QUEUED`/`REPLAYING` 的任务 **fail-closed**：
  - `state` 追加 `VERDICT`（history 记录 `recovered_from`；`QUEUED` 崩溃直接记 `VERDICT`，不伪造 `REPLAYING`；`REPLAYING` 崩溃保留已有 history 再追加）；
  - `replay.status=INTERRUPTED`、`verdict.kind=interrupted`、`replay_result_path=null`、`errors=[{code:"REPLAY_INTERRUPTED",...}]`、`finished_at`；
  - `QUEUED` 崩溃：`replay_started=false`、`execution_status=null`；`REPLAYING` 崩溃：`replay_started=true`、`execution_status="INFRA_ERROR"`；两者 `oracle_status=NOT_EVALUABLE`、`target_reproduced=null`；
  - 不写 `replay-result-1.json`；`is_replay_result=false`；`GET replay-result` → 409 `REPLAY_RESULT_UNAVAILABLE`；重复入队 → 409 `REPLAY_ALREADY_FINISHED`；
  - 若崩溃窗口里已存在孤立 `replay-result-1.json`，不删除证据文件但在 manifest 标记 `replay.orphan_result_file=true` 且 `replay_result_path=null`，永不当作成功；**该原始文件仍留在 run 目录并会出现在 `artifacts` 列表与 `/artifacts/replay-result-1.json`（供审计，200 返回原始字节）**，但 `is_replay_result=false`、`GET /replay-result` 返回 409 `REPLAY_RESULT_UNAVAILABLE`，不把孤立文件当作 replay 结果暴露（README 明确此点，避免“完全不可读取”的误解）；
  - 若旧 worker 随后才完成（真实崩溃模拟）：写终态前再次校验 `state=REPLAYING` 且 `job_id` 匹配；不匹配则**丢弃陈旧结果**（不写 replay-result、不覆盖恢复状态）。
  - 恢复不触碰离线运行与 teammate 的非本 schema 运行（如乙的 `lt10_replay_v81_v1` schema 为 `llm-tr-replay-evidence-manifest-1`，跳过）。
- **意外 worker 异常 fail-closed**：`_replay_worker_loop` 捕获 `_run_replay_job` 的未预期异常并调用 `_record_replay_worker_error`：
  - 若已进入 `REPLAYING`：`QUEUED→REPLAYING→VERDICT` 后记 `replay.status=ADAPTER_ERROR`、`replay_started=true`、`execution_status=null`、`oracle=NOT_EVALUABLE`、`target=null`、`status=replay_adapter_error`，清理任何陈旧 `replay-result-1.json`，错误码 `REPLAY_ADAPTER_ERROR`（`failed_from=REPLAYING`）。
  - 若异常发生在 `QUEUED`（worker 已出队但尚未进入 `REPLAYING`）：直接 fail-closed 进入 `VERDICT`，history 追加 `failed_from=QUEUED`（不伪造 `REPLAYING`，`replay_started=false`），同样 `ADAPTER_ERROR`/`status=replay_adapter_error`/无 replay-result；任务不会卡在 `QUEUED`。测试覆盖两种情况。

### 9.3 Adapter 边界（LT-WO-11B 接入点）

`platform/backend/replay_adapter.py`（不含真实实现）：

```python
class ReplayAdapter(Protocol):
    name: str; kind: str; is_mock: bool
    def replay(self, request: ReplayRequest) -> ReplayAdapterResult: ...

@dataclass
class ReplayAdapterResult:
    result: Mapping[str, Any]                       # 待校验的 replay-result-1
    evidence_files: Mapping[str, bytes | str] = {}  # 相对 run_dir 的路径 → 内容；worker 写入
    metadata: Mapping[str, Any] = {}                # device_started / real_model_called / progress
```

- `ReplayRequest` 提供：`run_id`、`trace_id`、`run_dir`、`manifest` 快照、`graph_path`、`normalized_path`、`source_map_path`、`candidate_keep_path`、`source_package`、`extracted_package_dir`、`device_profile_path`、`device_profile_hash`、`package_id`、`package_sha256`、`source_trace_sha256`、`normalized_trace_sha256`、`request_sha256`、`candidate_event_ids`、`progress_callback`。adapter 可只读输入、写自己的证据到 `run_dir`，或通过 `evidence_files` 返回（worker 写入；受保护运行产物与 `replay-result-1.json` 不可覆盖）。
- **注入点**：`RunService(..., replay_adapter=adapter)` 或 `create_app(..., replay_adapter=adapter)`；**LT-WO-11C 起生产启动通过 `api.py` CLI 显式 opt-in**：默认无 adapter（503）；`--replay-adapter local-device` 构造 `LocalReplayAdapter`；真实执行还需 `--allow-real-device`；Oracle 还需 `--allow-oracle-verdict`（见 §6.2/§11.4）。测试仍可直接注入 `create_app(replay_adapter=..., allow_oracle_verdict=...)`；模块级 `api.app` 为惰性默认可写代理（LT-WO-15C；`uvicorn api:app` 首次访问/ASGI 调用时才创建默认无 adapter app、取得默认 `runs/` 写锁并执行清理/恢复；导入 `api` 不产生锁/清理/恢复副作用）。`LocalReplayAdapter`（LT-WO-11B，见 §10）真实执行默认 `allow_real_device=False`；本阶段不启动真实设备。`replay_adapter.is_mock=False` 表示真实适配器，可从 `metadata` 如实报告 `device_started`/`real_model_called`。**Oracle 判定能力门禁**：默认 `allow_oracle_verdict=False`；只有显式构造 `RunService(..., allow_oracle_verdict=True)` / `create_app(..., allow_oracle_verdict=True)` 且 adapter 为 `is_mock=False`（CLI：local-device + allow-real-device + allow-oracle-verdict）才允许 Oracle 结论；`is_mock=True` 的 mock/stub 即使启用能力也永远被拒绝。入队时把 `oracle_verdict_allowed` 写入 manifest 与 enqueue 响应；**11C 起 `/api/health` 的 `oracle_verdict_capability`/`oracle_verdict_enabled` 为真实可接受能力 = `allow_oracle_verdict and 非 mock adapter`**（mock/stub + allow=True → false；`oracle_verdict_policy` 明确说明），另暴露 `mock_accepts_oracle_verdict=false`、`replay_real_device_enabled`、`launch_options` 等（§11.4）。LT-WO-11B 的 `LocalReplayAdapter` 测试与 LT-WO-11C 的 CLI/真实 LT-12B v2 离线摄入验证了门禁正反路径；真实设备+真实 Oracle 联调仍在 LT-WO-11C 后续阶段单独授权。
- 测试专用 `StubReplayAdapter` 位于 [tests/test_platform_replay_jobs.py](<LLM-TR/tests/test_platform_replay_jobs.py>)：只做模拟与证据生成，不启动设备/Replayer/模型；`metadata.device_started=false`、`real_model_called=false`；`mode` 支持 completed / invalid_trace / execution_unresolved / infra_error / device_mismatch / precondition_missing，以及 `mutate` 注入非法结果、`block_event` 测并发、`fail` 测 adapter 异常。

### 9.4 `replay-result-1` 校验（契约 + 业务不变量）

`replay_validation.validate_replay_result(...)` 使用冻结的 `contracts/replay-result-1.schema.json` + 现有 `contract_validation`（**未改 contracts**），并追加本地业务规则（fail-closed）：

| 检查 | 规则 / 错误码 |
|---|---|
| schema | `REPLAY_SCHEMA_INVALID`（附 path/keyword）；`schema_version=replay-result-1`、必填字段、枚举、类型、路径 pattern、hash 格式等 |
| 旧布尔判定 | 出现 `bug_reproduced` → `REPLAY_LEGACY_BUG_REPRODUCED_FORBIDDEN`（同时 schema `additionalProperties` 拒绝）；旧 `ar-result-1` 不兼容 |
| 身份 | `result.run_id == run_id` → `REPLAY_RUN_ID_MISMATCH` |
| 执行/Oracle/目标不变量 | 非 `COMPLETED` 必须 `oracle=NOT_EVALUABLE` 且 `target=null`；`COMPLETED` 必须 `unresolved_events=[]`；`target=true ⇔ oracle=TARGET_VIOLATION`、`false ⇔ NOT_REPRODUCED`、`null` 其他；`TARGET_VIOLATION` 需 `violation_details` 非空且 `execution=COMPLETED`；`NOT_REPRODUCED`/`NOT_EVALUABLE` 需 `violation_details=[]`；`oracle=PRECONDITION_MISSING` 需 `COMPLETED`+`target=null` → `REPLAY_INVARIANT_VIOLATION`（附 problem） |
| 独立 Oracle 边界 | 默认 `allow_oracle_verdict=False`（LT-WO-11A 对所有 adapter，含 `is_mock=False`）只能 `oracle_status=NOT_EVALUABLE`、`target_reproduced=null` → `REPLAY_ORACLE_FORBIDDEN_FOR_STUB` / `REPLAY_STUB_TARGET_MUST_BE_NULL`；仅当服务显式 `allow_oracle_verdict=True` **且** adapter `is_mock=False` 才允许 Oracle 结论；mock/stub 永远被拒绝（即使服务启用能力） |
| evidence 路径 | `evidence.run_dir` 必须解析为当前 `run_dir`（绝对路径 / `runs/<id>` / `<id>` 等）→ `REPLAY_EVIDENCE_RUN_DIR_MISMATCH`；所有相对路径必须安全且 `resolve()` 后仍在 run_dir 内（防 `..`/绝对/反斜杠/盘符/符号链接逃逸）→ `REPLAY_EVIDENCE_OUTSIDE_RUN`；必填文件 `manifest/events/oracle_result/replay_log` 与本地要求的 `candidate_trace` 必须存在 → `REPLAY_EVIDENCE_MISSING` / `REPLAY_CANDIDATE_TRACE_REQUIRED`；可选 `request/device_profile/reset_xml/xml_dir/screenshots_dir` 若给出须存在；`evidence.files[]` 每项须存在且 SHA-256 一致 → `REPLAY_EVIDENCE_FILE_HASH_MISMATCH`；`violation_details[].evidence_path` 须存在且在内 |
| **请求绑定（LT-WO-11C）** | **根请求与设备子请求分开绑定**：① 根 `request.json`：`manifest.request.sha256`（run 创建时记录）+ `manifest.replay.root_request_sha256`（入队时重新记录）与真实 `run_dir/request.json` 比对；缺失记录（adapter-backed）→ `REPLAY_ROOT_REQUEST_HASH_MISSING`；篡改/缺失/记录非法/两份记录不一致/`request.json` 为 symlink → `REPLAY_ROOT_REQUEST_HASH_MISMATCH`；② 子请求：adapter-backed 结果 `evidence.request` **必须**为 `replay/request.json`（设备子请求副本），否则 `REPLAY_EVIDENCE_REQUEST_PATH_INVALID`；其完整性由 `hashes.request_sha256` 单独校验（子请求被改 → `REPLAY_INPUT_HASH_MISMATCH`）；③ 旧 11A stub（mock adapter）`evidence.request` 仅可为 `request.json` 或省略，仍绑定根请求；raw 乙 child run（无后端 request 记录）跳过根绑定（显式兼容）；④ manifest 记录 `replay.request_binding`（root/child 哈希、evidence.request、`bindings_separate`、`root_request_matches_record`），读侧附 `request_binding_current` |
| 哈希 | `candidate_trace_sha256` 必须等于 `evidence.candidate_trace` 实际字节 → `REPLAY_CANDIDATE_TRACE_HASH_MISMATCH`；`device_profile_hash` 必须等于运行冻结的 `device_profile_hash`；**LT-WO-11B 起** `evidence.device_profile` 按 LT-WO-07B **稳定字段哈希**（忽略 `captured_at`/`notes`/`profile_hash`，20 稳定字段 canonical SHA-256）与冻结值比较 → 任何稳定字段差异/缺冻结/格式错 `REPLAY_DEVICE_PROFILE_HASH_MISMATCH`/`MISSING`；live 自存 `profile_hash`（如 `b7edd35b…`/`38f1249f…`）与冻结值不同不误拒（记录 warning `REPLAY_DEVICE_PROFILE_OWN_HASH_IGNORED`）；baseline/live 均可；可选 `source_trace_sha256`/`normalized_trace_sha256`/`request_sha256` 若给出须与真实输入一致（**LT-WO-11C 起** `request_sha256` 对 `evidence.request` 指向文件校验——adapter-backed 即 `replay/request.json` 子请求，legacy stub/raw 即 `request.json`；根请求另由 `REPLAY_ROOT_REQUEST_*` 独立绑定；source/normalized 期望支持 `manifest.source_hashes.*` 回退）→ `REPLAY_INPUT_HASH_MISMATCH`；格式错误 → `REPLAY_HASH_FORMAT_INVALID`；`manifest_sha256` 不强制（manifest 会随 replay 重写，仅 warning）；`app_apk/reset_preset/vc` 可选哈希仅校验格式；**LT-WO-11B task-21 起** `evidence.files[].bytes` 若给出须等于实际字节数 → `REPLAY_EVIDENCE_FILE_SIZE_MISMATCH`（仅哈希正确但 bytes 不符同样拒绝；adapter 对声明不符的值保留不洗白） |
| 计数一致性（可选 P0 计数器） | 若 `input_event_count`/`actual_action_count`/`skipped_events`/`unresolved_events` 均给出：`input_event_count == actual + skipped + unresolved`；`COMPLETED` 要求 `actual_action_count == input_action_count`、`unauthorized_extra_actions=0`；非完成时 `actual <= input` → `REPLAY_INVARIANT_VIOLATION` |
| 本地额外要求（比契约更严） | `evidence.candidate_trace` **必须**给出（否则 `candidate_trace_sha256` 无法对真实字节验证，`REPLAY_CANDIDATE_TRACE_REQUIRED`）；evidence 必填文件必须实际存在；`evidence.run_dir` 必须指向本运行；**`evidence.device_profile` 必须给出（live 或 baseline），否则 `REPLAY_DEVICE_PROFILE_REQUIRED`**（即使 `hashes.device_profile_hash` 等于冻结值、或删掉 files 项也不放过；任意 `replay/` 前缀 evidence 亦自动触发）。`validate_replay_result(require_device_profile=None)` 自动规则：显式 True → 必须；显式 False → 仅旧 stub 兼容；默认 None → 读 manifest 记录值（有则按记录），否则仅旧 11A stub manifest（`replay.adapter.is_mock=true` 且未记录 flag）豁免，device 运行/最小 fixture/直接调用一律要求。`run_service` 显式传 `manifest.replay.require_device_profile`（`LocalReplayAdapter` 入队写 true；旧/11A stub 运行写 false）；11A 纯测试显式 `require_device_profile=False`；`evidence.files[].bytes` 若给出须等于实际大小；这些约束已写入 README，LT-11B 真实 adapter 必须满足 |
| 结果 | `{valid, status, errors[], warnings[], checks[7], evidence_checked[], contract:{schema,schema_version,schema_sha256}}`（LT-WO-11C 新增 `request_binding` check；其余为 schema/identity/execution_oracle_target/evidence/hashes/counts）；读侧（list/detail/result/replay-result）复验同一规则 |

- 校验/写盘失败（schema、越界 evidence、坏 hash、请求绑定失败、不变量冲突、旧布尔、未启用 Oracle 却声称 Oracle、adapter 异常、计数冲突、证据写入受保护/越界路径）→ `replay.status=INVALID_RESULT`（或 adapter 异常 `ADAPTER_ERROR`）、**不写** `replay-result-1.json`、`is_replay_result=false`、`GET replay-result` 409 `REPLAY_RESULT_UNAVAILABLE`（无有效结果文件）、`manifest.errors` 记录 `REPLAY_RESULT_INVALID` 与完整错误；即使进入终态 `VERDICT` 也明确是失败终态（`verdict.kind=invalid_result/adapter_error`），不是成功。
- 读侧防篡改：`_replay_view` 每次从磁盘读 `replay-result-1.json` 并以同一校验器复验（含根/子请求绑定）；若结果/证据/根 `request.json`/`replay/request.json` 被篡改 → `is_replay_result=false`、`replay.status=INVALID_RESULT`、`verdict.kind=invalid_result`、`replay.result_errors` 给出具体错误码（如 `REPLAY_ROOT_REQUEST_HASH_MISMATCH`、`REPLAY_INPUT_HASH_MISMATCH`、`REPLAY_EVIDENCE_FILE_HASH_MISMATCH`）、`GET replay-result` → 409 `REPLAY_RESULT_INVALID`（manifest 仍指向存在的根结果文件）；恢复被改文件后读侧重新校验通过（不重写 manifest）；根结果文件丢失 → 409 `REPLAY_RESULT_UNAVAILABLE`。`GET replay-result` 的 409 语义：worker 直接拒绝/无根结果 → `REPLAY_RESULT_UNAVAILABLE`；根结果文件存在但复验失败 → `REPLAY_RESULT_INVALID`。

### 9.5 终态语义、flags 与 `is_replay_result`

| 场景 | `state` | `replay.status` | `execution_status` | `oracle_status` | `target_reproduced` | `verdict.kind` | `is_replay_result` | replay-result-1.json |
|---|---|---|---|---|---|---|---|---|
| 离线未入队 | VALIDATED | NOT_STARTED | null | NOT_EVALUABLE | null | null | false | 无 |
| 排队/执行中 | QUEUED/REPLAYING | QUEUED/REPLAYING | null | NOT_EVALUABLE | null | in_progress | false | 无 |
| stub 合法 COMPLETED | VERDICT | COMPLETED | COMPLETED | NOT_EVALUABLE | null | not_evaluated | **true** | 存在且已校验 |
| 合法执行失败（INVALID_TRACE/EXECUTION_UNRESOLVED/INFRA_ERROR/DEVICE_MISMATCH/PRECONDITION_MISSING） | VERDICT | EXECUTION_FAILED | 对应枚举 | NOT_EVALUABLE | null | execution_failed | **true**（存在合法 replay-result-1，但明确非成功） | 存在且已校验 |
| 真实 Oracle 结论（仅非 mock adapter **且** 显式 `allow_oracle_verdict=True`；11C 真实 LT-12B v2 离线摄入已实测；生产 CLI 需 local-device+allow-real-device+allow-oracle-verdict） | VERDICT | COMPLETED | COMPLETED | TARGET_VIOLATION / NOT_REPRODUCED / PRECONDITION_MISSING | true / false / null | oracle_verdict | true | 存在且已校验 |
| adapter 返回非法结果 | VERDICT | INVALID_RESULT | null | NOT_EVALUABLE | null | invalid_result | false | 不写/删除 |
| adapter 抛异常 | VERDICT | ADAPTER_ERROR | null | NOT_EVALUABLE | null | adapter_error | false | 不写 |
| 重启恢复（QUEUED/REPLAYING） | VERDICT | INTERRUPTED | null（QUEUED）/INFRA_ERROR（REPLAYING） | NOT_EVALUABLE | null | interrupted | false | 不写（孤立文件标记） |

- **顶层 `status`（运行总体状态）**：离线保持 `ok` / `validation_failed` / `error`；replay 入队 `replay_queued`、执行中 `replay_running`；合法 COMPLETED+NOT_EVALUABLE → `ok`；合法执行失败 → `replay_failed`；非法结果 → `replay_invalid_result`；adapter/worker 异常 → `replay_adapter_error`；恢复中断 → `replay_interrupted`。入队时把离线阶段结果保存到 `offline_pipeline_status`（`ok`）；**读侧**发现 `replay-result-1.json` 或证据被篡改/失效时，顶层 `status` 一律显示 `replay_invalid_result`（包括原本为 `replay_failed` 的合法执行失败结果被篡改的情况；不因 GET 改写磁盘 manifest；`replay_interrupted`/`replay_adapter_error` 本身无结果文件，保持不变）。任何回放失败都不会以顶层 `status=ok` 呈现（除合法 COMPLETED 外）。`manifest.json` 同样写入上述真实值。
- `is_replay_result` 的定义严格遵循工单：“仅当真实 `replay-result-1` 存在并通过校验后为 true”。因此**执行失败但契约结果合法**时 `is_replay_result=true`；是否成功必须再看 `replay.status`、`execution_status`、`oracle_status`、`target_reproduced`、顶层 `status` 与 `verdict.kind`——`verdict.kind` 区分 `execution_failed` / `not_evaluated` / `oracle_verdict` / `invalid_result` / `adapter_error` / `interrupted` / `in_progress`；不存在任何把执行失败写成 `COMPLETED`/`not_evaluated`/`status=ok` 的路径。
- `flags`：离线 `offline_only=true, mock=true, replay_started=false, reserved_states_entered=false`；入队后 `offline_only=false, reserved_states_entered=true`；进入 REPLAYING 后 `replay_started=true`；stub 运行 `device_started=false, real_model_called=false`；`mock` 仍指离线候选 mock = true（replay 的 mock 属性见 `replay.adapter.is_mock`）。`/result` 的说明（notes）按状态动态生成，明确“NOT_EVALUABLE / 非 target-violation / 非成功”，不把 `NOT_EVALUABLE` 说成 `NOT_REPRODUCED`。
- `/result`：`result_kind=replay-result` 当且仅当 `is_replay_result=true`；`replay_ready`=同；`result_ready` 在 VALIDATED/QUEUED/REPLAYING/VERDICT 为 true（离线结果已就绪）；`replay` 含完整摘要；完整契约对象从 `GET /replay-result` 或 `artifacts/replay-result-1.json` 读取。

### 9.6 测试与 stub 冒烟证据

- `tests/test_platform_replay_jobs.py`（20 用例；7 pure + 13 HTTP）：见 §5 说明；`py -3.9 -m unittest tests.test_platform_replay_jobs` → **20 OK**（3.12：7 运行 + 13 HTTP skip）。含：Oracle 能力门禁（默认拒绝非 mock、mock 即使启用也拒绝、显式启用+非 mock 才接受 Oracle 并验证读侧复验/篡改）；adapter 证据写入边界（受保护产物、`../` 逃逸、伪造 replay-result）；篡改合法执行失败结果时顶层 `status` 翻转为 `replay_invalid_result`；worker 意外异常在 QUEUED（`failed_from=QUEUED`，不卡死）与 REPLAYING 两种状态下 fail-closed。
- 全量（19:21 快照，含乙 LT-12C 并发测试）：py3.9 **318 run OK (skipped=4)**；py3.12 **318 run OK (skipped=60)**；P0/kea2 23 OK 两端；平台 graph/reducer/API/replay/local-adapter **131 OK**（加 lt11c → **149 OK**）；LT-WO-11B 新增测试见 §10.5，LT-WO-11C 阶段 A 见 §11.6。
- **stub 冒烟运行**（新建于 `runs/`，使用**现有**上传包 `pkg_6e452bb662ae4264` 只读；未改 `uploads/` 与既有 runs；未启设备/Replayer/模型；用测试 `StubReplayAdapter` 经 `create_app(replay_adapter=...)` 驱动）：

| run_id | 结果 | 关键字段 | 产物 |
|---|---|---|---|
| `replay_stub_smoke_v1` | 合法 COMPLETED + NOT_EVALUABLE | history 7 段；`status=ok, offline_pipeline_status=ok, offline_only=false, mock=true, real_model_called=false, device_started=false, replay_started=true, reserved_states_entered=true`；`replay.status=COMPLETED`, `verdict.kind=not_evaluated`, `is_replay_result=true`, `oracle_verdict_allowed=false`；`replay-result-1.json` 3,116 B `84082cb8…`；counts 6/4/4/0；skipped 2（PBT_BOUNDARY_ONLY），unresolved 0，violations 0；hashes 含 source `7bc19caf…`、normalized `21bf1d6d…`、candidate `8d862927…`、device profile `1b1411be…`、APK `fa74af46…`、vc `3be3cf67…`、request `a8b94d09…`；`evidence.run_dir=runs/replay_stub_smoke_v1` | `graph.json` `4121c5f2…`（与实包一致）；`manifest.json` 17,467 B `ff15577f…`；`request.json` 1,730 B `a8b94d09…`；`candidate.jsonl` 2,709 B `8d862927…`；`events.jsonl` 774 B `d7bbc236…`；`oracle_result.json` 236 B `c587feae…`；`stdout.log` 308 B `f80bfe03…`；`replay-result-1.json` 3,116 B `84082cb8…`；另 `candidate_keep.json`/`validation.json`/prompt/raw 与既有一致 |
| `replay_stub_invalid_trace_v1` | 合法 INVALID_TRACE（执行失败、无伪成功） | `status=replay_failed, offline_pipeline_status=ok`；`replay.status=EXECUTION_FAILED`, `execution_status=INVALID_TRACE`, `oracle=NOT_EVALUABLE`, `target=null`, `verdict.kind=execution_failed`, `is_replay_result=true`（结果合法但明确失败），`oracle_verdict_allowed=false`；`errors=[{code:"UNSUPPORTED_ACTION"}]`；counts 6/4/0/0，skipped 6（STOPPED_AFTER_INVALID_TRACE），unresolved 0 | `replay-result-1.json` 3,902 B `af88f99e…`；`manifest.json` 17,619 B `9d7f9ab2…`；`request.json` 1,726 B `63726e3e…`；`events.jsonl` 842 B `f120e422…`；`oracle_result.json` 244 B `dbf9b802…`；`stdout.log` 324 B `2074dc18…`；graph `4121c5f2…` |
| `replay_stub_invalid_result_v1` | adapter 返回缺 `hashes` 的非法结果 → 拒绝 | `status=replay_invalid_result, offline_pipeline_status=ok`；`replay.status=INVALID_RESULT`, `verdict.kind=invalid_result`, `is_replay_result=false`, `replay_result_path=null`；errors `REPLAY_SCHEMA_INVALID` + `REPLAY_HASHES_INVALID`；manifest errors 含 `REPLAY_RESULT_INVALID`；**无 `replay-result-1.json`**；evidence 文件保留作审计 | `manifest.json` 18,550 B `46d11f32…`；`request.json` 1,717 B `0822164f…`；`candidate.jsonl` `8d862927…`；`events.jsonl` `d7bbc236…`；`oracle_result.json` 245 B `12363545…`；`stdout.log` 318 B `c8357a77…`；graph `4121c5f2…` |
- 既有内容未变（哈希复核）：`api_smoke_v1/manifest 90d16fd7…`、`run_upload_smoke_v1/manifest 93a0e904…`、`m3_upload_ui_v1/manifest 2f590aae…`、`lt10_replay_v81_v1/manifest 7abc77a7…` 与 `replay-result-1.json 3b7a6d2c…`、`graph_smoke_v1/graph 4121c5f2…`、`uploads/pkg_6e452…/package.json 87eb7951…` 与 `source.zip 6e452bb6…`；`runs/lt10_replay_v90_v1` 等为乙并发产物（非本工单）；`uploads/`、`contracts/`、`experiments/`、`agentic_replayer/`、`platform/device/`、`web/` 未被本工单修改。

### 9.7 LT-WO-11A 未解决 / 待裁决

1. **server-sample 运行不能 replay**：无冻结 `device_profile_hash` → 409 `REPLAY_DEVICE_PROFILE_REQUIRED`。若希望固定样本也可回放，需要把冻结 profile 挂到该 run（或在 canonical/样本登记 profile），请裁决。
2. **`is_replay_result=true` 对执行失败**：定义按工单“真实 replay-result-1 存在且校验通过”；因此 INVALID_TRACE 等合法结果也为 true，靠 `replay.status=EXECUTION_FAILED`/`verdict.kind=execution_failed` 区分。若指挥希望 `is_replay_result` 只在执行成功时为 true，需改口径（建议保持当前，避免与“文件存在且有效”定义冲突）。
3. **非法结果仍进入 VERDICT**：`INVALID_RESULT`/`ADAPTER_ERROR` 进入 `VERDICT` 终态但 `replay.result_path=null`、`replay_result_path=null`、`is_replay_result=false`、`verdict.kind` 明确失败；如要求非法结果停在 `REPLAYING` 或另设 `REPLAY_FAILED` 状态，需裁决（当前不新增状态，保持 7 状态集合）。**孤立 `replay-result-1.json`**（崩溃窗口遗留）不作为结果暴露（`is_replay_result=false`、`GET replay-result` 409），但原始文件仍可在 `artifacts` 列表/`/artifacts/replay-result-1.json` 读取作审计；若要求 artifact 层也屏蔽，需裁决（当前保留审计可见性并在 §9.2 明确）。
4. **恢复/意外异常从 QUEUED 直接到 VERDICT**：不伪造 `REPLAYING`；恢复时 `replay_started=false`、`execution_status=null`、`replay.status=INTERRUPTED`；worker 意外异常时 `replay.status=ADAPTER_ERROR`、`failed_from=QUEUED`；`REPLAYING` 崩溃记 `INFRA_ERROR`。若要求这些路径也必须严格走 `QUEUED→REPLAYING→VERDICT`，需裁决（当前按 fail-closed 例外处理并在 history 记录 `recovered_from`/`failed_from`）。
5. **没有 retry/rerun/cancel**：`VERDICT` 后再次 POST 409；需新建 run；无取消端点；单进程单 worker；多 uvicorn worker 不支持（LT-WO-15C 起同一 `runs_root` 的第二个可写后端启动即 `RUNS_ROOT_LOCKED`；只读观察者用 `--read-only`，隔离副本用 `--runs-root`）；重启恢复依赖单进程假设。
6. **本地校验比契约更严**：强制 `evidence.candidate_trace` 存在并核对哈希、必填 evidence 文件存在、`evidence.run_dir` 指向本 run、`device_profile_hash` 必须匹配（LT-WO-11B 起按 LT-WO-07B 稳定字段哈希）；`manifest_sha256` 不强制（会被重写）；`app_apk/reset_preset/vc` 哈希仅格式校验；counts 一致性为本地附加规则。`LocalReplayAdapter`（§10）已按此产出；真实 adapter 联调（LT-11C）仍需遵守。
7. **LT-WO-11B 接入（已实现，待真实联调）**：`LocalReplayAdapter`（§10）实现 `ReplayAdapter`（`is_mock=False`）、真实子进程命令、子 run、证据复制/改写与失败关闭；默认 `allow_real_device=False`；**LT-WO-11C 起生产启动经 CLI 显式 opt-in**（`--replay-adapter local-device`，真实执行再加 `--allow-real-device`；默认仍 503）。独立 Oracle 已由乙 LT-12 实现；默认仍 `allow_oracle_verdict=False`；LT-WO-11C 已用真实 LT-12B v2 产物做**离线摄入**验证（默认拒绝/显式允许，§11.5），但**未**与真实设备子进程联调（留 LT-11C 后续阶段单独授权）；mock/stub 永不允许 Oracle。`device_replay.py` v8.1 含样本冻结常量，通用包真实执行仍会非零（§10.7）。
8. **stub 仅测试；本地 adapter 默认不启用**：`StubReplayAdapter` 在 tests 中；`LocalReplayAdapter` 仅显式注入且真实执行默认关闭；默认 `api.py`/惰性 `api.app` 启动无 adapter，`POST replay` 503；UI 尚未接 replay 操作/进度（乙后续接入；前端可读 `replay`、`state`、`state_history`）。
9. **并发读性能**：list/detail/result 每次复验 replay-result-1（含 evidence.files 哈希）；stub 证据文件很小；LT-10 真实 adapter 的 `files[30]` 可能含较大截图，列表页轮询时哈希成本需在 11B 优化（例如校验缓存 + 文件 sha 校验）。
10. **测试计数动态**：19:21 快照 318（3.12 skip 60 = 28 API + 13 replay + 8 local-adapter + 7 lt11c + 4 条件；3.9 skip 4；含乙 LT-12/12B/12C 新增测试与 LT-WO-11B 17 项 + LT-WO-11C 18 项）；乙继续加测试会变化；重跑为准。

## 10. LT-WO-11B 本地真实回放适配器与设备结果接入（fake runner 离线验证）

> 本轮**不启动 AVD、不运行真实 Replayer、不调用真实 LLM**。`LocalReplayAdapter`（`is_mock=False`）把乙 `platform/device/device_replay.py` 的真实子进程调用、子 run 目录、证据复制与 `replay-result-1` 改写链路实现完毕；真实执行默认关闭（`allow_real_device=False`，LT-WO-11C 显式开启后方可执行），全部测试用 fake `device_runner`（可调用对象 / 假脚本）与乙现有产物离线验证。未改 `platform/device/`、`web/`、`contracts/`、`experiments/`、`agentic_replayer/`、源包、既有 `runs/` 或 `uploads/`；未触碰乙 LT-WO-12B 文件。

### 10.1 `device_profile` 校验口径修复（LT-WO-07B stable-fields）

- **修复前**：`replay_validation` 对 `evidence.device_profile` 复算“仅去掉 `profile_hash`”的哈希；乙真实 live profile（`runs/lt10_replay_v81_v1/device_profile.json`，自存 `profile_hash=b7edd35b…`，含 `captured_at`/`notes`）因此与冻结 `1b1411be…` 不匹配 → 误拒 `REPLAY_DEVICE_PROFILE_HASH_MISMATCH`；LT-12 audit 的 baseline 文件本身可通过，但 manifest 无顶层 `device_profile_hash` 时旧校验器报 `REPLAY_DEVICE_PROFILE_HASH_MISSING`。
- **修复后**（与 `platform/device/profile_compare.py` 的 LT-WO-07B 规则一致；未 import platform.device，逻辑本地实现）：
  - 忽略 `captured_at`、`notes`、`profile_hash`，对其余 **20 个稳定字段**按 `json.dumps(ensure_ascii=False, sort_keys=True, separators=(",",":"))` UTF-8 做 SHA-256（`replay_validation.stable_profile_hash()`）；
  - 与 run 的冻结 `device_profile_hash` 比较；`evidence.device_profile` 指向 **live** 文件（自存哈希不同）或 **baseline** 文件均可，只要 20 稳定字段一致；
  - 任意稳定字段差异（含缺字段、多字段）、稳定哈希篡改、缺少冻结 hash、冻结 hash 格式错误、`evidence.device_profile` 非法 JSON → 拒绝；`captured_at`/`notes`/自存 `profile_hash` 变化不影响通过（自存 hash 与稳定 hash 不同时记录 warning `REPLAY_DEVICE_PROFILE_OWN_HASH_IGNORED`，不拒绝）；
  - 期望 profile hash 取值顺序：显式 `expected_device_profile_hash` → `manifest.device_profile_hash` → `manifest.source_hashes.device_profile_hash`（兼容 LT-12 audit manifest）。
- **只读验证实际乙产物（未修改这两个目录；前后哈希一致）**：

| 产物 | 执行/Oracle | 修复前（仅传 manifest） | 修复后 |
|---|---|---|---|
| `runs/lt10_replay_v81_v1/replay-result-1.json` | COMPLETED / NOT_EVALUABLE；live `device_profile.json`（自存 `b7edd35b…`） | `False`：`REPLAY_DEVICE_PROFILE_HASH_MISMATCH` | **True**；errors 0；warnings：OWN_HASH_IGNORED + 2×INPUT_HASH_UNVERIFIABLE（LT-10 manifest 未记录 source/normalized 期望值，仅 warning） |
| `runs/lt12_oracle_audit_v81_v1/replay-result-1.json` | EXECUTION_UNRESOLVED / NOT_EVALUABLE；baseline `device_profile_baseline.json`（自存 `1b1411be…`） | `False`：`REPLAY_DEVICE_PROFILE_HASH_MISSING`（旧校验器不读 `source_hashes`） | **True**；errors 0；warnings 0（`source_hashes` 提供 device/source/normalized 期望，`evidence.request` 提供 request 哈希） |
| `runs/lt10_replay_v90_v1` / `runs/lt12_oracle_audit_v90_v1` | 同上（v90 live 自存 `38f1249f…`） | 同上失败 | **True**（同上 warnings） |
- 说明：实际乙产物中 LT-10 = COMPLETED+NOT_EVALUABLE，LT-12 audit = EXECUTION_UNRESOLVED+NOT_EVALUABLE（与工单任务 3 括号内标签相反）；两种形态在测试中均覆盖：COMPLETED+NOT_EVALUABLE（LT-10 形态 → `status=ok`/`not_evaluated`）与 EXECUTION_UNRESOLVED+NOT_EVALUABLE（LT-12 audit 形态 → `status=replay_failed`/`execution_failed`）。
- 其他校验器更新（兼容真实产物）：`hashes.request_sha256` 若 `evidence.request` 存在则对 **evidence.request 指向的复制文件**（`replay/request.json`）校验，否则仍对 run 根 `request.json`；`source_trace_sha256`/`normalized_trace_sha256` 期望值支持 `manifest.source_hashes.*` 回退。未改 contracts。
- **防省略（task-21 Medium 修复，终态）**：`evidence.device_profile`（live 或 baseline）为必填；缺失（即使 `hashes.device_profile_hash` 等于冻结值、或移除 `evidence.files` 项）→ `REPLAY_DEVICE_PROFILE_REQUIRED` → `INVALID_RESULT`，直接调用与 device 结果均不能被省略绕过；任意 `replay/` 前缀 evidence 亦自动触发。`validate_replay_result(require_device_profile=None)` 自动规则：显式 True 强制；显式 False 仅旧 stub 兼容；默认 None 时读取 manifest 的 `replay.require_device_profile`（有则按记录），否则仅旧 11A stub manifest（`replay.adapter.is_mock=true` 且未记录 flag）豁免，device 运行/最小 fixture/直接调用一律要求。`LocalReplayAdapter.requires_device_profile_evidence=True`，入队写 `manifest.replay.require_device_profile=true`（enqueue 响应/manifest 可见），worker 与读侧显式传该标志。**旧/11A stub 兼容**：run_service 对旧运行/stub 运行传 `manifest.replay.require_device_profile=false`（根相对 evidence、无 profile 文件的 11A mock 结果，含既有 `runs/replay_stub_*` 冒烟——直接校验默认自动规则亦识别旧 stub manifest 并保持 valid）；11A 纯测试显式 `require_device_profile=False`；`tests/test_platform_replay_jobs.py` 仅为此加显式兼容参数（20 项仍全过，备份 `tests/test_platform_replay_jobs.py.bak_lt11b_pre_20261217_replay_tests`）。**不要把 `require_device_profile=False` 用于 device/真实 adapter 结果**。（`REPLAY_DEVICE_PROFILE_REQUIRED` 在入队阶段表示 HTTP 409 缺冻结 `device_profile_hash`；在校验阶段表示 `INVALID_RESULT` 缺 `evidence.device_profile`，两处 details 不同。）
- **bytes 校验（task-21 Low 修复）**：`evidence.files[].bytes` 若给出须等于实际文件大小，否则 `REPLAY_EVIDENCE_FILE_SIZE_MISMATCH`（即使 sha256 正确）；adapter 在子结果声明 bytes/hash 与实际不符时保留声明值不重算洗白；仅当声明 hash/bytes 均与真实一致时才按复制字节重算（正常结果相同）。

### 10.2 `LocalReplayAdapter` 架构与命令参数

文件：[platform/backend/local_replay_adapter.py](<LLM-TR/platform/backend/local_replay_adapter.py>)（新增；`is_mock=False`，`kind="device-subprocess"`，`name="local-device-replay-adapter"`）。默认**不注入**任何 server；仍通过 `create_app(replay_adapter=LocalReplayAdapter(...))` 显式注入。

- **真实命令**（为 LT-WO-11C 准备；本轮不执行）：
  ```
  <python> -X utf8 -B <repo>/platform/device/device_replay.py \
    --version 8.1 --execute \
    --run-id <backend_run_id>__device \
    --package-cache-dir <uploads>/<package_id> \
    --candidate-keep <runs>/<backend_run_id>/candidate_keep.json \
    --baseline-profile <uploads>/<package_id>/extracted/device_profile.json \
    --run-dir <runs>/<backend_run_id>__device
  ```
  - **全部从后端 run 推导**：`package_id` 来自 `request`/manifest；`package_cache_dir = request.extracted_package_dir.parent`（校验其 basename == package_id、`extracted/steps.log` 存在）；`candidate_keep = run.candidate_keep.json`（必须在后端 run 内且为非空 keep 列表）；`baseline_profile = extracted/device_profile.json`（`request.device_profile_path`），启动前用 LT-WO-07B 稳定哈希校验其等于冻结 `device_profile_hash`，否则结构化拒绝（`LOCAL_REPLAY_PROFILE_HASH_MISMATCH`）；无任何 `pkg_cfde…`/`m3_upload_ui_v1` 硬编码（合成包测试断言命令中无这些串、路径全为合成临时根）。
  - **路径/环境**：`--run-dir` 传子 run 绝对路径（语义即 `runs/<child>`；真实后端布局下为 `<repo>/runs/<child>`，device_replay 会 resolve 并校验等于 `REPO/runs/<run_id>`）；`--package-cache-dir`/`--candidate-keep`/`--baseline-profile` 也传绝对路径。子进程继承当前环境变量以便 Python/ADB 工具链，`env` 可追加；不读取/记录 provider key。
  - **子 run**：`<backend_run_id>__device`（`^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`；超长时确定性截断+hash 后缀）；子目录 `<runs_root>/<child_id>`（真实后端即 `<repo>/runs/<id>`，满足 device_replay 的 `run_dir == REPO/runs/<id>` 要求；测试临时 runs root 允许任意名）。**调用前检查子目录不存在**，已存在 → `LOCAL_REPLAY_CHILD_RUN_EXISTS`（绝不覆盖）。
  - **真实执行安全门**：`LocalReplayAdapter(allow_real_device=False)` 默认；无 fake runner 且未显式 `allow_real_device=True` 时，在创建子目录/启动任何进程前拒绝：`LOCAL_REPLAY_REAL_DEVICE_NOT_ENABLED`。LT-WO-11C 需显式 `LocalReplayAdapter(allow_real_device=True)` 并获授权后联调。
  - **构造参数**：`repo_root`（默认仓库根）、`device_replay_path`（默认 `platform/device/device_replay.py`）、`device_python`（默认当前解释器；LT-11C 可按需指定 Anaconda/其他 Python）、`device_runner`、`allow_real_device=False`、`timeout_seconds=1800`、`version="8.1"`、`env`、`runs_root`（默认由后端 run 目录推导）。
  - **fake runner**：`LocalReplayAdapter(device_runner=<callable|script path>, timeout_seconds=…)`；callable 收到 `DeviceReplayInvocation`（含 `command/child_run_id/child_run_dir/package_cache_dir/candidate_keep/baseline_profile/...`）并可返回 `DeviceRunOutcome`/int/`CompletedProcess`；脚本按同一真实 CLI 参数以 `python -X utf8 -B <script> ...` 子进程启动。测试 `FakeDeviceRunner` 只复制并改写临时 fixture，绝不执行真实 device_replay/AVD/Replayer/模型。
  - **子进程安全**：以参数列表调用（`shell=False`，不拼接 shell 字符串）；`tests/test_platform_reducer.py` 的“后端模块不触网/不读 provider key”守卫仅对 `local_replay_adapter.py` 放行 `subprocess`/`os.environ`（其余后端文件仍全部禁止；本文件也仍禁止任何网络/provider 模块与 token，且真实执行默认关闭）。
  - **符号链接/边界**：子 run 目录、子 `replay-result-1.json` 及各证据文件若为 symlink，或子目录/结果解析后逃出预期目录 → `LOCAL_REPLAY_EVIDENCE_UNSAFE`（在读取/复制前拒绝；不信任子结果）；校验器侧 `_safe_inside` 仍做 resolve 后 run_dir 内校验。`requires_device_profile_evidence=True`：device 结果必须带 profile 证据（§10.1）。
  - **失败路径**：子进程非零退出（即使子 run 已产出 replay-result）、超时（subprocess 被终止）、子目录缺失、缺 `replay-result-1.json`、fake runner 抛异常/超时 → `LocalReplayAdapterError`（含 `code`、`details`、`device_started`）→ worker `ADAPTER_ERROR`；**不复制证据到后端 run、不写 replay-result、无伪成功**；子 run 保留供审计。`device_started` 仅在真实 runner 或 runner 显式声明时置 true；错误路径经 `run_service._finalize_replay_adapter_error` 如实写入顶层/replay flags（`cause_code`/`cause_details` 结构化记录）。
  - 后端受保护文件：adapter 只写后端 run 的 `replay/` 子目录；不写后端根 `manifest.json/request.json/graph.json/candidate_keep.json`（worker 仍按状态机更新根 manifest；测试断言 request/graph/candidate_keep 字节不变，manifest 仅 worker 预期字段变化）。

### 10.3 证据复制与 `replay-result-1` 改写规则

- 子 run 全部普通文件复制到后端 run `replay/` 下；**不复制子 run 根 `replay-result-1.json`**（只有 worker 校验通过后才在后端根写 `replay-result-1.json`）；阻止符号链接/目标碰撞/已存在 `replay/`（`LOCAL_REPLAY_EVIDENCE_DIR_EXISTS`/`UNSAFE`）。
- **原子复制（task-21 Low 修复）**：先复制到 runs root 下的隐藏 staging 目录 `.replay_staging_<backend_run_id>_<hex>.tmp`（**不在后端 run 内**，并发读侧看不到半成品），全部成功后再重命名到 `<backend>/replay/`（Windows 短暂共享冲突带重试；目标已存在则失败）；任何复制错误（重命名碰撞如子 run 同时含 `manifest.json` 与 `device_manifest.json`、符号链接、I/O 失败）都会删除 staging 并返回 `ADAPTER_ERROR`，**不留下部分 `replay/` 或 staging 目录**；子 run 保留审计。（硬杀进程可能遗留 runs root 下隐藏 staging 目录/子 run；无 manifest，list/恢复忽略；LT-11C 可加清理。）
- 特殊命名：子 `manifest.json` → `replay/device_manifest.json`（保留子 run_id 作为审计）；子 `replayer_stdout.log` → `replay/replay_stdout.log`；其余保持相对路径（`replay/events.jsonl`、`replay/oracle_result.json`、`replay/candidate.jsonl`、`replay/request.json`、`replay/device_profile*.json`、`replay/reset/after.xml`、`replay/xml/…`、`replay/screenshots/…`、`replay/raw/…`、`replay/oracle/…`）。
- 改写（仅对安全相对路径；绝对/`..`/反斜杠/盘符/空段原样保留，交给校验器拒绝）：
  1. `run_id`：仅当子结果 `run_id == 子 run_id` 时改为后端 run_id；不一致则不改 → `REPLAY_RUN_ID_MISMATCH` → `INVALID_RESULT`；
  2. `evidence.run_dir`：仅当子值解析为子 run 目录时改为后端 run 引用（`runs/<backend>` 或绝对路径）；否则保留 → `REPLAY_EVIDENCE_RUN_DIR_MISMATCH`；
  3. `evidence.{manifest,events,oracle_result,replay_log,candidate_trace,request,device_profile,reset_xml,xml_dir,screenshots_dir}` 与 `evidence.files[].path` 全部加 `replay/` 前缀（`manifest.json`/`replayer_stdout.log` 按特殊名）；
  4. `violation_details[]`/`extra_violations[]`/`unresolved_events[]`/`skipped_events[]` 中任意 `evidence_path` 同样加 `replay/` 前缀（安全路径）；
  5. `evidence.files[]`：从实际复制字节**重算 `sha256`/`bytes`**；若子结果声明的哈希/字节与真实字节不一致，则保留声明值不“洗白” → 校验器报 `REPLAY_EVIDENCE_FILE_HASH_MISMATCH`（哈希不符）或 `REPLAY_EVIDENCE_FILE_SIZE_MISMATCH`（仅 bytes 不符）；缺源文件则保留声明并映射路径 → `REPLAY_EVIDENCE_MISSING`；
  6. **原样保留**：`execution_status`、`oracle_status`、`target_reproduced`、`violation_details`（除路径前缀）、`unresolved/skipped/errors/counts`、`versions`、`hashes`（candidate/device_profile/source/normalized/request/app_apk/reset/vc 均不伪造）。
- 校验：worker 对改写对象执行现有 schema + 本地业务规则；通过后才写后端根 `replay-result-1.json` 并进入 `VERDICT`；失败 → `INVALID_RESULT`（无根结果、`is_replay_result=false`、`replay/` 证据保留供审计、`GET replay-result` 409）。
- 后端结果证据示例（LT-10 真实形态）：`evidence.run_dir="runs/<backend>"`、`manifest="replay/device_manifest.json"`、`replay_log="replay/replay_stdout.log"`、`candidate_trace="replay/candidate.jsonl"`、`request="replay/request.json"`、`device_profile="replay/device_profile.json"`、`reset_xml="replay/reset/after.xml"`、`files[30]` 全部 `replay/…` 且哈希/字节与复制文件一致；`hashes`/`versions` 与子结果一致；`hashes.candidate_trace_sha256=7feb8423…`（实际重放 candidate 原始 6 行，而非后端 stub candidate）；`hashes.request_sha256`（若存在）对应 `replay/request.json`（子设备 request），不是后端根 request。

### 10.4 Oracle 门禁与测试 fixture 诚实性

- 服务默认 `allow_oracle_verdict=False`：即使 `LocalReplayAdapter`（`is_mock=False`）返回 `TARGET_VIOLATION`/`target=true`，worker 仍拒绝（`REPLAY_ORACLE_FORBIDDEN_FOR_STUB` + `REPLAY_STUB_TARGET_MUST_BE_NULL`）→ `INVALID_RESULT`、`is_replay_result=false`、顶层/replay `target_reproduced=null`、`oracle_status=NOT_EVALUABLE`、无根 replay-result；子结果根文件未复制，后端 manifest/结果中不出现 `"target_reproduced": true`（拒绝错误消息可引用被拒声明）。
- 仅显式 `create_app(..., allow_oracle_verdict=True)` + `LocalReplayAdapter(is_mock=False)` 才接受：`TARGET_VIOLATION`/`target=true` → `replay.status=COMPLETED`、`verdict.kind=oracle_verdict`、顶层 `status=ok`、`is_replay_result=true`、`oracle_verdict_allowed=true`，证据路径（含 violation `evidence_path=replay/candidate.jsonl`）/哈希经契约+本地校验通过；读侧同样按 manifest `oracle_verdict_allowed` + 非 mock 复验。合成 `TARGET_VIOLATION` 仅存在于测试临时 fixture（`FakeDeviceRunner` mode + `code="TEST_FIXTURE_ONLY"`，标注 “not a real Oracle run”）；测试 temp-only，不写入既有 runs，**不冒充真实回放**。
- 伪造/未启用诚实标记：fake runner（callable/script）产出的结果显示 `device_started=false`、`real_model_called=false`，`manifest.replay.adapter_metadata` 记 `runner="fake-callable"/"fake-script"`、`fixture=true`；仅真实 runner（`allow_real_device=True` 且无 fake）才 `device_started=true`。失败路径若 runner 已声明设备启动（真实或 fake outcome `device_started=True`），错误与 flags 如实传播。
- **`evidence.request` 绑定口径（11B 时 accepted-risk；LT-WO-11C 已关闭）**：11B 时 `hashes.request_sha256` 对 `evidence.request` 指向文件校验（`LocalReplayAdapter` 下为 `replay/request.json` 子请求），未绑定后端根 `request.json`（二者内容不同）。**LT-WO-11C 已按建议关闭该风险**：根 `request.json` 由 `manifest.request.sha256` + `manifest.replay.root_request_sha256` 单独绑定并校验实际文件；adapter-backed 结果 `evidence.request` 只能为 `replay/request.json`（指向别处 → `REPLAY_EVIDENCE_REQUEST_PATH_INVALID`）；子请求仍由 `hashes.request_sha256` 绑定；旧 stub/raw 兼容路径与错误码见 §11.2。历史 accepted-risk 说明保留于此仅作审计。

### 10.5 测试与结果（`tests/test_platform_local_replay_adapter.py`，新增 17 项）

- **9 pure（3.9 与 3.12 均运行）**：LT-WO-07B 稳定哈希规则（20 字段/忽略 3 字段；live 自存 `b7edd35b…`/v90 `38f1249f…` 与 baseline 稳定哈希均 `1b1411be…`）；实际 LT-10 live / baseline 形态必须通过；**逐一篡改 20 个稳定字段**全部 `REPLAY_DEVICE_PROFILE_HASH_MISMATCH`；缺失/多余稳定字段、非法 JSON、伪造自存 hash；冻结 hash 缺失/格式错误/结果声明 live own hash；**省略 `evidence.device_profile`（含移除 files 项、hashes 仍为冻结值）必须 `REPLAY_DEVICE_PROFILE_REQUIRED`**——默认自动规则下直接调用/device 运行/`replay/` 证据均拒绝；仅旧 11A stub manifest 或显式 `require_device_profile=False` 兼容；实际 `lt10_replay_v81_v1`、`lt12_oracle_audit_v81_v1` 与既有 `runs/replay_stub_*` 只读校验均 valid（前后快照哈希一致，未改乙目录/冒烟）。
- **8 HTTP/worker（3.9；3.12 skip）**：
  - `test_lt10_completed_not_evaluable_ingest`：真实 LT-10 形态 → `status=ok`/`replay.status=COMPLETED`/`oracle=NOT_EVALUABLE`/`target=null`/`verdict=not_evaluated`/`is_replay_result=true`；30 evidence files 全部 `replay/`、哈希/字节一致；live profile 通过；受保护后端文件不变；`device_manifest` 子 run_id；`replay/` 下无子 replay-result。
  - `test_lt12_audit_execution_unresolved_ingest`：真实 LT-12 audit 形态 → `status=replay_failed`/`EXECUTION_FAILED`/`EXECUTION_UNRESOLVED`/`NOT_EVALUABLE`/`target=null`/`verdict=execution_failed`/`is_replay_result=true`（合法结果但非成功）；31 文件；baseline profile；`hashes.request_sha256` 对应 `replay/request.json`（≠后端根 request），校验通过且无 warning。
  - `test_target_violation_gate_deny_then_allow`：默认拒绝（见 §10.4）；显式允许 → `oracle_verdict`/`ok`/`target=true`/证据有效；同结果在 `allow_oracle_verdict=False` 下被校验器拒绝。
  - `test_invalid_child_results_become_invalid_result`：10 种 child 异常（schema 非法、evidence 越界 `../`、run_dir 不匹配、candidate hash 错、evidence 文件 hash 错、evidence 文件仅 bytes 错、省略 device_profile、缺 candidate_trace、run_id 不一致、非法 JSON）→ 全部 `INVALID_RESULT`/`replay_invalid_result`/无根结果/`GET replay-result` 409/`replay/` 证据保留、无子结果复制、无伪成功。
  - `test_adapter_failures_callable_child_exists_and_real_gate`：callable 抛异常/超时、子目录存在但缺结果、非零退出（即使子结果存在，且 `device_started=True` 如实传播）、子目录已存在（不覆盖、不调用 runner）、profile 预检不匹配（不调用 runner）、证据复制碰撞（无部分 `replay/`、无 staging 残留）、子结果 symlink（OS 支持时；`LOCAL_REPLAY_EVIDENCE_UNSAFE`）、默认真实设备门禁（不建子 run、不启进程）。
  - `test_adapter_failures_subprocess_script_exit_and_timeout`：假脚本子进程退出 7（参数/环境/cwd 正确传递，`LOCAL_REPLAY_PROCESS_FAILED`）与超时 0.6s（`LOCAL_REPLAY_TIMEOUT`，不等待 10s 脚本，被终止）；无证据复制/无根结果。
  - `test_serial_two_local_replay_tasks`：A 阻塞时 B 保持 QUEUED；worker 与 adapter 两侧均 `active=1`/`max_active=1`；顺序 `start A→end A→start B→end B`；adapter `calls`/`invocations` 顺序与子 run id 正确。
  - `test_derivation_no_hardcoding_with_synthetic_package`：合成上传包（临时 uploads/runs，无 `pkg_cfde`/`m3_upload_ui_v1`）→ 断言 invocation 的 package cache/candidate_keep/baseline/child run/命令参数全部由后端 run 推导；缺结果 → `LOCAL_REPLAY_RESULT_MISSING`/`ADAPTER_ERROR`。
- 11A 既有 20 项 replay 测试与 37 API 测试保持通过；全量测试见 §5（当前快照）。fake runner/脚本均不启动设备；测试后校验 `uploads/pkg_6e452…`、`runs/lt10_replay_v81_v1`、`runs/lt12_oracle_audit_v81_v1` 哈希未变。

### 10.6 LT-WO-11C 真实联调接入约定

> **进度**：LT-WO-11C **阶段 A** 已实现显式 CLI opt-in、根/子请求绑定、staging 启动清理与真实 LT-12B v2 产物离线摄入（§11）；**真实设备子进程/AVD/Replayer 仍未执行**，等乙 LT-WO-12C 回执后单独授权（§11.7）。

1. 等乙 LT-WO-12B/12C 真实正例回放回执后，使用与真实执行入口兼容的样本上传包（当前 `device_replay.py` v8.1 脚本内固定 `BASELINE_PROFILE_HASH=1b1411be…`、`CANDIDATE_TRACE_SHA256=7feb8423…`、`candidate lines 33–38` 等；后端 run 必须用同一源包/候选，否则子进程非零 → `ADAPTER_ERROR`，不会伪成功；若乙改用 LT-12B/12C 包装入口，需另行接线/授权）。
2. 构造 `LocalReplayAdapter(allow_real_device=True)`（授权后），`create_app(..., replay_adapter=..., allow_oracle_verdict=True)` **仅在独立 Oracle 已实现并纳入本轮验收后**开启；未开启时即使真实 adapter 报 Oracle 结论也会被拒绝（`NOT_EVALUABLE`/`target=null` 才可写入）。
3. 真实子 run 写入 `<repo>/runs/<backend>__device/`；证据先落到 runs root 下 `.replay_staging_*.tmp` 再原子重命名为 `<backend>/replay/`；后端根由 worker 写 `replay-result-1.json`；子 run 不自动清理（审计用）；失败时子 run 保留、后端无根结果/无部分 `replay/`；真实结果必须带 `evidence.device_profile`（live/baseline），否则 `REPLAY_DEVICE_PROFILE_REQUIRED`。
4. 真实联调需在授权窗口内单独验证：真实 `device_replay.py` 退出码/超时/证据结构/`replay-result-1`（LT-12B 若产出 COMPLETED+TARGET_VIOLATION，先默认 `allow_oracle_verdict=False` → INVALID_RESULT，再显式 `True` → `oracle_verdict`），并复核 `device_started=true`/`real_model_called=false`（本轮无 LLM）。本轮**未做**真实设备联调。

### 10.7 LT-WO-11B 未决项 / 注意

1. **`allow_real_device=False` 默认门禁**：真实命令已接线但默认拒绝。**LT-WO-11C 已增加显式 CLI opt-in**（`--replay-adapter local-device`，真实执行还要 `--allow-real-device`；默认仍 503/关闭，§11.4）；真实 11C 联调仍需单独授权与后续阶段执行。
2. **`device_replay.py` 冻结输入**：v8.1 脚本硬编码样本哈希/候选行（LT-10 资产）；后端通用上传包（尤其合成/其他样本）真实执行会非零失败 → `ADAPTER_ERROR`；LT-11C 用兼容包或由乙 LT-12B 更新脚本；`LocalReplayAdapter` 不绕过这些检查。
3. **baseline profile 与 volatile 字段**：adapter 预检用 stable hash 对比冻结 hash；若上传包 baseline 自身含 `captured_at`/`notes` 且上传器按全字段算 `profile_hash`（如早期合成包），stable != frozen → 预检拒绝。真实样本 baseline 无 volatile（`1b1411be…`）正常；建议上传器对 baseline 也采用 LT-07B 稳定口径（待裁决/后续）。
4. **实际乙产物状态标签**：LT-10=COMPLETED+NOT_EVALUABLE；LT-12 audit=EXECUTION_UNRESOLVED+NOT_EVALUABLE；工单任务 3 的括号标签与实际相反，测试按**实际两种形态**覆盖（COMPLETED→`ok`/not_evaluated；EXECUTION_UNRESOLVED→`replay_failed`/execution_failed）。
5. **`evidence.request` 哈希口径（11B accepted-risk → 11C 已关闭）**：11B 时仅证明 evidence.request 文件完整性、不绑定后端根 `request.json`。**LT-WO-11C 已关闭**：根请求独立绑定（`REPLAY_ROOT_REQUEST_*`）；adapter-backed `evidence.request` 仅可为 `replay/request.json`（否则 `REPLAY_EVIDENCE_REQUEST_PATH_INVALID`）；子请求由 `hashes.request_sha256` 绑定；legacy stub（`request.json`/省略）与 raw 乙 child run（无后端记录）为显式兼容路径。详见 §11.2。
6. **性能**：证据整树复制（LT-10 约 30 文件 + XML/screenshots，当前很小）与 list/detail 读侧全量复验哈希；大截图场景仍需缓存优化（11A 遗留）。
7. **子 run 清理/重试**：不自动清理失败子 run；若同名子目录已存在（上次失败残留），再次 replay 会 `LOCAL_REPLAY_CHILD_RUN_EXISTS`（不覆盖）；`VERDICT` 后不可重试，需新建后端 run；无 cancel。复制阶段错误会清理 staging（不留下部分 `replay/`）；硬杀进程可能遗留 runs root 下隐藏 `.replay_staging_*.tmp` 目录或失败子 run。**LT-WO-11C 已加启动/恢复前清理 staging**（`REPLAY_STAGING_*`，§11.3）；失败子 run 仍保留审计。
8. **fixture 诚实性**：11B 合成 TARGET_VIOLATION 与假 runner 结果仅临时 fixture（`code="TEST_FIXTURE_ONLY"`）；`device_started=false`/`fixture=true`；不得引用为真实回放/Oracle 结论。11C 阶段 A 的 LT-12B v2 离线摄入保留乙真实 Oracle 产物，但仍经 fake runner（`device_started=false`/`fixture=true`），不表示本阶段执行了真实设备回放；真实设备+真实 Oracle 联调仍需授权。
9. **备份整改**：LT-WO-11A 修改既有文件未建 `.bak`，事实与当前哈希记录于 [LT-WO-11A_REMEDIATION.md](<LLM-TR/platform/backend/LT-WO-11A_REMEDIATION.md>)；11B 修改既有文件前均已建 `.bak_lt11b_pre_20261217_*` 并记录 MD5（见该文档）；**11C 修改前均已建 `.bak_lt11c_pre_20261217_*` 并记录 MD5/SHA-256**（见 [LT-WO-11C_STAGE_A_REMEDIATION.md](<LLM-TR/platform/backend/LT-WO-11C_STAGE_A_REMEDIATION.md>)）。
10. **测试计数动态**：见 §5 快照（19:21：318 run OK；3.12 skip 60、3.9 skip 4）；乙 LT-12B/12C 可能继续加测试/运行；重跑为准。
11. **task-21 复审修复（11B 终态）**：① Medium 省略 `evidence.device_profile` 绕过 → 校验器默认自动规则（device 运行/最小 fixture/直接调用/`replay/` 证据强制；仅旧 11A stub manifest 豁免）+ `LocalReplayAdapter` 入队写 `manifest.replay.require_device_profile=true`；缺失一律 `REPLAY_DEVICE_PROFILE_REQUIRED`（run_service 显式按 manifest 传值；11A 纯测试显式 false；`tests/test_platform_replay_jobs.py` 为此加兼容参数，备份在案；20 项仍过；既有 11A `runs/replay_stub_*` 只读校验仍 valid）；② Low 仅 `bytes` 不符 → `REPLAY_EVIDENCE_FILE_SIZE_MISMATCH`（§10.1/§10.3）；③ Low 复制失败残留部分 `replay/` → staging + 原子重命名 + 失败清理（§10.3）；④ symlink 子 run/结果/证据 → `LOCAL_REPLAY_EVIDENCE_UNSAFE`；⑤ `evidence.request` accepted-risk 明示（item 5；11C 已关闭）。**LT-WO-11C 阶段 A 在 §11，进一步关闭 item 1/5/7 的遗留风险并完成真实 LT-12B v2 离线摄入。**

## 11. LT-WO-11C 阶段 A：离线加固与真实 LT-12B v2 产物摄入

> 本阶段**不启动真实设备 / AVD / Replayer / LLM**；真实设备联调与 LT-WO-13 负对照等乙 LT-WO-12C 回执后另行授权。本阶段用 **fake runner 只读复制**真实 `runs/lt12b_replay_v81_positive_v2/` 走完整 `LocalReplayAdapter → RunService → 校验器` 链路。备份/哈希/整改见 [LT-WO-11C_STAGE_A_REMEDIATION.md](<LLM-TR/platform/backend/LT-WO-11C_STAGE_A_REMEDIATION.md>)，测试见 `tests/test_platform_lt11c.py`（18 项）。

### 11.1 根 `request.json` 与设备子请求分开绑定（关闭 11B accepted-risk）

- **根请求（backend run 自己的 `request.json`）**：
  - run 创建时记录 `manifest.request = {file:"request.json", sha256, bytes}`（08B 起）；**11C 在 replay 入队时重新校验并记录**：`manifest.request.sha256` 与真实 `run_dir/request.json` 必须一致，否则 409 `REPLAY_ROOT_REQUEST_HASH_MISMATCH`（记录缺失/非法 → `REPLAY_ROOT_REQUEST_HASH_MISSING`；`request.json` 为 symlink → mismatch）；**不创建 QUEUED、不调用 adapter、不写 manifest**。
  - 入队成功时写 `manifest.replay.root_request_sha256`（及初始 `request_binding`）；worker/读侧用 `replay_validation` 再校验：`manifest.request.sha256`、`manifest.replay.root_request_sha256` 两份记录必须与真实 `request.json` 一致；缺失记录（adapter-backed）→ `REPLAY_ROOT_REQUEST_HASH_MISSING`；记录非法/两份不一致/实际文件缺失/被篡改/symlink → `REPLAY_ROOT_REQUEST_HASH_MISMATCH`（`request_binding`/`hashes` check FAIL）。
  - 结果/终态写 `manifest.replay.request_binding`：`root_request_path`、`root_request_sha256`（实际）、`root_request_recorded_sha256`、`root_request_replay_recorded_sha256`、`root_request_matches_record`、`evidence_request_path`、`child_request_path=replay/request.json`、`child_request_sha256`、`bindings_separate`；读侧另给 `request_binding_current`（当前磁盘实际哈希），篡改后即使 manifest 记录仍是旧值也能看出不匹配。
- **设备子请求（`evidence.request` → `replay/request.json`）**：
  - adapter-backed 结果（`LocalReplayAdapter`/device-subprocess、`require_device_profile=true` 或任意 `replay/` 前缀 evidence）**必须**令 `evidence.request == "replay/request.json"`；指向 run 根 `request.json`、`replay/oracle_result.json` 或他处 → `REPLAY_EVIDENCE_REQUEST_PATH_INVALID`（即使该文件哈希与 `hashes.request_sha256` 一致也拒绝）。
  - 子请求完整性由 `hashes.request_sha256` 单独绑定（`evidence.request` 文件实际 SHA-256）；adapter-backed 结果中 `request_sha256` 不回退绑定根请求；若声明子请求哈希却省略 `evidence.request` → 按根请求比对并 `REPLAY_INPUT_HASH_MISMATCH`（失败关闭）。LT-10 形态（无 `evidence.request` 且无 `hashes.request_sha256`）仍合法，根请求仍被绑定。
- **显式兼容路径（写清）**：
  - 旧 11A stub（`replay.adapter.is_mock=true`、root-relative evidence）：`evidence.request` 仅可为 `request.json`（run 根）或省略；根请求仍绑定（`manifest.request.sha256` + 实际文件）；不再允许指向别处（`REPLAY_EVIDENCE_REQUEST_PATH_INVALID`）。11A 纯测试显式 `require_device_profile=False` 兼容；20 项 replay 测试全过；既有 `runs/replay_stub_*` 只读校验仍 valid。
  - 原始乙 child run（`runs/lt10_*`、`runs/lt12_oracle_audit_*` 等直接只读校验，manifest 无后端 `request` 记录）：`request_binding` check 记录 “not applicable”，跳过根绑定（无后端根请求可绑）；其 `evidence.request` 仍受普通路径安全与哈希校验。**注意 raw `runs/lt12b_replay_v81_positive_v2`**：其 manifest 无冻结 `device_profile_hash`/`source_hashes`，默认直接校验会报 `REPLAY_DEVICE_PROFILE_HASH_MISSING`；显式传 `expected_device_profile_hash=1b1411be…` 时可校验通过且 `request_binding` 为 “not applicable”（raw 无后端根记录）。合格摄入路径是 §11.4 的 backend run（由上传包 run manifest 提供冻结 profile 与根请求记录），此时全部强绑定生效。
- **失败关闭/恢复**：成功后再篡改根 `request.json` → 读侧 `status=replay_invalid_result`、`replay.status=INVALID_RESULT`、`result_errors` 含 `REPLAY_ROOT_REQUEST_HASH_MISMATCH`、`GET replay-result` 409 `REPLAY_RESULT_INVALID`；篡改 `replay/request.json` → `REPLAY_INPUT_HASH_MISMATCH`（可伴随 `REPLAY_EVIDENCE_FILE_HASH_MISMATCH`）；恢复原文件后读侧重新校验通过（不重写 manifest）；worker 直接拒绝/无根结果时 `GET replay-result` 为 409 `REPLAY_RESULT_UNAVAILABLE`。根/子请求分离绑定由 `replay_validation` 的 `request_binding` check（共 7 checks）与 `run_service` 双重执行。

### 11.2 staging 启动清理（关闭 11B 硬杀残留）

- **命名规则（与 `LocalReplayAdapter._copy_child_evidence` 同步）**：`^\.replay_staging_<run_id>_<12 位小写 hex>\.tmp$`，位于 `runs_root` 直接子目录（后端 run 的兄弟）；`run_id` 符合 `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`。
- **时机**：`RunService.__init__` 在任何 replay 恢复（`_recover_interrupted_replay_jobs`）**之前**执行，且不论 `auto_recover_replay` 是否为真；服务启动/恢复周期都会清理上次进程硬杀留下的 staging。LT-WO-15C 起：`api.app` 为惰性默认可写代理，导入时不执行；首次访问/ASGI 调用构建默认 app 时才取锁并执行。`--read-only` 观察者不执行清理/恢复（`staging_cleanup` 记录 `skipped=true, skipped_reason="read_only"`）。
- **安全校验（fail-closed）**：
  - 仅处理 runs_root 直接子项中**精确匹配**规则的条目；foreign 名称、malformed token、超长 run_id（>128）、普通 run 目录**不动**。
  - 条目本身是 symlink → 拒绝（`symlink`）；解析后父目录不是 runs_root → 拒绝（`outside_runs_root`）；不是目录（如同名文件）→ 拒绝（`not_directory`）；目录树内任何 symlink → 整棵拒绝（`contains_symlink`，不跟随）；删除前再次复查 symlink/路径；`shutil.rmtree` 失败记录 `errors`。
  - 不清理普通 run 目录、失败子 run（`*__device` 保留审计）、`replay/` 证据目录。
- **记录**：`service.staging_cleanup_result` 与 `GET /api/health` 的 `replay_staging_cleanup`：`{schema:"llm-tr-replay-staging-cleanup-1", runs_root, pattern, scanned_matching, cleaned[], refused[{name,reason}], errors[{name,message}], cleaned_count, refused_count, error_count, at}`。不向 runs/ 写日志文件；下一次启动结果覆盖内存记录。
- **测试**：`StagingCleanupTests`（3 项，3.9/3.12 均运行）：精确清理/foreign 保留/同名文件拒绝/结果记录与 `describe()`/幂等/后建孤儿；symlink 条目与内部 symlink 拒绝（本机无 symlink 权限时该子步骤跳过，其余断言仍执行）；启动清理 + QUEUED 恢复组合；`test_startup_staging_cleanup_reported_in_health` 经 `/api/health` 验证。

### 11.3 CLI 显式生产 adapter opt-in（默认仍关闭/503）

| 选项 | 默认 | 语义 |
|---|---|---|
| `--replay-adapter {none,local-device}` | `none` | `none`：无 adapter → `POST /replay` 503 `REPLAY_ADAPTER_NOT_CONFIGURED`；`local-device`：`LocalReplayAdapter(allow_real_device=<flag>)` |
| `--allow-real-device` | false | 必须配合 `--replay-adapter local-device`（否则 `LAUNCH_OPTIONS_INVALID`/exit 2）；开启后 adapter 才允许启动真实 `device_replay.py`；**仅构造/health 不启动任何进程/设备** |
| `--allow-oracle-verdict` | false | 必须同时 `--replay-adapter local-device --allow-real-device`（否则拒绝）；开启后可接受非 mock adapter 的 Oracle 结论；mock/stub 永不被接受（`mock_accepts_oracle_verdict=false`） |
| `--reduction-adapter {mock,real-model}` | `mock` | reducer adapter 选择；`real-model` 必须同时给 `--allow-real-reduction`，否则 `LAUNCH_OPTIONS_INVALID`/exit 2；与 `--read-only` 互斥 |
| `--allow-real-reduction` | false | 显式授权真实模型 reducer；要求 `--reduction-adapter real-model`；与 `--read-only` 互斥；默认关闭（fail-closed，不读配置、不调用模型） |
| `--reduction-provider <ENTRY>` | 无 | 从外部 providers 文件选择的条目名；**仅命令行使用**，绝不写入 health/`launch_options`/产物/日志/错误消息 |
| `--reduction-model <MODEL>` | 无 | 可选模型名覆盖；模型名可在调用元数据/health 中记录 |
| `--reduction-providers-config <PATH>` | 用户目录默认位置 | 仓库外部的外部 providers 文件路径 |
| `--reduction-config-source {auto,providers-file,env}` | `auto` | 真实 reducer 配置来源：auto（有环境凭据则 env，否则文件）、providers-file、env |

- 生产入口：`api.py` → `main()` → `run_server()` → `build_app_from_args()` → `create_app(...)`；模块级 `api.app` 为惰性默认可写代理（LT-WO-15C；直接 `uvicorn api:app` 首次访问时才构建默认无 adapter app 并取默认 `runs/` 写锁，导入不产生副作用）。`run_server()` 保持只绑定 `127.0.0.1`，无 `--host`（`--host 0.0.0.0` 被 argparse 拒绝）；`--port` 仍仅指回环端口（默认 8000）。
- **health 如实反映能力**（`/api/health` 由 `RunService.describe()` 生成）：
  - `replay_adapter_configured`、`replay_adapter` 元数据、`replay_adapter_is_mock`、`replay_device_adapter_configured`（device-subprocess 已配置）、`replay_real_device_enabled`（`allow_real_device` 为真）、`replay_real_device_policy`、`replay_root_request_binding`/`_policy`、`replay_staging_cleanup`、`launch_options`。
  - `oracle_verdict_capability`/`oracle_verdict_enabled` **= `allow_oracle_verdict and 非 mock adapter`**；`oracle_verdict_policy` 动态说明；`mock_accepts_oracle_verdict` 恒 `false`。**行为变更**：11A 时 mock+`allow_oracle_verdict=True` 的 capability 为 true（仅 flag），11C 起为 **false**（真实可接受能力）；已同步更新 11A 测试断言与 README。
  - `offline_only = not replay_real_device_enabled`；`mock_only = 无非 mock adapter`；`adapter = "mock"`（无 adapter/mock）或 adapter kind（如 `"device-subprocess"`）；默认 `device_adapter=false`、`adapter="mock"`、`mock_only=true`、`offline_only=true` 保持旧契约。
  - `launch_options`：CLI 构建时为 `{replay_adapter, allow_real_device, allow_oracle_verdict, reduction_adapter, allow_real_reduction}`（只含布尔与 adapter 选择名，不含 provider 条目名/凭据/endpoint）；直接 `create_app()` 为 `null`。
- **测试**：parser 默认值；`--replay-adapter local-device`（configured/device_adapter=true/real=false/oracle=false/offline_only=true）；`+--allow-real-device`（real=true/offline_only=false/oracle=false，无 `__device`/无 staging/无进程）；`+--allow-oracle-verdict`（capability=true/launch_options）；非法组合（`--allow-real-device` 无 adapter、`--allow-oracle-verdict` 缺 allow-real、bogus choice）`build_app_from_args` 抛 `ValueError`、`run_server` 返回 2 + `LAUNCH_OPTIONS_INVALID`、`main` exit 2；默认 app 503 且状态保持 VALIDATED；`--host` 拒绝。

### 11.4 真实 LT-12B v2 产物离线摄入（fake runner，不启动设备）

- **被摄入产物**（只读，原目录 90 文件/15,752,413 B，测试前后整树 SHA-256 快照一致）：`runs/lt12b_replay_v81_positive_v2/`；`replay-result-1.json` 12,171 B `d844a2cb…f67554`（schema `replay-result-1`，`COMPLETED + TARGET_VIOLATION`，`target_reproduced=true`）；`request.json` `cd937985…`（`hashes.request_sha256` 相同）；`candidate.jsonl` `7feb8423…`；44 个 evidence 文件；`device_profile_baseline.json` 稳定哈希 `1b1411be…`；manifest schema `llm-tr-lt12b-manifest-1`（自定义字段，后端 ingest 以 **backend run manifest** 的冻结 profile/请求记录做校验）。
- **fake runner**：`LT12BFakeRunner` 只读 `copytree` 到临时 `runs/<backend>__device/`，把 child 结果 `run_id`→child id、`evidence.run_dir`→child 目录，并同步 child manifest 的 `run_id`/`replay_result{sha256,bytes}`；**不执行** `device_replay.py`、不启动 AVD/Replayer/LLM；adapter metadata：`runner="fake-callable"`、`fixture=true`、`device_started=false`、`real_model_called=false`（§10.2 原子复制/改写规则不变）。
- **`allow_oracle_verdict=False`（默认）**：完整链路后 worker 判 `INVALID_RESULT`：`status=replay_invalid_result`、`replay.status=INVALID_RESULT`、`oracle_status=NOT_EVALUABLE`、`target_reproduced=null`、`verdict.kind=invalid_result`、`is_replay_result=false`、**无根 `replay-result-1.json`**、`GET replay-result` 409 `REPLAY_RESULT_UNAVAILABLE`；errors `REPLAY_ORACLE_FORBIDDEN_FOR_STUB` + `REPLAY_STUB_TARGET_MUST_BE_NULL`；`replay/` 证据保留（含 `replay/request.json`/`replay/device_manifest.json`），子根结果未复制；manifest 中 `target_reproduced=null`、`oracle_status=NOT_EVALUABLE`，无 `"target_reproduced": true`；根/子请求记录已写入（root `request.json` SHA、child `cd937985…`、`evidence_request_path=replay/request.json`、`bindings_separate=true`）。
- **`allow_oracle_verdict=True`（显式）**：`status=ok`、`replay.status=COMPLETED`、`execution_status=COMPLETED`、`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`、`verdict.kind=oracle_verdict`、`is_replay_result=true`、`device_started=false`、`real_model_called=false`；`GET replay-result` 200。**violation 字段保留**：`observed="f}&("`、`expected="f}&(<%xW"`、`step=38`、`context` 原文（pbt-03 fail boundary，TITLE_TRUNCATED_PREFIX）、`code`/`event_id`/`pbt_id` 原样；`evidence_path` 改写为 `replay/xml/replay_after.xml`（文件存在）。44 个 `evidence.files[]` 全部为 `replay/...` 且逐文件存在、SHA-256/bytes 与复制字节一致；`evidence.request=replay/request.json`；`hashes.request_sha256=cd937985…`（child），后端根 `request.json` SHA 不同（`bindings_separate=true`）；`evidence.manifest=replay/device_manifest.json`（child `run_id=<backend>__device`）、`evidence.device_profile=replay/device_profile_baseline.json`、`replay/replay-result-1.json` 不存在（子根结果排除）。manifest `request_binding`：root/child 哈希、`root_request_matches_record=true`、`evidence_request_path=replay/request.json`、`bindings_separate=true`；`manifest.request.sha256 == replay.root_request_sha256 == sha(root request.json)`。
- **fail-closed 探针**：
  - 成功后再篡改根 `request.json` → 读侧 `replay_invalid_result`/`INVALID_RESULT`，`result_errors` 含 `REPLAY_ROOT_REQUEST_HASH_MISMATCH`，`request_binding_current.root_request_matches_record=false`，`GET replay-result` 409 `REPLAY_RESULT_INVALID`；恢复后 200。
  - 成功后再篡改 `replay/request.json` → `result_errors` 含 `REPLAY_INPUT_HASH_MISMATCH` + `REPLAY_EVIDENCE_FILE_HASH_MISMATCH`，不含 root mismatch；恢复后 200。
  - child 结果 `evidence.request` 指向 `oracle_result.json`（哈希也匹配该文件）→ `INVALID_RESULT`，仅 `REPLAY_EVIDENCE_REQUEST_PATH_INVALID`（Oracle 已允许、hash 无错）；无根结果；`request_binding.evidence_request_path=replay/oracle_result.json`（审计保留被指向的路径）、child SHA 仍记录、root 匹配。
  - 入队前篡改根 `request.json` → 409 `REPLAY_ROOT_REQUEST_HASH_MISMATCH`，状态保持 VALIDATED、adapter 调用次数 0、无子目录/无 staging/无根结果，manifest 字节不变；恢复后可入队（默认仍拒绝 Oracle）。
- 原 LT-12B v2 目录与 `uploads/pkg_6e452bb662ae4264` 在测试 setUpClass/tearDownClass 整树快照前后一致；未改乙 run、`platform/device/`、contracts、web 等。

### 11.5 测试与结果（`tests/test_platform_lt11c.py`，18 项）

- **11 pure（3.9 与 3.12 均运行）**：`RootRequestBindingTests` 8 项（adapter-backed 正例/根篡改/子篡改/记录不一致与缺失/adapter-backed evidence.request 指向别处（replay 其他文件与根请求两变体）/无 evidence.request 仍在根绑定及仅子 hash 失败关闭/legacy stub 显式兼容/raw child run 兼容）；`StagingCleanupTests` 3 项（精确清理与记录/符号链接拒绝/启动+恢复组合）。
- **7 HTTP（py3.9；3.12 自动 skip）**：默认 CLI 503 + health 真相；CLI opt-in/health/非法组合/loopback；staging 清理 health；LT-12B v2 默认拒绝；LT-12B v2 显式允许 + violation/证据/哈希/root-child 绑定 + 根/子篡改读侧；evidence.request 指向别处拒绝；入队前根篡改 409。
- **实测**：`py -3.9 -m unittest tests.test_platform_lt11c` → **18 OK**（约 14 s）；`... test_platform_replay_jobs` → **20 OK**；`... test_platform_local_replay_adapter` → **17 OK**；`... test_platform_api` → **37 OK**；`... platform_graph platform_reducer platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter` → **131 OK**（加 `test_platform_lt11c` → **149 OK**）；`tests.test_p0 tests.test_kea2_adapter` → **23 OK**；全量（19:21，含乙 LT-12C 并发 19 项）py3.9 **318 run OK (skipped=4)**、py3.12 **318 run OK (skipped=60)**。
- 本机 `os.symlink` 无权限（WinError 1314），symlink 分支子步骤按设计跳过；其余 symlink 安全分支为代码审查 + 拒绝路径；真实 3.12 无 FastAPI，HTTP 用例自动 skip。
- 测试**未**启动真实设备/AVD/Replayer/LLM；`device_started=false`、`fixture=true` 为 fake runner 的诚实标记；LT-12B v2 的 `TARGET_VIOLATION` 是乙已产出的真实 Oracle 结论产物，本阶段仅离线摄入并显式启用，**不表示本阶段执行了真实设备回放**。

### 11.6 备份、变更与整改

- 修改既有文件前均建备份（CreationTime 19:00:47，早于编辑）：`replay_validation.py.bak_lt11c_pre_20261217_validation`、`run_service.py.bak_lt11c_pre_20261217_run_service`、`api.py.bak_lt11c_pre_20261217_api`、`README.md.bak_lt11c_pre_20261217_readme`、`tests/test_platform_replay_jobs.py.bak_lt11c_pre_20261217_replay_tests`（MD5/SHA-256 见 [LT-WO-11C_STAGE_A_REMEDIATION.md](<LLM-TR/platform/backend/LT-WO-11C_STAGE_A_REMEDIATION.md>)）。
- 修改：`replay_validation.py`（根/子请求绑定、evidence.request 路径、request_binding check）、`run_service.py`（入队根校验、root_request_sha256/request_binding、staging 清理、health 真相）、`api.py`（CLI opt-in/health/launch_options）、`README.md`（§11 等）、`tests/test_platform_replay_jobs.py`（Oracle capability 语义/checks 7 断言，20 项不变）；新增：`tests/test_platform_lt11c.py`、`LT-WO-11C_STAGE_A_REMEDIATION.md`。
- 未改 `platform/device/`、`web/`、`contracts/`、`experiments/`、`agentic_replayer/`、源包、既有 `runs/`（含乙 `lt10_*`/`lt12_*`/`lt12b_*`/`lt12c_*`）与 `uploads/`；测试只读 LT-12B v2 与 uploads，快照复核；未触碰乙 LT-12C 文件。

### 11.7 LT-WO-11C 阶段 A 未决项 / 后续

1. **真实设备联调未做**：本阶段只完成 CLI 显式 opt-in、根/子请求绑定、staging 清理与真实 LT-12B v2 产物离线摄入；真实 `device_replay.py` 子进程/AVD/Replayer 需等乙 LT-12C 回执后按后续授权单独执行（`--replay-adapter local-device --allow-real-device [--allow-oracle-verdict]`）；`device_replay.py` v8.1 冻结输入与兼容包约束仍在（§10.7 item 2）。
2. **根请求记录信任边界**：根绑定依赖服务端 manifest 的 `manifest.request.sha256` 与 `manifest.replay.root_request_sha256`；若攻击者能同时改写服务端 manifest 与根 `request.json` 并保持一致，单一本地文件无法自证（manifest 是服务端状态）；读侧 `request_binding_current` 提供当前实际对比。生产可进一步把根哈希写入不可变审计/外部日志。
3. **staging 清理仅启动/恢复时**：不周期性清理、不清理失败子 run/`*__device`（审计保留）；清理结果仅内存+health，不落盘；硬杀后由下次启动清理（本机 symlink 分支未端到端执行）。
4. **兼容路径**：旧 11A stub / raw 乙 child run 为显式兼容（`require_device_profile=False`、跳过无记录的根绑定）；不要用于真实 device 结果；`evidence.request` 路径规则已对 adapter-backed 强制。**raw LT-12B v2 特别说明**：其 manifest 无冻结 `device_profile_hash`/`source_hashes`，默认直接校验会 `REPLAY_DEVICE_PROFILE_HASH_MISSING`；显式给 `expected_device_profile_hash=1b1411be…` 可校验通过且根绑定为 “not applicable”；真实摄入必须走 backend run（§11.4，冻结 profile 来自上传包 run manifest）。
5. **health 语义**：`oracle_verdict_capability` 11C 起为真实可接受能力（mock/stub+allow → false）；`offline_only` 仅表示未启用真实设备；测试注入 fake runner + allow_oracle 时 capability 可为 true 而 `replay_real_device_enabled=false`，生产 CLI 要求 allow-oracle 同时 allow-real。
6. **测试计数动态**：乙 LT-12C 并发新增测试（19:21 共 19 项）计入全量 318；继续变化时以实际输出为准；真实设备/AVD 仍未运行。

## 12. LT-WO-15C：共享 `runs_root` 单写保护与只读观察者

> 本单**不跑真机**：未启动 AVD/设备/Replayer、未配置 local-device adapter、未调用真实 LLM；测试/证据全部使用临时 `runs_root`，仓库 `runs/` 未被用作活跃写 root。背景：LT-WO-15A 第二次重复运行因另一个 DSH 会话（LT-15B 只读对照）在共享默认 `runs/` 上启动只读 `api.py --port 8001`，其 `RunService.__init__` 的启动恢复（auto-recovery）把仍在 `REPLAYING` 的活跃 job 标成 `INTERRUPTED`（fail-closed），导致重复 #2 未通过。本单从后端机制上消除该共享写冲突。

### 12.1 进程级 OS 锁（单写保护，fail-closed）

- **实现**：新增 `platform/backend/runs_root_lock.py`（`RunsRootLock` / `RunsRootLockError` / `RunsRootLockedError` / `lock_path_for_runs_root` / `lock_path_is_safe` / `read_lock_metadata` / `read_only_lock_info`）。锁使用操作系统文件锁：Windows `msvcrt.locking(fd, LK_NBLCK, 1)`；POSIX `fcntl.flock(fd, LOCK_EX|LOCK_NB)`。**不靠 PID 文本或 PID 存活判断**；PID/时间戳只写在锁文件元数据里供诊断。
- **锁文件位置**：`runs_root` 的**同级隐藏兄弟文件** `.<runs_root.name>.llm-tr-backend.lock`（例如默认 `runs/` → 仓库根 `.runs.llm-tr-backend.lock`；临时 root `<tmp>/runs_active` → `<tmp>/.runs_active.llm-tr-backend.lock`）。**不在 runs_root 内、不在任何 run 目录内、不修改任何既有 run 文件**；`lock_path_is_safe()` 强制校验。
- **取锁时机**：`RunService.__init__` 在 `PackageStore` 之后、**staging 清理 / `_recover_interrupted_replay_jobs()` / replay worker / 对外服务之前**取得写锁；默认 `api.py` 任意端口、`--runs-root` 服务、`create_app(...)`、测试注入的可写 `RunService` 全部走同一路径。`api.py` 模块级 `api.app` 改为**惰性代理**：`import api` 不取锁/不清理/不恢复；仅首次访问属性或 ASGI 调用（如 `uvicorn api:app`）时才构建默认可写 app 并取锁。
- **第二个可写后端**：同 `runs_root` 启动时取锁失败，立即抛 `RunsRootLockedError`（`RUNS_ROOT_LOCKED`，`status_code=503`）；`run_server` 打印 JSON `{"status":"error","code":"RUNS_ROOT_LOCKED","message":...,"details":{runs_root, lock_path, holder, hint}}` 并 **exit 3**；`main()` 返回 3。**此时尚未执行 staging 清理、auto-recovery、worker 启动或 uvicorn 绑定，不改动任何 manifest/status/run 文件**（测试逐字节验证）。
- **退出/异常/陈旧锁**：正常退出经 `RunService.close()`（停止 worker + 释放锁）；`uvicorn` 关闭经 FastAPI lifespan 与 `run_server` `finally` 再次 `close()`。进程被 kill/异常终止时由 OS 自动释放锁；锁文件可保留，其陈旧 PID 文本**不会**阻止重启（新写者成功取锁后重写元数据并做正常启动清理/恢复）。测试覆盖：同进程第二个 `RunService`、跨进程存活子进程、子进程异常 kill、子进程正常退出、legacy 陈旧锁文件、真实进程重启。
- **health/describe 字段**：`read_only`、`auto_recover_replay`、`runs_root`、`runs_root_lock`（`schema/mode/held/lock_path/runs_root/mechanism/pid/acquired_at/holder/stale_lock_policy`）、`write_policy`、`replay_supported`（read-only 为 false）。默认可写：`read_only=false`、`auto_recover_replay=true`、`runs_root_lock.mode="exclusive-writer"`、`held=true`；只读：`read_only=true`、`auto_recover_replay=false`、`runs_root_lock.mode="read-only-observer"`、`held=false`。

### 12.2 `--runs-root` 与只读观察者 `--read-only`

| 选项/行为 | 说明 |
|---|---|
| `--runs-root PATH` | 指定 `runs_root`（默认仓库 `runs/`）；写锁按该 root 独立取得/释放；对照/演示服务可指向隔离副本，不碰共享活跃目录。health `runs_root` 返回解析后的绝对路径；`runs_root_lock.lock_path` 为其同级隐藏锁。 |
| `--read-only` | 仅允许 `GET`/`HEAD`；其余方法（POST/PUT/PATCH/DELETE/OPTIONS 等）统一 **403** `{"detail":{"code":"READ_ONLY","message":...,"details":{read_only,method,path,auto_recover_replay,runs_root}}}`，`Allow: GET, HEAD`。HEAD 通过 GET 分发并抑制响应体（200，空 body）。 |
| 只读启动副作用 | **不取写锁、不创建锁文件、不扫描/清理 staging、不执行 replay 恢复、不启动 replay worker、不写任何 run**；`staging_cleanup_result` 记录 `skipped=true, skipped_reason="read_only"`；可读取进行中的 `QUEUED`/`REPLAYING` run（如 `REPLAYING` 保持原状）。 |
| 只读直接写调用 | `RunService.create_run` / `ingest_package` / `enqueue_replay` / `_ensure_replay_worker` 在 `read_only=True` 时也拒绝（`READ_ONLY`，403），作为 HTTP 中间件外的纵深防御。 |
| 互斥启动校验 | `--read-only` 与 `--replay-adapter local-device`、`--allow-real-device`、`--allow-oracle-verdict` 互斥；`_validate_launch_options(..., read_only=True)` 返回错误；`build_app_from_args` 抛 `ValueError`；`run_server` 返回 2 + `{"code":"READ_ONLY_OPTIONS_CONFLICT"}`；`main` 经 argparse exit 2。只读模式不接受任何 adapter/真实设备/Oracle 开关。 |
| 隔离 root | 两个写服务分别指向 `runs_a`、`runs_b` 时各自取得独立锁，互不可见/互不影响；只读观察者只读其指定 root，不能看到另一 root 的 run。 |

### 12.3 兼容性与默认行为

- 默认启动（无 `--runs-root`/`--read-only`）仍为 `127.0.0.1:8000`、无 replay adapter、`POST replay` 503、`launch_options` 仍为 `{replay_adapter, allow_real_device, allow_oracle_verdict}` 三键；`--replay-adapter local-device`/真实设备/Oracle 语义未变。**但默认启动现在会创建同级 `.runs.llm-tr-backend.lock` 并持有它**（直到进程退出）；这是单写保护的预期行为。
- 原有 `RunService` 测试中模拟“同 root 重启”的夹具改为显式 `release_runs_root_lock()`/`acquire_runs_root_lock()` 或 `close()`（真实进程退出仍走 OS 自动释放）；测试断言与用例数不变。
- **LT-14 哈希守卫兼容更新（需司令部知悉）**：`tests/test_web_lt14.py` 的 `UNCHANGED_SHA256`/`lt14_file_hashes.json` 冻结了旧的 `platform/backend/api.py`。本单获授权改 `api.py`，因此**仅**在 `tests/test_web_lt14.py` 增加 `LT15C_AUTHORIZED_HASH_UPDATES`（只对 `platform/backend/api.py` 重定基线为新哈希）并豁免该测试文件自身在 manifest 中的自哈希条目；`web/` 与 `web/docs/verify/lt14_file_hashes.json` **未改**；其余冻结资产（device/replayer/contracts/lt11c/lt13/lt12c/m3 等）仍按原哈希校验。该测试文件改动前已备份 `tests/test_web_lt14.py.bak_lt15c_pre_20261218_web_lt14`（哈希见 `LT-WO-15C_BACKUP_RECORD.json`）。更新前 web 27 中 25 项通过、2 项仅因 `api.py` 哈希冻结失败（`test_scope_outside_web_and_old_runs_unchanged` 与 `test_file_hash_manifest_zero_mismatches`）；更新后 **27/27 通过**（3.9 与 Anaconda）。
- **LT-15B 并发会话**：其新增的 `web/` 对照文件（14 个新文件 + 2 个既有验证文件更新，带其自身 `.bak_lt15b_pre_*` 备份）与 `tests/test_web_lt15b.py` 保持原样；本单未改 `web/`。LT-15B 用 `--runs-root` 副本或 `--read-only` 即可安全对照，不会再触发共享 root 恢复。

### 12.4 回归测试与实测结果（2026-12-18）

- 新增 `tests/test_platform_lt15c_lock_readonly.py`（**11 项 = 6 pure + 5 HTTP/CLI**）：
  - `RunsRootSingleWriterTests`：`test_second_writer_fails_closed_and_preserves_active_runs_and_staging`、`test_read_only_observer_coexists_and_never_cleans_recovers_or_writes`、`test_real_restart_recovers_queued_and_replaying_and_cleans_staging`、`test_isolated_runs_root_coexists_and_cannot_see_or_affect_first_root`、`test_stale_legacy_lock_file_does_not_block_a_new_writer`、`test_os_lock_is_released_after_child_process_exit_or_abnormal_kill`。
  - `ReadOnlyObserverHttpAndCliTests`：`test_second_writable_app_fails_and_read_only_observer_is_get_only_and_side_effect_free`、`test_read_only_cli_observer_creates_no_lock_and_skips_cleanup_and_recovery`、`test_isolated_runs_root_service_cannot_see_or_affect_first_root`、`test_read_only_launch_option_conflicts_are_rejected_without_side_effects`、`test_second_writer_cli_start_fails_with_runs_root_locked_and_no_side_effects`。
- **本单实测（最终一次）**：
  - `py -3.9 -B -m unittest tests.test_platform_lt15c_lock_readonly -v` → **11 OK**。
  - 后端完整套件（`test_p0`, `test_kea2_adapter`, `test_platform_graph`, `test_platform_reducer`, `test_platform_api`, `test_platform_replay_jobs`, `test_platform_local_replay_adapter`, `test_platform_lt11c`, `test_platform_lt15c_lock_readonly`）：
    - Python 3.9.13 → **183 run, OK（183 passed, 0 failed, 0 skipped）**；
    - Anaconda Python 3.11.7（`D:\Anaconda\python.exe`，无 FastAPI/httpx）→ **183 run, OK（122 passed, 61 skipped：28 API + 13 replay + 8 local-adapter + 7 lt11c + 5 LT-15C HTTP/CLI；skip 原因均为该解释器无 FastAPI/httpx）**。
  - **原有 55 项后端测试**（3.9）：`test_platform_api` 37 + `test_platform_lt11c` 18 = **55 OK**；`test_platform_replay_jobs` 20 + `test_platform_local_replay_adapter` 17 + `test_platform_lt11c` 18 = **55 OK**（两种口径均全过）；`test_platform_graph` 25、`test_platform_reducer` 32、`test_p0` 19、`test_kea2_adapter` 4 均 OK。
  - **相关 Web 27 项**（`test_web_lt14` 11 + `test_web_api_contract` 9 + `test_web_m3_package` 7）：**27 OK**（3.9 与 Anaconda）；含 LT-15B 4 项共 31 项：**31 OK**（3.9）。
  - 完整输出摘要/精确计数见 [LT-WO-15C_VERIFICATION.md](<LLM-TR/platform/backend/LT-WO-15C_VERIFICATION.md>)、原始日志落盘于证据 JSON；本单未运行 device/web E2E、真实 AVD/Replayer/LLM。
- **真实进程证据**（`LT-WO-15C_EVIDENCE.json`，全部服务 `--runs-root` 在临时目录）：写服务 8150 持有 `runs_active`；活动 QUEUED/REPLAYING run + 2 个 staging 构造后，第二个可写 CLI（8151）**exit 3 / `RUNS_ROOT_LOCKED`**，holder PID 匹配写服务，端口未监听、manifest 逐字节不变、staging 仍在、无 `REPLAY_INTERRUPTED`；只读观察者（8151）health `read_only=true/auto_recover_replay=false/runs_root=…`，GET 活跃 run=200 `REPLAYING`，HEAD=200，7 种写方法全部 403 `READ_ONLY`，锁 holder/树/manifest/staging 均不变；隔离写服务（8152）初始列表为空、可建 B run，A 仍只有 A 两 run 且树不变；写服务被 kill 后写入陈旧 PID=999999 锁文件，重启写服务（8153）成功取锁，QUEUED/REPLAYING 恢复 `INTERRUPTED`（REPLAYING=`INFRA_ERROR`）、2 个 staging 被清理、锁 PID=重启进程；收尾 8150–8153 全部释放、adb 空、无 emulator/qemu、仓库根无默认锁文件。

### 12.5 备份、范围与未改资产

- **备份（编辑前）**：`api.py`、`run_service.py`、`README.md`、`tests/test_platform_api.py`、`tests/test_platform_replay_jobs.py`、`tests/test_platform_local_replay_adapter.py`、`tests/test_platform_lt11c.py`、`tests/test_web_lt14.py` → `*.bak_lt15c_pre_20261218_*`；完整 pre/current MD5/SHA-256/bytes 见 [LT-WO-15C_BACKUP_RECORD.json](<LLM-TR/platform/backend/LT-WO-15C_BACKUP_RECORD.json>)。
- **修改**：`api.py`（`--runs-root`/`--read-only`/互斥校验/惰性 `app`/403 中间件/HEAD/锁失败 exit 3/`launch_options` 不变/health 字段经 describe）、`run_service.py`（锁取得/释放、read-only 跳过清理/恢复/worker、写守卫、`auto_recover_replay`/`runs_root_lock`/`close`）、`README.md`（本 §12 与旧模块 app 说明修正）、4 个既有后端测试（仅锁/重启夹具适配，用例数不变）、`tests/test_web_lt14.py`（仅授权哈希重定基线，见 §12.3）。新增：`runs_root_lock.py`、`tests/test_platform_lt15c_lock_readonly.py`、`LT-WO-15C_BACKUP_RECORD.json`、`LT-WO-15C_EVIDENCE.json`、`LT-WO-15C_RECEIPT.md`、`LT-WO-15C_VERIFICATION.md`、`LT-WO-15C_FILE_HASHES.json`。
- **未改（复核）**：`runs/lt15_repeat_real_v2*`、`runs/lt11c_stage_b_real_v1*`、`runs/lt13_device_replay_v81_negative_v1`、其余既有 runs（22 目录、关键文件与 LT-15A 终态一致，无 staging）；`uploads/`（499 文件）；`platform/device/`（93 文件）；`contracts/`；冻结 Replayer v8.1；`web/`（LT-15B 终态 18,018 文件；本单 0 改动）；`tests/test_web_lt15b.py`；`agentic_replayer/`、`experiments/`、`packages/`。详见 `LT-WO-15C_VERIFICATION.md`。

### 12.6 边界与限制

1. **同机本地文件系统锁**：Windows `msvcrt`/POSIX `flock` 语义依赖本地 FS；网络盘/跨机共享同一 `runs_root` 未验证（NFS/SMB flock 语义可能不可靠）。同一台机器上的不同后端副本只要指向同一解析后的 `runs_root`，锁路径就相同。
2. **合作型保护**：锁只约束使用本后端的写者；非后端进程直接改 run 文件不在保护范围内。锁是操作系统文件锁（非 PID 文本），进程崩溃自动失效；锁文件残留本身是预期（便于诊断），不需手工删除。
3. **只读观察者不阻塞写者、也不被写者阻塞**：它可能在写者原子替换 manifest 的间隙读到前后任一完整版本；不提供跨 run 快照隔离。需要稳定对照时，建议先让写者停下并对 `runs_root` 做副本，再让只读服务指向副本（`--runs-root`）。
4. **默认 `api.app` 兼容性**：`api.py` 模块级 `app` 现在为惰性代理（不再是 import 时创建的 FastAPI 实例）；`uvicorn api:app` 仍可用（首次访问/调用时构建默认可写 app 并取锁）。受支持的启动器仍是 `api.py`；需要只读/隔离 root 时用 CLI 选项。
5. **LT-14 守卫更新**：如 §12.3 所述，仅 `tests/test_web_lt14.py` 的 `api.py` 哈希基线与自哈希条目做了授权更新；`web/` 未被本单修改。若司令部要求 LT-14 侧正式改写其 manifest，需由 web 负责人另开工单。
6. **LT-15D 前提**：本单未重跑 `lt15_repeat_real_v2`/未执行 `lt15_repeat_real_v3`；待 LT-WO-15C 验收后，在独占窗口由司令部下发 LT-15D 执行第二次有效重复；对照/演示服务应使用 `--read-only` 或副本 `--runs-root`，不得再对活跃共享 `runs/` 启动第二个可写/可恢复后端。

## 13. LT-WO-16A：真实 LLM reducer adapter 的离线实现

### 13.1 范围与默认行为（默认 mock 不变）

- **新增** `platform/backend/llm_model_adapter.py`：真实 reducer adapter 接口实现、外部配置加载、凭据脱敏、allowlist 调用记录、`urllib` OpenAI-compatible HTTP transport 与可注入 transport 边界。它是后端**唯一**允许读取外部凭据/发起模型 HTTP 的模块；仅在显式真实调用路径中使用 `reducer.build_real_adapter()` 惰性导入。
- **默认仍是 mock**：`reducer.py`/`offline_dry_run.py` 的 `--adapter` 默认 `mock`；`RunService` 默认 `reduction_adapter=None`。默认 mock 路径不导入网络能力、不读取外部配置/环境凭据、不触网，产物（`reducer_prompt.txt`、`reducer_raw_response.txt`、`candidate_keep.json`、`validation.json`）与既有测试/哈希行为**逐字节不变**，**不生成** `reducer_model_call.json`。
- **真实 adapter 采用双重显式 opt-in**（fail-closed）：
  - CLI：`--adapter real-model` **且** `--allow-real-model`；缺少任一即 `ADAPTER_NOT_AUTHORIZED`（exit 2），在读取配置、写盘、联网前拒绝。
  - `RunService`：注入非 mock adapter 时构造参数必须 `allow_real_reduction=True`，否则 `create_run` 在创建 run 前抛 `ADAPTER_NOT_AUTHORIZED`（不调用模型、不写 run）。
  - 真实调用必须留痕：`write=False`/`--no-write` 被拒绝（`REAL_MODEL_ARTIFACTS_REQUIRED`）；adapter 未提供调用记录时拒绝（`MODEL_CALL_METADATA_MISSING`）。
- 本单**未执行任何真实模型调用/真实网络请求**，**未读取真实 `providers.json`**；`api.py` CLI 与 API 默认行为未改（未新增真实 reducer 的 API/CLI 开关；当前真实调用入口为 `reducer.py`/`offline_dry_run.py` 显式 CLI 与 `RunService(..., allow_real_reduction=True)` 程序化注入）。LT-WO-16B 待司令部明确模型授权后启动。

### 13.2 外部配置（仓库外文件 / 环境变量）

- **外部文件**：默认 `%USERPROFILE%\.llm_probe\providers.json`（本机即 `C:\Users\Lenovo\.llm_probe\providers.json`，位于仓库外）；`--providers-config PATH` 可覆盖；环境变量提供路径覆盖的变量名见 `ENV_*` 常量。路径解析后若位于仓库内，立即 `ADAPTER_CONFIG_INSIDE_REPO` 拒绝（不读取）；**任何凭据/配置都不允许放入仓库**。
- **条目结构**：沿用既有外部 probe 配置的 JSON 对象结构（顶层条目名仅作 `--provider` 选择；条目内提供 endpoint、模型名、凭据字段及可选采样/超时参数）。条目名、字段值、额外 metadata、endpoint、headers **不打印、不写日志、不写入 run/产物/本 README**；`--provider` 只用于内部选择，不出现在任何输出或调用记录中。
- **`--provider`**：file 模式必填（从外部文件选择条目）；**`--model`** 可覆盖模型名（同 endpoint/凭据下切换模型；记录覆盖后的模型名）；**`--temperature`/`--max-tokens`/`--timeout-seconds`** 可选覆盖。
- **环境变量模式**：`--config-source env` 强制环境变量；`auto`（默认）在存在模型/endpoint/凭据类环境变量时优先 env，否则用外部文件；`providers-file` 强制文件。变量名与必填项见 `llm_model_adapter.py` 顶部 `ENV_*` 常量（不在本 README 展开具体键名）；缺失时 `ADAPTER_CONFIG_MISSING`，错误信息不含变量名/值。
- 配置错误（`ADAPTER_CONFIG_*`、`ADAPTER_PROVIDER_NOT_FOUND`）在模型调用与产物写入前 fail-closed；错误只给通用原因，不回显凭据、条目名、metadata、路径内容、endpoint 或 JSON 内容。**未提供 `--api-key` 类 CLI 参数**（避免凭据进入 shell 历史/进程参数），凭据只从仓库外文件或环境变量读取。

### 13.3 调用记录与脱敏（每次真实 reducer 调用）

真实调用产物（CLI `--out-dir` 或 `RunService` run 目录；默认 mock 不生成 call 记录）：

| 产物 | 内容 |
|---|---|
| `reducer_prompt.txt` | 渲染后的完整 prompt（与请求中发送的 prompt 一致） |
| `reducer_raw_response.txt` | 真实模型原始文本（如出现凭据样内容先脱敏为 `[REDACTED]`；HTTP/传输/解析失败时为空字符串，错误在 call 记录） |
| `reducer_model_call.json` | 调用记录（schema `llm-tr-reducer-model-call-1`）：`call_id`、模型名、`adapter` 公开元数据（`provider="external-config"` 泛化标签）、`config_source`、`transport`、`request`（model/temperature/max_tokens/prompt 哈希与字节数/attempt=1）、起止时间、`latency_ms`、`http_status`、`status`、`finish_reason`/`truncated`、白名单 `usage`（prompt/completion/total tokens + available）、`response_id`/`response_model`、raw 输出哈希/字节数、`error`（通用脱敏错误码/消息）、`redaction`（是否发生/次数）、`outcome`（parse_ok、validation_valid、validation_status、error_codes、keep_count）、`artifacts`、`candidate_sha256`/`validation_sha256`（及字节数） |
| `candidate_keep.json` | 模型 keep 候选（`mock_run=false`、`adapter.provider="external-config"`、`model_call` 摘要、`model_call_file`；解析失败时 `keep=null` 且 `parse.error` 留痕） |
| `validation.json` | 确定性校验（`scope` 注明真实模型调用；`model_call_file`；解析失败/非法候选 `valid=false`） |

- **每次真实调用恰好一次 transport 尝试，无自动重试**；`attempt=1`。`--no-write` 被拒绝，确保不存在“调用但无留痕”。
- **记录白名单**：模型名、token 计数、耗时、HTTP 状态、finish reason、response id/model、哈希、通用 `config_source`/`transport`、outcome、错误码/脱敏消息。**不记录**：provider 条目名/真实 provider 标签、API key（原始或指纹）、凭据字段名、原始配置/metadata、endpoint/base_url、请求头、原始错误响应体、usage 中额外 metadata（如 details/service_tier 等）。`response_id`/`response_model` 作为模型响应标识记录；`config_source` 仅 `providers-file`/`environment`，`transport` 仅 `urllib-http`/`injected-transport`。
- **脱敏**：精确凭据值、常见认证头/凭据赋值模式、`sk-…` 样 token 统一替换为 `[REDACTED]`，并移除凭据字段/头名称；应用于 raw 文本、错误消息、异常字符串、`repr`/`info`/`last_call`；**错误响应体不落盘**（仅状态码 + 通用消息）。测试覆盖正常输出、回显凭据的异常/模型文本、HTTP 500 错误体、坏 JSON 响应体、provider metadata 与 usage 额外字段。
- **解析失败/非法候选 fail-closed**：JSON 解析失败 → `candidate.parse.ok=false`、`validation` 含 `MODEL_OUTPUT_NOT_JSON`、`outcome.parse_ok=false`，CLI exit 1 / `RunService` 停 `REDUCED`；非法候选（越界/重复/乱序/丢锚点/护栏失败等）→ `outcome.validation_valid=false` 且保留 `error_codes`，CLI exit 1 / `RunService` `REDUCED` + `validation_failed`；传输/HTTP/响应结构错误 → call `status=error`、raw 为空、`MODEL_CALL_FAILED`、CLI exit 1 / `RunService` `REDUCED` + `validation_failed`。三种失败均保留 prompt/raw/call/candidate/validation 全部留痕，**不进入 VALIDATED**。
- **`RunService` 集成**：真实调用成功且校验通过 → `manifest.mock=false`、`manifest.real_model_called=true`、`offline_only=true`（仍无真实设备）、`candidate` 含 model/model_call/usage/latency/call_sha256、`artifacts` 含 `reducer_model_call.json`，`get_result` 备注真实调用留痕；解析/校验/传输失败 → 停在 `REDUCED`、`status=validation_failed`、真实调用记录保留。`request.json.server_resolved.adapter` 为 `real-model`/`mock`（`real_model` boolean），不记录凭据/条目名。
- CLI 输出（真实调用）增加 `model`、`config_source`、`transport`、`usage`、`latency_ms`、`finish_reason`、`http_status`、`call_status`、`model_call_path`、`model_call_sha256`、`outcome` 等白名单摘要；mock 输出键保持原样。

### 13.4 CLI 与可复现实验命令

默认可复现离线实验（**不读真实配置、不发真实网络**）：

```powershell
cd D:\KEA\LLM-TR
# LT-16A 专项离线测试（临时假配置 + fake transport + 127.0.0.1 本地 fake HTTP；18 项）
py -3.9 -B -m unittest tests.test_platform_lt16a_llm_adapter -v
# reducer 既有测试（含默认 mock 不变、未授权 real-model 拒绝、后端模块网络/凭据守卫；32 项）
py -3.9 -B -m unittest tests.test_platform_reducer -v
# 完整后端回归（10 个模块，见 §13.8 实测计数）
py -3.9 -B -m unittest tests.test_p0 tests.test_kea2_adapter tests.test_platform_graph tests.test_platform_reducer tests.test_platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c tests.test_platform_lt15c_lock_readonly tests.test_platform_lt16a_llm_adapter
```

**LT-WO-16B 获授权后的真实调用命令模板（本单未执行；需先获司令部两个模型名与调用次数/预算授权）**：

```powershell
# 仅示意；<...> 为占位符，切勿把凭据写入命令/仓库
py -3.9 -B platform\backend\reducer.py `
  --graph runs\graph_smoke_v1\graph.json `
  --out-dir runs\<lt16b_run_dir> `
  --adapter real-model --allow-real-model `
  --config-source providers-file `
  --provider <provider-entry-in-external-file> `
  --model <authorized-model-name> `
  --temperature 0 --max-tokens 4096
# 或环境变量模式：设置 llm_model_adapter.py 中 ENV_* 常量对应的模型、endpoint、凭据（及可选参数）后
# 加 --config-source env；变量名/键名不在 README 展开。
# offline_dry_run.py 支持同一组真实 adapter 参数（额外生成 graph.json/graph_build_report.json）。
```

- 真实调用仍受 `--allow-real-model` + 外部配置双重门禁；adapter 本身**不做自动预算/次数控制**（一次调用一次 transport，无重试）；LT-16B 的“两个模型名、最大调用次数/预算”由司令部授权与操作流程约束，超出授权不得调用。
- 运行期兼容：外部文件路径解析失败/位于仓库内/不存在/坏 JSON/条目不存在/缺凭据/endpoint 非法均在调用前 fail-closed；真实 endpoint 仅接受 `http`/`https`，禁止内嵌凭据/query/fragment；OpenAI-compatible 响应要求 `choices[0].message.content` 为文本；缺 `usage` 时记录 `null/available=false`（不伪造）；`finish_reason=length` 记 `truncated=true` 并仍走严格解析（通常 fail-closed）。

### 13.5 测试设计与覆盖（离线）

- **不读取真实 `providers.json`、不发真实网络**：测试基类把 `llm_model_adapter.DEFAULT_PROVIDERS_PATH` 重定向到临时不存在文件；所有外部 provider 配置均为临时目录（仓库外）假文件；真实 adapter 测试全部注入 fake transport 或指向 `127.0.0.1` 临时 fake HTTP server（loopback 强制绕过代理）；无真实凭据/真实 provider 标签。
- 覆盖矩阵：默认 mock 不变/不加载配置；真实 adapter 显式 opt-in（CLI/`offline_dry_run`/`evaluate_trace`/注入 adapter/`RunService`）与 `--no-write` 拒绝；外部配置路径（含仓库内拒绝/缺失/坏 JSON/条目不存在/缺字段/坏 endpoint/默认路径常量）；环境变量配置（含缺失/脱敏/环境变量名不落盘）；token/耗时/模型/HTTP 状态/outcome 记录；JSON 解析与非法候选拒绝；HTTP 500/传输异常/坏 JSON 响应 fail-closed 与脱敏；错误体/凭据/metadata/usage 额外字段/字段名不泄露；本地 fake HTTP 的真实 `urllib` transport（文件与 env 两条 CLI 路径、`offline_dry_run`、`RunService`）；`RunService` 成功/非法候选/HTTP 错误/未授权；`reducer` 既有 mock 产物不变与守卫更新（仅放行 `llm_model_adapter.py`）。
- 详细测试清单与实测结果见 §13.8、[LT-WO-16A_RECEIPT.md](<LLM-TR/platform/backend/LT-WO-16A_RECEIPT.md>) 与 [LT-WO-16A_FILE_HASHES.json](<LLM-TR/platform/backend/LT-WO-16A_FILE_HASHES.json>)。

### 13.6 备份、修改与范围

- **编辑前备份**（`*.bak_lt16a_pre_20261218_*`，MD5/SHA-256/identical 见 [LT-WO-16A_BACKUP_RECORD.json](<LLM-TR/platform/backend/LT-WO-16A_BACKUP_RECORD.json>)）：`platform/backend/reducer.py`、`platform/backend/offline_dry_run.py`、`platform/backend/run_service.py`、`platform/backend/README.md`、`tests/test_platform_reducer.py`。
- **修改**：`reducer.py`（真实 adapter 惰性构造/双重 opt-in、call 记录、失败留痕、`allow_real_model`、CLI 参数、`MODEL_CALL_ARTIFACT`、验证 scope）；`offline_dry_run.py`（同组真实参数与配置前置校验）；`run_service.py`（`allow_real_reduction` 门禁、真实 reducer 调用/产物/manifest flags/notes）；`tests/test_platform_reducer.py`（仅守卫放行 `llm_model_adapter.py` 并保留其余禁令；既有测试 32 项不改）；`README.md`（本 §13 与旧说明更新）。**新增**：`llm_model_adapter.py`、`tests/test_platform_lt16a_llm_adapter.py`、备份记录/证据/回执/哈希清单/测试日志。
- **未改**：`api.py`（API/CLI 默认 mock 不变，无新 API 参数）、`runs/`、`uploads/`、`web/`、`platform/device/`、`contracts/`、`packages/`、`experiments/`、`agentic_replayer/`、冻结 Replayer、历史 run、`tests/test_platform_api.py`/`test_platform_replay_jobs.py` 等。并发其他工单（如 web/LT-15B/15E 与 device 测试）对本单范围外的改动不作为本单改动；本单范围与受保护资产对照见回执与哈希清单。

### 13.7 边界、限制与未决项

1. **本单无真实调用**：未读取真实 `providers.json`、未联网调用任何模型、未使用任何真实凭据；外部配置结构与既有 probe 脚本一致（既有 provider 条目字段），真实兼容性在 LT-WO-16B 首次获授权调用时验证。
2. **无自动模型选择/预算控制**：adapter 一次调用只发一次请求、无重试、无内建调用次数/费用上限；LT-16B 须按司令部授权（两个模型名、最大调用次数/预算）执行并逐次留痕。
3. **严格响应形状**：只接受 OpenAI-compatible `choices[0].message.content` 文本；非文本/缺字段/坏 JSON/HTTP 错误均 fail-closed 留痕；错误响应体不记录（防凭据/metadata 泄露），仅保留状态码与通用脱敏消息。
4. **脱敏范围**：凭据值、常见 header/赋值/`sk-…` token 与字段名脱敏；若模型文本中出现其他不可预测的敏感内容不在自动识别范围（本单要求针对密钥/metadata；LT-16B 可事后审计）；raw 文本脱敏后仍保留可用 JSON 结构。
5. **`RunService` 真实调用入口**：当前为程序化注入 + `allow_real_reduction=True`，未改 API HTTP 请求体/`api.py` CLI；若 LT-16B 需经 HTTP API 触发真实 reducer，应另下明确工单并评审 API 鉴权/预算门禁。
6. **守卫更新**：`tests/test_platform_reducer.py` 的唯一例外由仅 `local_replay_adapter.py` 扩为 `llm_model_adapter.py`（仅放行其网络/环境/凭据相关 token；其余模块仍禁止，且新增测试独立验证默认 mock 不加载配置、未授权不触网）；`api.py` 守卫测试（仅扫 `run_service.py`/`package_store.py`/`api.py`）未改且仍通过。
7. **LT-WO-16B 待命**：收到本回执且司令部给出明确模型授权（两个模型名、最大调用次数/预算）后才启动；在此之前任何真实模型/网络调用均不得执行。

### 13.8 回归测试与实测结果（2026-12-18）

环境：Windows；仓库 `D:\KEA\LLM-TR`；Python 3.9.13（FastAPI/uvicorn 可用）与 Anaconda Python 3.11.7（无 FastAPI/httpx）；LT-16A **未启动** `api.py`/AVD/emulator/Replayer，未发真实网络请求，未读取真实 provider 配置。原始日志落盘于 `platform/backend/lt16a_test_logs/`（哈希见 `LT-WO-16A_FILE_HASHES.json`）。

| 套件 | 命令（3.9 示例；Anaconda 同模块） | 结果 |
|---|---|---|
| LT-16A 专项 | `py -3.9 -B -m unittest tests.test_platform_lt16a_llm_adapter -v` | **18 OK**（5.464 s，全离线） |
| reducer 既有 | `py -3.9 -B -m unittest tests.test_platform_reducer -v` | **32 OK**（0.704 s；含守卫更新） |
| 后端完整（10 模块） | `tests.test_p0 tests.test_kea2_adapter tests.test_platform_graph tests.test_platform_reducer tests.test_platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c tests.test_platform_lt15c_lock_readonly tests.test_platform_lt16a_llm_adapter` | **201 OK**（3.9：111.141 s；Anaconda：201 run / 140 passed / 61 skipped，20.661 s；skip 均为 Anaconda 无 FastAPI 的既有条件 skip） |
| Web 完整（5 模块） | `tests.test_web_lt14 tests.test_web_api_contract tests.test_web_m3_package tests.test_web_lt15b tests.test_web_lt15e` | **37 OK**（3.9：11.141 s；Anaconda：10.635 s） |
| Web 基线（不含 LT-15E 并发文件） | `tests.test_web_api_contract tests.test_web_m3_package tests.test_web_lt15b` | **20 OK**（3.9：9.488 s） |
| 离线演示（loopback fake provider） | 临时脚本（不落仓库）驱动 `reducer.py` CLI 子进程 | **6/6 场景符合预期**：默认 mock 不加载 adapter 模块/无 call 文件；未授权 real-model exit 2 且不加载 adapter/不建输出；真实文件配置 4 场景（成功、乱序非法候选、解析失败、HTTP 500）均本机 `127.0.0.1`、1 次请求无重试、产物齐全、密钥/metadata 扫描干净；摘要并入 `LT-WO-16A_EVIDENCE.json` |

- **并发工单透明披露**：本单执行期间，另一工单 **LT-WO-15E** 并发修改了 `web/`（快照内 7 文件：5 改 + 2 增，均在 `web/docs/verify/`，含其自身备份记录与 `lt15e_file_hashes.json`）、`platform/device/`（6 个文件 + 6 个备份）、`tests/test_web_lt14.py`/`test_web_lt15e.py` 与 2 个 device 测试（及各自备份），并最终于 12:55:08 写出 `lt15e_file_hashes.json`。LT-16A 未触碰上述文件；首次 Web 完整运行（12:50 左右）时 LT-15E 尚在收尾，出现 6 项仅与 LT-15E 清单/基线相关的失败；待其完成后复跑 **37/37 OK**。后端完整套件在本单改动后两解释器均 **201 OK**，未受并发影响。
- **无真实配置/网络证据**：LT-16A 测试基类把默认 provider 路径重定向到临时不存在文件；所有真实 adapter 测试仅用临时假配置 + 注入 fake transport 或 `127.0.0.1` loopback fake HTTP（强制绕过代理）；fresh-process 演示显示默认 mock **不导入** `llm_model_adapter` 模块，未授权 `--adapter real-model` 亦**不导入**该模块、exit 2、无输出目录；所有运行记录/日志/证据中无真实 provider 标签、密钥或 metadata。**结论：本单未读取 `C:\Users\Lenovo\.llm_probe\providers.json`，未发真实网络请求。**
- **未改资产（pre/post 快照）**：`runs/` 仍 24 目录、全部既有 run（含 A/B/C、LT-13）关键文件与全量目录哈希逐字节未变、无 staging；`uploads/`（499）、`contracts/`、`packages/`、`experiments/`、`agentic_replayer/`、冻结 Replayer v8.1 均未变；仓库根 `.runs.llm-tr-backend.lock` 未变（450 B，`d8acf78a…`，未被本单触碰/删除）。`platform/backend/` 变化仅本单 4 个修改 + 1 个新增模块 + 后续文档/日志/备份记录；`tests/` 变化含本单 1 改 1 增及上述并发工单变更。
- **并发说明**：`platform/device/` 与 `web/` 的 pre/post 哈希变化来自 LT-15E，不是 LT-16A；LT-16A 的 `run_service.py`/`reducer.py`/`offline_dry_run.py`/README 变更未触及 API/设备/Web 行为，且 Web 37 项在 LT-15E 完成后通过。

### 13.9 产物与哈希

- 本单文件清单/哈希、备份记录、测试日志与证据见 [LT-WO-16A_FILE_HASHES.json](<LLM-TR/platform/backend/LT-WO-16A_FILE_HASHES.json>)、[LT-WO-16A_RECEIPT.md](<LLM-TR/platform/backend/LT-WO-16A_RECEIPT.md>)、`platform/backend/lt16a_test_logs/` 与 [LT-WO-16A_EVIDENCE.json](<LLM-TR/platform/backend/LT-WO-16A_EVIDENCE.json>)（以最终文件为准）。

### 13.10 LT-22 按 run 选择 reducer（mock / real-model）与 health/detail 字段

- **请求字段**：`POST /api/runs` 新增可选 `reduction_adapter`（`mock` | `real-model`）。**省略 = `mock`（默认不变）**；`mock` 走离线 mock（后端即使已 opt-in 真实模型也不会调用模型）；`real-model` 仅在后端以 `--reduction-adapter real-model --allow-real-reduction` 显式 opt-in 时接受，否则在创建 run 目录前返回 `400 {"detail":{"code":"REAL_REDUCTION_NOT_AUTHORIZED", ...}}` fail-closed（无运行目录/无产物/不静默回退 mock）。非法值：API 422，`RunService` 抛 `INVALID_REDUCTION_ADAPTER`（400）。
- **选择记录**：`request.json` 记录 `reduction_adapter` 与 `server_resolved.{adapter,reduction_adapter,reduction_selection,reduction_default,reduction_model,real_model}`；`manifest.json` 记录 `reduction = {requested,effective,selection,default,model,real_reduction_available}`。真实模型调用失败（HTTP 500/解析失败）仍为 fail-closed（REDUCED 且 `mock=false, real_model_called=true`，不回退 mock）。
- **health 新字段**：`reduction_mode_default="mock"`、`reduction_real_model_available`、`reduction_modes_available`（`["mock"]` 或 `["mock","real-model"]`）、`reduction_per_run_selectable=true`、`reduction_selection_policy`。provider 条目名/凭据/endpoint 仍永不进入 health、launch_options、request/manifest/artifacts/错误消息。
- **运行视图**：`GET /api/runs/{id}` 与 `GET /api/runs` 摘要新增 `reduction = {requested,effective,selection,mock,model,label}`（如 `mock` 或 `real-model · deepseek-chat`）；LT-21 之前无 `manifest.reduction` 的历史 run 会自动从 `candidate.adapter` / `mock` 标志推导（`selection="legacy"`），不改写历史文件。
- **测试**：`tests/test_platform_lt22_per_run_selection.py`（9 例，离线 loopback fake，不写仓库 runs/），覆盖默认 mock、显式 mock/real、未 opt-in fail-closed、未授权真实适配器 fail-closed、HTTP 500 不回退、非法值 422/400、health 字段、历史 manifest 推导与泄漏扫描。
