# LT-21 真实 DeepSeek 候选 → emulator-5556 真机回放 → 独立 Oracle 回执

- 日期：2026-12-22（UTC+8）
- 任务：把平台后端的真实模型 reducer 路由打通（仅 DeepSeek，Qwen 本轮不接入），并用真实 DS 候选在 `emulator-5556` 的教程包 `wiki_rename_tutorial_r1_v1` / `pkg_12f64c62f6454fc5` 上完成「真实 DS 候选 → 真机回放 → 独立 Oracle」闭环。
- 结论：**通过**。4 次真实 DeepSeek reducer 调用均成功（HTTP 200、`finish_reason=stop`、无脱敏命中），每次均保留最小失败轮 `pbt-02`（事件 line-000014…000019，共 6 条，9/9 确定性校验 PASS）；4 次 `emulator-5556` 回放均产出 `replay-result-1.json`，独立 Oracle 判定 `execution_status=COMPLETED`、`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`（`TITLE_TRUNCATED_PREFIX`，line-000019，expected `:xXL<2+-`，observed `:xXL`），回放结果 7/7 校验 PASS，清理核验 `clean=true`、无残留 adb 设备、5556 与 **5554 均未被占用**。
- 证据 JSON：[LT-21_REAL_DS_5556_EVIDENCE.json](LT-21_REAL_DS_5556_EVIDENCE.json)

## 1. 授权与边界

| 项目 | 执行情况 |
|---|---|
| 模型授权 | 用户确认本轮仅允许 DeepSeek、调用次数不受限；**未使用 Qwen** |
| 实际模型 | 请求 `model=deepseek-chat`，响应 `response_model=deepseek-flash`（4 次一致） |
| 设备范围 | 仅 `emulator-5556` 教程包；`emulator-5554`（K2R 保留）全程未启动、未停止、未触碰 |
| 默认行为 | 代码默认仍是离线 mock reducer；未显式 opt-in 或错配组合在启动即 fail-closed，不回退 mock（离线单测覆盖） |
| 密钥/条目名 | provider 条目名仅用于后端进程命令行参数；未写入 health、`launch_options`、`runs/` 产物、回执与日志（health `reduction_adapter.provider` 恒为 `external-config`）；未出现 key/endpoint/Authorization |
| 后端运行态 | `http://127.0.0.1:8000` 当前以显式 opt-in 运行（PID 120304），`launch_options.reduction_adapter=real-model`、`allow_real_reduction=true`、`reduction_real_model_enabled=true`、`reduction_adapter_model=deepseek-chat` |

## 2. 代码改动与备份（全部先备份、核验备份哈希）

改动分三单：**LT-21**（后端 API 真实模型接线）、**LT-21B**（回放回填不得覆盖 `real_model_called`）、**LT-21C**（`GET /api/runs/{id}` 的 notes 真值化）。备份记录：`platform/backend/LT-21_BACKUP_RECORD.json`（历史记录逐条保留）。

| 文件（改后） | 改前 SHA-256 | 改后 SHA-256 | 备份文件 |
|---|---|---|---|
| `platform/backend/api.py` | `f508d60e…d1c2abfd` | `f41bc3e4ea9ee0d6d6487a0db70113e9586fd4a4db7943420de3574352932f05` | `api.py.bak_lt21_pre_20261222_api` |
| `platform/backend/run_service.py` | `97dc995e…813d8251`（LT-21）→ `80356aa0…9e0f8aa5`（LT-21B）→ `8a67444c…1b66cca`（LT-21C） | `f118452d07921fd1f15b567c1518e021c2fee267a69bfc8d6e07f36ecab330e1` | `run_service.py.bak_lt21_pre_…` / `.bak_lt21b_pre_…` / `.bak_lt21c_pre_…` |
| `platform/backend/README.md` | `b808d9bf…d8c7592c` | `60db4af4703a7340bb161f149fabe39392ab99bee3434d5c81b0ca85cf59f4ca` | `README.md.bak_lt21_pre_20261222_readme` |
| `tests/test_platform_lt11c.py` | `ec0d0d0b…0951d8a0` | `787e0f5d6341e29fbcd68db1a6589a4ec6670138d7d6a97c0959b5ef1031d517` | `…bak_lt21_pre_20261222_lt11c_tests` |
| `tests/test_platform_lt15c_lock_readonly.py` | `41b59172…a84dd` | `8a95bad86815a5a933a65904192b2eba36a745a0476150a95faf903264cc1db8` | `…bak_lt21_pre_20261222_lt15c_tests` |
| `tests/test_platform_lt21_real_reduction.py`（新） | —（LT-21B 基线 `6de62043…`） | `605a00632c95816fb3cf02202b3f3192a31bfa00a9c20aabf96c908841072d8f` | `…bak_lt21c_pre_20261222_lt21_tests` |

未改动：`reducer.py`、`llm_model_adapter.py`、`offline_dry_run.py`、任何契约/Replayer。

### 改动要点

1. **LT-21 显式 opt-in**：`api.py` 新增 `--reduction-adapter {mock,real-model}`（默认 `mock`）、`--allow-real-reduction`、`--reduction-provider`、`--reduction-model`、`--reduction-providers-config`、`--reduction-config-source {auto,providers-file,env}`。`real-model` 与 `--allow-real-reduction` 必须成对且与 `--read-only` 互斥，否则启动前 fail-closed（`parser.error` exit 2 / `ValueError`）；仅显式路径惰性构造 `RealModelAdapter`，构造失败即启动失败，**不回退 mock**。health 与 `launch_options` 新增 reducer 侧脱敏字段（不含 provider 条目名/凭据/endpoint）。`run_service.describe()` 增加 `reduction_adapter_configured / reduction_adapter / reduction_adapter_is_mock / reduction_real_model_enabled / reduction_adapter_model / allow_real_reduction / reduction_adapter_default`。
2. **LT-21B 回放回填真值修复**：回放完成 / 回放结果非法 / 回放适配器异常三条分支不再用 replay 元数据覆盖根 manifest 的 `real_model_called`，改为与 reducer 阶段值合并（OR）；adapter error 不再把已有的 `true` 置回 `false`。replay 块内 `adapter_metadata` 原语义保留。
3. **LT-21C notes 真值修复**：实跑发现 `GET /api/runs/{id}` 的 notes 仍返回创建时按 mock 路径生成的旧文本（“No real LLM/model call … mock output”）。改为 `get_run` 通过 `_result_notes(flags, view)` 动态生成；真实模型 run 创建时也会重写 `manifest.notes` 为真值文本。

### 测试

命令：`python -X utf8 -B -m unittest tests.test_platform_api tests.test_platform_lt16a_llm_adapter tests.test_platform_reducer tests.test_platform_lt11c tests.test_platform_replay_jobs tests.test_platform_lt15c_lock_readonly tests.test_platform_lt21_real_reduction`

- 结果：**Ran 150 tests … OK**（LT-21 新增 14 例：默认 mock 不加载 `llm_model_adapter`、未授权/错配/只读冲突 fail-closed、loopback fake 走通 VALIDATED、HTTP 500/解析失败 fail-closed 不回退、缺配置/缺条目启动失败、provider 条目名不泄漏、回放回填保留真实模型标志、notes 真值）。

## 3. 真实 DS → 5556 → Oracle 结果（4 次独立调用 + 4 次真机回放）

| 运行 | DS 调用（`call_id`） | tokens（prompt/completion） | 延迟 | keep | 确定性校验 | 回放结果 / Oracle | `replay-result-1.json` SHA-256 |
|---|---|---|---|---|---|---|---|
| `lt21_real_ds_5556_smoke_v1`（单次冒烟） | `llmcall-7231314d780d` | 10118 / 134 | 1305 ms | 6（14–19） | 9/9 PASS | COMPLETED / **TARGET_VIOLATION** / true | `10b56afc…9cd8c011` |
| `lt21_real_ds_5556_v2`（连续复跑 #2） | `llmcall-9c44bf11fcf9` | 10118 / 132 | 1190 ms | 6（14–19） | 9/9 PASS | COMPLETED / **TARGET_VIOLATION** / true | `2729fff0…958d0f5a6` |
| `lt21_real_ds_5556_v3`（LT-21B 后确认） | `llmcall-80238035b30d` | 10118 / 133 | 1356 ms | 6（14–19） | 9/9 PASS | COMPLETED / **TARGET_VIOLATION** / true | `6d428de0…e42cd72c` |
| `lt21_real_ds_5556_v4`（LT-21B+21C 后最终确认） | `llmcall-86713afa1ecd` | 10118 / 134 | 1429 ms | 6（14–19） | 9/9 PASS | COMPLETED / **TARGET_VIOLATION** / true | `4d59c8b7…3e1d9671` |

4 次共同事实：

- 候选：`keep = [wiki_rename_tutorial_r1_v1-line-000014 … line-000019]`，`mock=false`、`adapter.kind=real-model`、`adapter.model=deepseek-chat`、`adapter.provider=external-config`；`candidate_keep.json` 的 `rationale` 说明选的是最小失败轮 `pbt-02`（起点边界、两次命名对话框点击、含 `<` 的 `setText` 输入、确认点击、失败边界）。4 次提取出的 `candidate.jsonl` 字节一致：SHA-256 `93f177068690a86911018218991f0e985644ca3825fd93f1a12b0e7952ba4f00`（1472 B，与 Oracle 结果内 `candidate_trace_sha256` 一致）。
- 回放：仅 `emulator-5556` 干净重置（profile hash `4fdfdbd83dcfb8f78e6e8b2b75de8b96ee395f93e58178dac4257dc238b37eb0`），`execution_status=COMPLETED`、`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`；违规证据 `TITLE_TRUNCATED_PREFIX`，事件 `wiki_rename_tutorial_r1_v1-line-000019`，`pbt-02`，step 19，expected `:xXL<2+-`，observed `:xXL`；`replay-result-1.json` 7/7 校验（schema/identity/execution_oracle_target/evidence/request_binding/hashes/counts）全 PASS。
- 清理：4 次均 `clean=true`、`ime_restored=true`、`adb_serials=[]`、`target_port_in_use=false`、`port_5554_in_use=false`；回放后无 emulator 进程、5554/5556 端口均未监听。
- 独立 Oracle 证据：`runs/<run_id>__device/oracle_result.json` 与 `runs/<run_id>/replay-result-1.json`。

### 关键哈希（详细见证据 JSON）

- `platform/LT-21_REAL_DS_5556_EVIDENCE.json`：汇总 4 次运行、代码/备份哈希、health 快照、泄漏扫描
- 最终确认 run `lt21_real_ds_5556_v4`：`manifest.json` `51179e816a96ca5f4fd4a087b43d5f3d3f50e3d4392d2e82eceacc6a1926456f`；`oracle_result.json` `2576331da64f1aa1a34738e9c75c3b5a83d91e4f4d06dd1a9b322e780e5b2a11`
- 后端当前 PID 120304，health：`reduction_adapter_configured=true`、`reduction_real_model_enabled=true`、`reduction_adapter_model=deepseek-chat`、`reduction_adapter={name:real-model-adapter, kind:real-model, provider:external-config, model:deepseek-chat, mock:false}`

## 4. 实跑中发现并修复的真值缺陷（如实披露）

1. **LT-21B（已修，已回归）**：`smoke_v1` 与 `v2` 在回放完成回填后，根 `manifest.json` 的 `real_model_called` 被 replay 元数据（`false`）覆盖，导致 `GET /api/runs/{id}` 一度显示 `real_model_called=false`（尽管 `mock=false`、`candidate.adapter.mock=false`、`reducer_model_call.json` 完整存在）。修复后 `v3`/`v4` 最终 manifest 均为 `mock=false, real_model_called=true`。`v1`/`v2` 历史产物保持不可变，其真实模型调用由 `reducer_model_call.json`（call_id/HTTP 200/usage/model）与 `manifest.mock=false` 证明；未事后改写历史证据。
2. **LT-21C（已修，已回归）**：`v1`–`v3` 的 `manifest.notes` 仍是创建时按 mock 路径写入的旧文本（“No real LLM/model call … mock output”）。修复后 `GET /api/runs/{id}` 动态生成真值 notes，且新 run 的 `manifest.notes` 同步为真值文本。`v3` 的 manifest `notes` 字段保留历史文本（其余字段均为真值），`v4` 全部一致。

## 5. 泄漏扫描与隔离核验

- 扫描对象：4 个 run 目录全部文本产物（排除 Android IME `dumpsys_input_method.txt` 这类系统转储，其中出现的 `api_key` 字样为系统字段名）、`runs/<run_id>__device`、后端 stdout/stderr 日志。
- 结果：`--reduction-provider`、`--provider deepseek`、`"provider":"deepseek"`、`sk-*`、`base_url`、`api_key`、`Authorization:` 均 0 命中；仅按设计记录模型名 `deepseek-chat` / `deepseek-flash`。
- 5554：无 emulator 进程、无 adb 设备、无监听端口；LT-21 期间未对该端口执行任何操作。

## 6. 未做/后续

- Qwen 未接入、未调用（按要求待 DS 路打通后再议）。
- 根 manifest 里的历史 `notes`（`v1`–`v3`）与 `real_model_called`（`v1`/`v2`）缺陷按“不改历史 runs”原则保持原样，以本回执与 LT-21B/21C 记录为准。
- 后端当前以显式 DeepSeek 真实模型 opt-in 运行在 127.0.0.1:8000（PID 120304）；如需回到默认 mock，用不带 `--reduction-adapter real-model --allow-real-reduction` 的原命令重启即可（缺省仍为 mock）。