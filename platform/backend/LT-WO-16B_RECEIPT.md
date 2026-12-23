# LT-WO-16B 回执：两次授权真实 LLM reducer 调用（模型 A → 模型 B）

- **工单**：LT-WO-16B —— 收到 LT-16A 验收通过 + 司令部明确授权后，执行两次真实 reducer 调用（模型 A `deepseek-v4.1-flash-1214`、模型 B `qwen-max`，授权 provider 条目仅用于命令行选择且**不记录条目名**），按 A → B 顺序，每次恰好 1 次调用，共 2 次；无重试、无自动降级、无模型替代；不改代码、不启动设备/Replayer。
- **回执时间**：2026-12-18（Asia/Shanghai）
- **结论**：**PASS（2/2 授权调用完成，A、B 均有效候选且确定性校验 9/9 PASS；无重试/降级/替代；无代码/设备/历史 run 改动；无密钥/认证头/配置原文/真实 endpoint/错误响应体/provider 条目名泄露）。**
- **D10 第 5 项（先给明确答案）**：按《LLM-TR_10个工作日工作计划_v1_20261217.md》D10 验收清单原文，**D10 第 5 项是 Oracle 项**（“Oracle 是否给出具体 observed/expected/step/context？是否至少有一个负对照？”）。**LT-16B 的两次模型结果不满足、也不涉及 D10 第 5 项**：本单只调用 reducer 模型，未运行 AVD/Replayer/Oracle，未产生任何 Oracle 判定或负对照，因此**不能**用模型候选结果声称满足 D10-5。若司令部所指“第 5 项”实际是“至少 2 个模型”的多模型要求，则对应工作计划 **D10 第 3 项**，本次两次真实模型调用**满足**该项（详见 §6）。
- **交付物哈希**（完整逐文件清单见 [LT-WO-16B_FILE_HASHES.json](<LLM-TR/platform/backend/LT-WO-16B_FILE_HASHES.json>)；本回执自身哈希在该清单与最终答复中给出）：

| 交付物 | 字节 | MD5 | SHA-256 |
|---|---|---|---|
| [LT-WO-16B_EVIDENCE.json](<LLM-TR/platform/backend/LT-WO-16B_EVIDENCE.json>) | 36,701 | `f7e2eea1cc3a62bb68b9959bfc25ee6e` | `3f31c479fb2af4c0f0717f327dec8f233571f9413f36a8c4f7e8d1b17fa64521` |
| `runs/lt16b_model_a_v1/`（5 文件） | 30,537 | — | tree `2a4ed64301687e217a00a6722caef9b35bad423c6797f13da362cf868166a3f8` |
| `runs/lt16b_model_b_v1/`（5 文件） | 28,230 | — | tree `80d65a6ac4b0a1b784feb04996d7511d353ff0e5674d7111f4fd2599c2656189` |

> 本回执自身不嵌入自身哈希；`LT-WO-16B_FILE_HASHES.json` 记录本回执、证据、两个 run 目录全部 10 个产物、未改代码哈希、既有资产与最终状态；本回执哈希见该清单与最终答复。

---

## 1. 授权、参数与执行合规

| 项目 | 执行情况 |
|---|---|
| 启动条件 | LT-16A 回执验收通过（司令部明确）；司令部明确授权 2 次真实调用；已收到模型 A/B 条目与模型名、次数、参数、顺序与输出目录 |
| 模型 A | `deepseek-v4.1-flash-1214`；授权调用 **1 次**；实际调用 **1 次**；输出 `runs/lt16b_model_a_v1/` |
| 模型 B | `qwen-max`；授权调用 **1 次**；实际调用 **1 次**；输出 `runs/lt16b_model_b_v1/` |
| 授权 provider 条目 | 仅用于命令行 `--provider` 选择；**按授权未写入 runs/、README、回执、日志、证据**；所有记录中 adapter provider 仅为泛化 `external-config` |
| 总调用数 / 预算 | 授权最多 2 次；实际恰好 **2 次**；剩余 0；无第三次调用 |
| 执行顺序 | **A 先 B 后**（A 完成 15:20:47.394 后，B 于 15:20:57.963 开始） |
| 重试 / 自动降级 / 替代 | **0 / 0 / 0**；A、B 各自独立调用，未用任一模型结果替代另一模型 |
| 参数 | `temperature=0`；`max_tokens=4096`；`timeout=180 s`（均未在命令行覆写，按配置默认；preflight 已确认生效值）；`--adapter real-model --allow-real-model --config-source providers-file` |
| 输入 | 复用 `runs/graph_smoke_v1/graph.json`（SHA-256 `4121c5f2…db3d`）、冻结 prompt（`reducer-prompt-v1`，SHA-256 `fb9718c6…b69c`，与基线 `runs/graph_smoke_v1/reducer_prompt.txt` 逐字节相同）、确定性校验器 |
| 输出 | 新目录 `runs/lt16b_model_a_v1/`、`runs/lt16b_model_b_v1/`；未覆盖任何既有 run |
| 代码/设备 | **未改任何代码/测试/README/契约/设备/Replayer/web**；未启动 AVD/设备/Replayer/后端服务；未启动新测试 |
| 配置兼容 | 两次调用均 HTTP 200、`finish_reason=stop`、usage 完整、严格 JSON 解析成功；**未发现真实 provider 兼容缺陷**，未触发停住请示条件 |
| preflight | 授权后仅做配置内存加载预检：**0 次网络调用**；确认两模型条目可加载、temperature/max_tokens/timeout 生效值、HTTPS endpoint 形态；未打印/落盘凭据、endpoint、路径或条目名 |

### 1.1 执行时间线与调用次数（本地 +08:00 / UTC）

| 步骤 | 本地时间 | UTC | 说明 |
|---|---|---|---|
| A 启动 | 15:20:23 | 07:20:23.884Z | reducer CLI 进程启动；adapter `started_at` 07:20:23.884Z |
| A 结束 | 15:20:47 | 07:20:47.394Z | `latency_ms=23510`；命令 wall 24.2 s；exit 0 |
| B 启动 | 15:20:57 | 07:20:57.963Z | A 完成后启动；B 的 `started_at` 07:20:57.963Z |
| B 结束 | 15:21:02 | 07:21:02.547Z | `latency_ms=4584`；命令 wall 5.3 s；exit 0 |

- 实际命令执行 2 次（A 1 次、B 1 次），每次命令恰好产生 1 条 call 记录且 `request.attempt=1`；**记录到的 transport 尝试总数 = 2**；无重试/二次请求；两命令 stderr 均为空。
- 调用计数核对：授权 2 = 已执行 2（A 1 + B 1）；输出目录仅新增 2 个；无其他新 run / call 记录。
- 说明：授权 provider 条目名仅出现在命令行选择中；本回执与证据记录命令模板时使用 `<authorized-provider-entry>` 占位符，**不记录条目名**。

## 2. 模型 A 结果（`deepseek-v4.1-flash-1214`）

- **调用次数**：1（`attempt=1`，无重试）；`call_id=llmcall-08f6beec428f`；`response_id=b6ed4eae-19e9-933d-988e-ca959c8588ed`；`response_model=deepseek-v4.1-flash-1214`。
- **HTTP / 状态**：HTTP **200**；call `status=ok`；`error=null`；`finish_reason=stop`；`truncated=false`；redaction `applied=false, count=0`。
- **Token 用量**：prompt **6,992**、completion **2,982**、total **9,974**（`usage.available=true`）。
- **耗时**：**23,510 ms**（adapter `latency_ms`；命令 wall 24.2 s；UTC 07:20:23.884Z → 07:20:47.394Z）。
- **解析**：`parse.ok=true`、`format=raw_json_object`、`error=null`；raw 为合法 JSON object（369 B）。
- **keep 列表（6 事件，源行 33–38；丢弃 64/70）**：
  1. `wiki_rename102_v2-line-000033`（ScriptInfo / round_start / pbt-03）
  2. `wiki_rename102_v2-line-000034`
  3. `wiki_rename102_v2-line-000035`
  4. `wiki_rename102_v2-line-000036`（Script / key_input / setText / pbt-03）
  5. `wiki_rename102_v2-line-000037`
  6. `wiki_rename102_v2-line-000038`（ScriptInfo / fail_boundary / pbt-03）
- **校验**：`valid=true`、`status=PASS`、`errors=[]`；9/9 checks PASS（parse/context/non_empty/out_of_bounds/duplicates/order/anchors/action_guard/pbt_boundary_guard）；锚点 3/3 存在；`kept_action_count=4`；pbt-03 边界标记 33/38 保留；`unbounded_pbt_rounds=[]`；`scope` 注明发生过真实模型调用、无 replay/Oracle/设备操作。
- **raw response 原文**（369 B）：
  ```json
  {"keep":["wiki_rename102_v2-line-000033","wiki_rename102_v2-line-000034","wiki_rename102_v2-line-000035","wiki_rename102_v2-line-000036","wiki_rename102_v2-line-000037","wiki_rename102_v2-line-000038"],"rationale":"Keeps the pbt-03 round boundaries and the complete rename input sequence needed to reproduce the truncated-title failure with the problematic '<' input."}
  ```
- **产物（5/5 齐全）**：

| 文件 | 字节 | MD5 | SHA-256 |
|---|---|---|---|
| `reducer_prompt.txt` | 22,683 | `281ee0dfb5c82024a6644b0d2a3a7e44` | `fb9718c6026a5f669741ed7d144caf9d1f9db2fbe97a67d635d3f4155497b69c` |
| `reducer_raw_response.txt` | 369 | `563b91e25324f5c9df05b0e93c19774b` | `c95a866d77ea65e039e6f1b4c195df48cad62ea916d570c7fe8238bfc7bdb87b` |
| `reducer_model_call.json` | 2,189 | `4e3989c22c599732483362d4ce49cd82` | `19cd089cdcae21ac7303fc9f6480763a8e2ae264ddfaa1a79ecf560a2d7a98f0` |
| `candidate_keep.json` | 1,662 | `20348d4be23e341b5635c69cfc62e22d` | `23dd8649cea46783eb2975277990223cc34f92753c66c2a17e1fbb753aa13b20` |
| `validation.json` | 4,824 | `e58f6b1c523881af9eed16f0ea05d61b` | `234af69d0f1c5a28daebfe34ce3695608b4a575fcf03a2105c88f8fd9d1c5721` |

- 交叉一致性：call 记录中的 candidate/validation/raw 字节数与哈希均与文件一致；`model_call.call_id` 与 candidate 一致；`mock=false`、`mock_run=false`；`model_call_file=reducer_model_call.json`；prompt/graph 哈希与基线一致。

## 3. 模型 B 结果（`qwen-max`）

- **调用次数**：1（`attempt=1`，无重试）；`call_id=llmcall-760e21e379f0`；`response_id=chatcmpl-56ec2614-dfee-9884-bd48-8096d79604c6`；`response_model=qwen-max`。
- **HTTP / 状态**：HTTP **200**；call `status=ok`；`error=null`；`finish_reason=stop`；`truncated=false`；redaction `applied=false, count=0`。
- **Token 用量**：prompt **7,788**、completion **99**、total **7,887**（`usage.available=true`）。
- **耗时**：**4,584 ms**（adapter `latency_ms`；命令 wall 5.3 s；UTC 07:20:57.963Z → 07:21:02.547Z）。
- **解析**：`parse.ok=true`、`format=raw_json_object`、`error=null`；raw 为合法 JSON object（323 B）。
- **keep 列表（3 事件，源行 33/36/38；丢弃 67/70）**：
  1. `wiki_rename102_v2-line-000033`（ScriptInfo / round_start / pbt-03）
  2. `wiki_rename102_v2-line-000036`（Script / key_input / setText / pbt-03）
  3. `wiki_rename102_v2-line-000038`（ScriptInfo / fail_boundary / pbt-03）
- **校验**：`valid=true`、`status=PASS`、`errors=[]`；9/9 checks PASS；锚点 3/3 存在；`kept_action_count=1`；pbt-03 边界标记 33/38 保留；`unbounded_pbt_rounds=[]`；`scope` 同上。
- **raw response 原文**（323 B）：
  ```json
  {"keep": ["wiki_rename102_v2-line-000033", "wiki_rename102_v2-line-000036", "wiki_rename102_v2-line-000038"], "rationale": "The key_input event and the fail_boundary event are required to reproduce the bug. The round_start event is included as it is a required anchor and provides the necessary context for the PBT round."}
  ```
- **产物（5/5 齐全）**：

| 文件 | 字节 | MD5 | SHA-256 |
|---|---|---|---|
| `reducer_prompt.txt` | 22,683 | `281ee0dfb5c82024a6644b0d2a3a7e44` | `fb9718c6026a5f669741ed7d144caf9d1f9db2fbe97a67d635d3f4155497b69c` |
| `reducer_raw_response.txt` | 323 | `cbf707936baf2d03992976025fab719c` | `707826605b151707a4d5f16b1e2b2a5efc05fbbf35882041819efa9c0888a003` |
| `reducer_model_call.json` | 2,131 | `3074c1e191e38a89d6a21cd150f5ceca` | `dbc9b2b537ca7d9a87410c275e47284088660311dc4b862e07601e4b66b29296` |
| `candidate_keep.json` | 1,561 | `a4549d2621fb65168d6df432603b3965` | `167bdb88b338727a701fc14f28f13d14e6693ebeb3504aa1edb651f58a9bb26b` |
| `validation.json` | 4,532 | `51341dd6f307b02af9da30e2afc2be49` | `58a4668179fddc43a306ce8f0d9750b9ab084467a23ee528763afed5bcd66a56` |

- 交叉一致性、mock=false、prompt/graph 哈希同 A；A/B prompt 文件逐字节相同（`fb9718c6…`）。

## 4. 模型对比与总账

| 维度 | 模型 A | 模型 B |
|---|---|---|
| 模型名 | `deepseek-v4.1-flash-1214` | `qwen-max` |
| 调用次数 / attempt | 1 / 1 | 1 / 1 |
| keep 数量 / 源行 | 6（33–38） | 3（33、36、38） |
| keep 策略 | 保留完整 pbt-03 轮 + 全部锚点（4 个动作事件） | 仅保留 3 个锚点（1 个动作事件，36 setText） |
| 校验 | PASS（9/9） | PASS（9/9） |
| prompt / completion / total tokens | 6,992 / 2,982 / **9,974** | 7,788 / 99 / **7,887** |
| adapter 耗时 / 命令 wall | 23,510 ms / 24.2 s | 4,584 ms / 5.3 s |
| HTTP / finish | 200 / stop（未截断） | 200 / stop（未截断） |
| 解析 | JSON object 成功 | JSON object 成功 |
| 原始响应字节 | 369 | 323 |
| call_id | `llmcall-08f6beec428f` | `llmcall-760e21e379f0` |

- **合计**：调用 **2/2**、transport 尝试 **2**、重试 **0**、降级/替代 **0**；prompt tokens 14,780、completion tokens 3,081、total **17,861**；adapter 耗时合计 **28,094 ms**；有效候选 **2/2**，无效 **0/2**。
- A、B 均保留锚点 33/36/38；A 额外保留 34/35/37；两者均通过动作与 PBT 边界护栏；两候选均真实来自各自模型响应，**未补造、未替代、未重跑**。

## 5. D10 第 5 项 / 第 3 项明确说明（不误称 Oracle）

依据《LLM-TR_10个工作日工作计划_v1_20261217.md》第 4 节 D10 验收清单（第 118–126 行）：

| 工作计划 D10 项 | 原文 | LT-16B 两次模型结果是否满足 | 说明 |
|---|---|---|---|
| **第 5 项** | “Oracle 是否给出具体 observed/expected/step/context？是否至少有一个负对照？” | **否 / 不涉及** | LT-16B 仅执行 reducer 模型调用；**未运行 AVD/设备/Replayer/Oracle**，未产生任何 `replay-result-1`、Oracle 五态、observed/expected/step/context 或负对照；因此两次模型结果**不能**用来声称满足 D10 第 5 项。D10-5 须依据既有独立 Oracle 正例与负对照证据单独核对；LT-16B 未重跑、未修改任何既有 Oracle run（如 `lt15_repeat_real_v3`、`lt13_device_replay_v81_negative_v1` 等保持原样）。 |
| **第 3 项** | “至少 2 个模型的候选 keep 是否记录 token、耗时、原始响应与校验结果？” | **是（满足）** | 两个真实模型各 1 次调用；均记录候选 keep、token 用量、耗时、原始响应、candidate/validation 与校验结果；两者均 PASS；候选不同（A 6 事件 vs B 3 锚点）。 |
| 编号映射 | — | — | 若司令部“D10 第 5 项”的口径实际指“至少 2 个模型”的多模型要求，则该要求对应工作计划 **D10 第 3 项**，本单**满足**；若指工作计划第 5 项 Oracle 负对照，则本单**不满足/不涉及**。两处同时如实列出，避免把模型候选结果误当 Oracle 证据。 |

- 未新增/修改任何 Oracle run、设备证据或负对照；未把模型候选标为 `TARGET_VIOLATION`/`PRECONDITION_MISSING` 等 Oracle 结论；candidate `note` 明确写“Real model adapter output; model decision, NOT a replay/Oracle verdict”。

## 6. 安全、脱敏与泄露扫描

- **未落盘/未打印**：授权 provider 条目名（仅命令行选择）、API key/凭据、认证头、配置原文、真实 endpoint/host、错误响应体、请求头均不写入两个 run 目录、回执、证据、哈希清单或日志。
- **模型名**：按要求记录 `deepseek-v4.1-flash-1214` 与 `qwen-max`（模型 B 的授权模型名）；**provider 条目名本身独立出现次数 = 0**（独立扫描确认；仅命令行选择使用）。
- **调用记录白名单**：adapter 元数据 `provider="external-config"`（泛化）；`config_source="providers-file"`、`transport="urllib-http"`；无配置路径、无 endpoint、无 header、无 key；`error=null`（两次 HTTP 200，无错误路径）；`redaction={applied:false,count:0}`。
- **扫描结果**（在内存中加载授权配置值做比对，不输出值）：
  - 两个 run 目录全部 10 文件：授权配置的凭据值 / endpoint / host 命中 **0**；认证头、凭据字段赋值、错误响应字段、配置路径、`--provider` 参数、provider 条目名独立出现、key-like token 命中均 **0**（逐文件 `leak_clean=true`）。
  - LT-16B 回执/证据/哈希清单：同上扫描命中 **0**；仅模型名 `qwen-max` 出现（授权要求记录的模型名），provider 条目名独立出现 **0**。
  - 错误响应体：两次均 HTTP 200 / `error=null`，无错误响应体进入任何产物；未发生回退/重试。
  - 原始响应与 rationale 均合法、无凭据/endpoint/provider 条目名；未触发自动脱敏（`redaction.applied=false`）。
- **无 key 写入仓库**：本单未写入任何真实凭据、配置原文或 endpoint；未修改任何配置文件；未读取/修改其他外部文件；preflight 仅在内存中加载配置。
- **命中 0 的语义**：扫描在内存中用实际配置值比对；报告仅记录类别与计数，不记录命中值。

## 7. 环境、既有资产与并发披露

- **调用后环境**（15:23:35 检查）：`runs/` 26 目录（原 24 + A/B）；staging 0；backend/tests `__pycache__` 无；8000/8001/5554 无监听；无 python/emulator/qemu/replayer 残留进程；`adb devices` 空；仓库根锁文件未动（450 B，SHA-256 `d8acf78a…`，与 LT-15D 相同，未在持锁时删除）。
- **既有 24 runs 未改**：全部 24 个旧 run 的关键文件哈希与 LT-16A 终态逐字节一致；7 个关键 run（A/B/C 及 device、LT-13）全量树哈希一致；无 staging、无覆盖。
- **受保护资产未改**：`uploads/`（499）、`contracts/`、`packages/`、`experiments/`、`agentic_replayer/`、`platform/device/`、冻结 Replayer v8.1（`eb226d00…`）、锁文件均与 LT-16A 终态一致。
- **代码/测试/README 未改**：`llm_model_adapter.py`、`reducer.py`、`offline_dry_run.py`、`run_service.py`、`README.md`、`test_platform_lt16a_llm_adapter.py`、`test_platform_reducer.py` 的 SHA-256 全部与 LT-16A 交付哈希一致（见哈希清单）；**无备份需要**（本单未修改既有文件）。
- **并发工单披露（非本单改动）**：
  - LT-16A 终态文档：LT-16A 在其 post 快照后完成 `LT-WO-16A_EVIDENCE.json`/`LT-WO-16A_RECEIPT.md` 定稿并新增 `LT-WO-16A_FILE_HASHES.json`；当前三者哈希仍与 LT-16A 清单一致（已复核），非 LT-16B 改动。
  - LT-17B / LT-17 并发：在 LT-16A 终态至本单调用后快照之间，`web/` 有 117 个新增（含 LT-17B 自带 `.bak_lt17b_pre_*` 备份）+ 3 个修改（`dist/index.html`、`src/pages/index/index.vue`、`src/pages/runs/detail.vue`），`tests/` 有 3 个新增（`test_web_lt17b.py` 及 2 个备份）+ 2 个修改（`test_web_lt14.py`、`test_web_lt15e.py`）；均为其他工单并发改动，**非 LT-16B**；本单未触碰 web/tests。`platform/device/` 无变化。
  - 后端除上述 LT-16A 文档定稿外无其他变化；LT-16B 未改任何后端代码/文档（除本单三份新文档）。
- **本单实际新增**：`runs/lt16b_model_a_v1/`（5 文件）、`runs/lt16b_model_b_v1/`（5 文件）、`platform/backend/LT-WO-16B_RECEIPT.md`、`LT-WO-16B_EVIDENCE.json`、`LT-WO-16B_FILE_HASHES.json`。**无既有文件被修改，无备份，无日志/临时文件落入仓库**（命令 stdout/stderr 仅临时目录，未复制入库；证据直接引用 run 产物与调用记录）。
- **未执行**：真实调用仅上述 2 次；未重试/未补采/未第三次调用；未运行测试/设备/Replayer/Oracle/后端服务；未修改 README（LT-16A README 的 LT-16B 待命说明由本回执更新状态，不改动 README 哈希）。

## 8. 可复现命令（已执行 2 次；不得在无新授权时重跑）

```powershell
cd D:\KEA\LLM-TR

# 模型 A（15:20:23–15:20:47 +08:00；exit 0；恰好 1 次）
py -3.9 -B platform\backend\reducer.py `
  --graph runs\graph_smoke_v1\graph.json `
  --out-dir runs\lt16b_model_a_v1 `
  --adapter real-model --allow-real-model `
  --config-source providers-file `
  --provider <authorized-provider-entry> `
  --model deepseek-v4.1-flash-1214 `
  --temperature 0

# 模型 B（15:20:57–15:21:02 +08:00；exit 0；恰好 1 次）
py -3.9 -B platform\backend\reducer.py `
  --graph runs\graph_smoke_v1\graph.json `
  --out-dir runs\lt16b_model_b_v1 `
  --adapter real-model --allow-real-model `
  --config-source providers-file `
  --provider <authorized-provider-entry> `
  --model qwen-max `
  --temperature 0
```

- 上述 `<authorized-provider-entry>` 在实际执行时对应司令部授权条目；**按授权，本回执/证据/日志/README/run 产物不记录该条目名**，仅用于命令行选择。
- `max_tokens`/`timeout` 未在命令行传入，采用配置默认（preflight 确认生效值 `max_tokens=4096`、`timeout=180`）；`temperature=0` 显式固定；`--adapter real-model --allow-real-model --config-source providers-file` 为 LT-16A 显式双重 opt-in 路径。
- 本授权 2 次调用已全部消耗（2/2）；**无新授权不得重跑/补采/追加调用**。

## 9. 结论与后续

1. **LT-WO-16B 执行完成（PASS）**：2/2 授权真实调用完成（A `deepseek-v4.1-flash-1214` → B `qwen-max`）；两次均 HTTP 200、stop、usage 完整、严格 JSON 解析成功、确定性校验 9/9 PASS；keep A=6（33–38）/B=3（33、36、38）；token 9,974/7,887；耗时 23,510/4,584 ms。
2. **合规**：A/B 各恰好 1 次，无重试、无降级、无替代、无第三次调用；无代码/README/测试/设备/Replayer/历史 run/契约/web 改动；无密钥/认证头/配置原文/真实 endpoint/错误响应体/provider 条目名写入任何产物或文档（扫描命中 0）。
3. **D10 说明**：按工作计划清单，**D10 第 5 项（Oracle）不被两次模型结果满足/涉及**；多模型要求是 **D10 第 3 项，已满足**。若司令部采用不同编号，请按 §5 映射采用对应结论；不以模型结果冒充 Oracle 证据。
4. **边界**：本单只完成 reducer 层的两次真实模型候选调用；未做 Replay/Oracle/设备验证，未把模型候选当作缺陷复现结论；模型 A/B 候选差异（完整轮 vs 仅锚点）可供 D10 汇总参考；本授权预算已用尽（2/2），后续如需追加模型/重跑须另获司令部明确授权。
5. **交付物**：本回执、`LT-WO-16B_EVIDENCE.json`、`LT-WO-16B_FILE_HASHES.json`、两个 run 目录 10 个产物；最终环境干净（无残留进程/新 pycache/staging；既有资产与锁未动）。**等待司令部验收与 D10 汇总。**
