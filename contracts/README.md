# LLM-TR 契约 v1（D1 冻结）

- 冻结工单：LT-WO-01（【工兵】甲，周期 D1 = 2026-12-18；实际执行 2026-12-17）
- 位置：`D:\KEA\LLM-TR\contracts\`
- 规范：JSON Schema Draft 2020-12，UTF-8，对象默认 `additionalProperties: false`（仅 `replay-result-1.errors[]` 项保留扩展字段）
- 状态：**v1 冻结**。破坏性变更必须新增 `*-2.schema.json` 并在 `docs/` 记录，不得静默改字段语义。

## 0. 文件清单

| 文件 | wire `schema_version` | 对应产物 | 说明 |
|---|---|---|---|
| `trace-event-1.schema.json` | `ar-event-1` | `normalized.jsonl` 的单行事件 | 字段逐字沿用 `agentic_replayer/trace_schema.py`，不新增顶层字段名 |
| `graph-1.schema.json` | `graph-1` | `graph.json` | 节点/显式边/自环/访问次数/事件→状态映射/覆盖率 |
| `device-profile-1.schema.json` | `device-profile-1` | `device_profile.json` | 冻结设备身份与屏幕参数，含 `profile_hash` |
| `replay-result-1.schema.json` | `replay-result-1` | `result.json` | 执行状态 + Oracle 状态 + 证据路径 + 版本与哈希 |

> `trace-event-1` 是契约文件/契约版本名；其 `schema_version` wire 值保持 `ar-event-1`，原因见 §1。其余三份新契约的 wire 值与契约名一致。

## 1. `trace-event-1`（单条规范化事件）

### 1.1 字段来源

顶层 11 个字段与 `agentic_replayer/trace_schema.py` 的 `EVENT_FIELDS` 完全一致，顺序与名称均未改动：
`schema_version`、`event_id`、`source_line_1based`、`source_idx_0based`、`monkey_steps_count`、`pbt_id`、`boundary`、`action`、`payload`、`locator_hints`、`evidence_refs`。

`locator_hints` 固定五键 `resource_id/content_desc/text/class_name/bounds`；`evidence_refs` 固定三键 `pre_xml/post_xml/screenshot`，值均为 string 或 null。

### 1.2 三个索引字段分列（不得合并/改写）

| 字段 | 含义 | 约束 | 样例（源 steps.log 第 4 行） | 样例（源 steps.log 第 24 行） |
|---|---|---|---|---|
| `source_line_1based` | 源 `steps.log` 物理行号（1 起） | integer ≥ 1 | 4 | 24 |
| `source_idx_0based` | 源 `steps.log` 事件序号（0 起） | integer ≥ 0 | 3 | 23 |
| `monkey_steps_count` | Kea2 `MonkeyStepsCount`（Monkey 步计数器，非行号/序号） | integer ≥ 0 | 4 | 18 |

第 24 行是 PBT 轮内的 Script 事件：`source_line_1based=24`、`source_idx_0based=23`、`monkey_steps_count=18`，三者不相等，必须各存一列。`monkey_steps_count=0` 允许用于首个 Monkey 步之前的标记。

### 1.3 `schema_version` 保持 `ar-event-1`

`agentic_replayer.trace_schema.EVENT_SCHEMA`、现有 `normalized.jsonl`（70 条，sha256 `21bf1d6d...`）与 P0 校验器均使用 `ar-event-1`。若把 wire 值改成 `trace-event-1`，必须同时改 `agentic_replayer/` 与 `experiments/`，而 D1 工单禁止修改这两个目录。因此 v1 冻结为：**契约 id = `trace-event-1`，wire `schema_version` = `ar-event-1`**。详见 §6 待裁决项 1。

### 1.4 条件规则（与现有 P0 行为对齐并覆盖真实规范化数据）

- `boundary` ∈ `action / pbt_start / pbt_pass / pbt_fail`。
- `boundary != action`（PBT 边界标记）：`action` 必须为 `null`，`payload` 必须为 `{}`。
- `boundary = action`：`action` 为非空字符串；`payload` 为 object，并按动作名收紧：
  - `setText`：`{"text": string}`（仅 `text` 键）；
  - `click`：`{}`（Monkey click，P0 可执行）或 `{"jsonrpc_params": [number, ...]}`（Script 坐标点击证据，**不可直接当坐标执行**）；
  - `pressKey`：`{"key": string}`；
  - 其他动作：允许 object；wiki 样本中均为 `{}`。
- 动作名不做 enum 白名单：`scroll_left_right`、`long_click`、`back` 等是合法 trace 数据，但 P0 编译会以 `UNSUPPORTED_ACTION` fail-closed；可执行子集见 `trace_compiler.SUPPORTED_ACTIONS`（仅 `click`、`setText`）。

真实样本中 P0 除动作名外还有一处不兼容：10 个 Script `click` 的 `payload` 为 `{"jsonrpc_params": [...]}`，而 P0 要求 `click` 的 `payload` 为空。P1 适配时必须为这些点击定义结构化定位，不得静默执行坐标。

`jsonrpc_params` 在 v1 中限定为非空 `number` 数组（wiki 样本 10 个 Script click：4 个 3 参数含 `1000`，6 个 2 参数）；若未来录制的 Script click 出现非数值参数，需发布 v2 扩展，不在 v1 上放宽。

### 1.5 兼容性核验

`experiments/wiki_rename102_v2/organized/normalized.jsonl` 全部 **70/70** 事件通过本 schema（见 §5 命令）。

## 2. `graph-1`（`graph.json`）

### 2.1 节点（`nodes`）

- **状态签名 `signature`（冻结规范化算法）**：取一帧 XML 中所有元素的非空 `resource-id` 属性值 → 去重 → 按 Unicode 码点升序排序 → 以单个 LF（`\n`）连接、末尾不加换行 → UTF-8 编码 → MD5 → 取小写十六进制前 10 位。空集合的 MD5 前 10 位为 `d41d8cd98f`。
- **`state_id`**：`S01`、`S02`…，按首次观测顺序分配（事件按 `source_line_1based` 升序；同一事件内先 pre 后 post；PBT 标记按其所取边界帧观测）。
- **`resource_id_count`**：上述非空 `resource-id` 去重集合的大小（可为 0）。
- **`first_event`**：最早观测到该状态的事件 `event_id`（pre 或 post 捕获）。
- **`visit_count`（冻结计数口径）**：在 event-level 捕获中观测到该状态的不同 trace 事件数——对 `event_state` 中 `state_id`、`pre_state_id`、`post_state_id` 任一等于该状态的条目按 `event_id` 去重计数；同一事件 pre 与 post 都落在该状态只计 1 次；`boundary_only` / `missing` 事件不计入。`visit_count ≥ 1`。
- 可选 `resource_ids`：排序去重后的 `resource-id` 列表，便于审计签名；出现时长度必须等于 `resource_id_count` 且可复算 `signature`。
- 节点包含所有在 event-level 捕获（pre 或 post）中出现过的状态，因此“只作为首事件 pre 状态出现”的初始状态也会建节点。
- **签名口径的已知限制**：签名只看 `resource-id` 集合，会合并“结构相同、文本不同”的状态。wiki 样本的 54 个 detailed 捕获按本口径只有 12 个唯一签名，且初始帧 `0-…00001.xml` 与 3 个 PBT 结束帧 `18-…00020/21/22.xml` 同为 `cc3bda1eca`（61 个 rid，含 `com.android.systemui` 状态栏节点）；`18-…00019.xml` 因多出 `org.wikipedia.alpha:id/balloon*` 等 6 个节点为 `a48b1609a1`（67 个 rid）；第 19–50 步均为 `5209e4ed61`。因此图只能表达结构/覆盖与转移，**不能**区分初始标题与截断标题，也不能区分 pbt-01 pass 与 pbt-02/03 fail；目标断言必须由独立 Oracle 读取 XML 文本（`item_title`）后判定。若后续要求内容敏感的状态，需发布 graph-2（例如把关键文本纳入签名）而非改 v1 语义。
- 源 `steps.log` 的 70 个事件都没有显式 `stateXml`/`StateXml` 字段；Monkey 的 event-level 映射同 Script 一样，是由 Kea2 命名规则（step + 本地时间戳 + 全局捕获序号）推断的。审计核对了 50/50 Monkey 映射可解析、0 未解决；“50 个 Monkey 有 event-level XML”指映射结果，不表示源事件显式携带 XML 字段。

### 2.2 边与自环（`edges` / `self_loops`）

- 仅当 **event-level action 事件**同时拥有可解析的 pre 状态与 post 状态时，建立一条 `from = pre_state_id` → `to = post_state_id` 的显式转移；`events` 按 `source_line_1based` 升序记录见证事件，`count = len(events)`。
- 按 `(from, to)` 聚合；**自环（`from == to`）保留在 `edges` 中**，并在顶层 `self_loops` 中以 `{state_id, count, events}` 镜像列出（一一对应，可为空数组）。
- PBT 边界标记只有单侧捕获，不建边；Script 动作（`boundary_only`）与 `missing` 事件**不建边**。不得跨过它们把前后状态“补”成一条边，也不得把状态沿用给它们。
- wiki 样本中可建边的事件为 50 个 Monkey 动作（每个都有 pre/post XML）；14 个 Script 动作不产生边。

### 2.3 事件→状态（`event_state`）

- 每个 trace 事件恰好一条，按 `source_line_1based` 升序。
- 必填：`event_id`、`state_id`、`coverage`；可选：`event_type`、`source_line_1based`、`pre_state_id`、`post_state_id`、`pbt_id`。
- `coverage` ∈ `event_level / boundary_only / missing`：
  - `event_level`：有 event-level XML 捕获，`state_id` 必须为合法 `Sxx`；
  - `boundary_only`：无 event-level XML，仅有包裹它的 PBT 起止上下文；`state_id`、`pre_state_id`、`post_state_id` 必须为 `null`；
  - `missing`：无可用 XML 且无边界上下文；三个状态字段均为 `null`。
- `state_id` 语义：event-level action 事件取 **post** 状态（= `post_state_id`）；`pbt_start` 取 start 边界状态（= `pre_state_id`）；`pbt_pass` / `pbt_fail` 取 end 边界状态（= `post_state_id`）。`pre_state_id` / `post_state_id` 暴露节点与边使用的两次捕获观测。

### 2.4 覆盖率（`coverage`）

- 必填三数组：`event_level_events`、`boundary_only_events`、`missing_events`，元素为 `event_id`，各自按 `source_line_1based` 升序、无重复；三者互斥，并集等于全部 `event_state.event_id`。
- 可选 `by_event_type`：按 `Monkey / Script / ScriptInfo` 给出 `{total, event_level, boundary_only, missing}` 计数，用于把“50 个 Monkey 有 event-level XML”与“6 个 ScriptInfo 边界标记也有边界捕获”分开呈现。
- **wiki_rename102_v2 的冻结口径**：
  - 全部 70 事件：`event_level_events` = 56（50 Monkey + 6 ScriptInfo PBT 边界捕获）；`boundary_only_events` = 14（Script 动作）；`missing_events` = 0。
  - 64 个 GUI 动作事件：50 event-level / 14 boundary-only / 0 missing；**0 个 Script 有 event-level XML**；50 个 Monkey 全部有 event-level XML。
- 图构建器（D2–D3）必须显式输出上述覆盖事实；不得伪称“每个事件都有独立控件树”，不得把 boundary-only 事件静默映射到上一帧。
- 本契约在 D1 只冻结语义与 schema，**尚未生成 `graph.json` 实例**；节点数/边数/自环数须在 D2–D3 由真实构建结果给出，不得预填。

## 3. `device-profile-1`（`device_profile.json`）

### 3.1 必填与可选

必填：`schema_version`（=`device-profile-1`）、`device_type`、`avd_name`、`image_id`、`manufacturer`、`model`、`build_fingerprint`、`android_release`、`sdk_int`、`abi`、`width`、`height`、`density`、`locale`、`font_scale`、`profile_hash`。
可选：`snapshot_name`、`timezone`、`rotation`、`emulator_flags`、`device_serial`、`captured_at`、`notes`。`timezone`/`rotation`/`emulator_flags` 用于记录影响回放一致性的设备/启动配置；出现时同样计入 `profile_hash`。

- `device_type` ∈ `avd / physical / other`；wiki 目标应为 `avd`。
- `avd_name` 与 `image_id` 均为必填键：
  - `device_type = avd` 时二者都必须为非空字符串（AVD 名 + 系统镜像 id，例如 `system-images;android-36;google_apis;x86_64`）；
  - 非 AVD 时至少一个非空（`image_id` 可填设备 build/factory image id）。
- `width`/`height` 为物理像素；`density` 为 dpi 整数；`font_scale` 为正数（如 `1.0`）。
- `snapshot_name` 可选；未使用时可为 `null` 或省略。

### 3.2 `profile_hash` 冻结算法

对“去掉 `profile_hash` 成员后的完整 profile 对象”（保留所有已出现的必填/可选字段与显式 `null`），按以下方式规范化后计算小写 SHA-256：

```python
import hashlib, json

profile = json.load(open("device_profile.json", encoding="utf-8"))
payload = {k: v for k, v in profile.items() if k != "profile_hash"}
profile_hash = hashlib.sha256(
    json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
).hexdigest()
assert profile_hash == profile["profile_hash"]
```

任何字段变更（含 `snapshot_name`、`locale`、`font_scale`）都必须重算 `profile_hash`。`replay-result-1.hashes.device_profile_hash` 必须等于该值；回放前 profile 不匹配须 `DEVICE_MISMATCH` fail-closed。

### 3.3 当前缺口（详见 `docs/sample_readiness_v1.md`）

历史包 `manifest.recorded_environment` 仅记录 `device_serial=emulator-5554`、`device_note="Pixel_9, no-window (historical report)"`、`screen_size_in_trace="1080x2424"`、`app_signature_hash_in_reduction_log="1dcabb6a593f00b7"`；尚无 `device_profile.json`，也缺少 `device_type/avd_name/image_id/manufacturer/model/build_fingerprint/android_release/sdk_int/abi/density/locale/font_scale/profile_hash`；`width/height` 仅有 `screen_size_in_trace=1080x2424` 与 XML bounds 佐证（如 `0-…00001.xml` 为 `[0,0][1080,2424]`），不能冒充已冻结 profile。

## 4. `replay-result-1`（`result.json`）

### 4.1 必填/可选字段

必填：`schema_version`（=`replay-result-1`）、`run_id`、`execution_status`、`oracle_status`、`target_reproduced`、`violation_details`、`extra_violations`、`unresolved_events`、`skipped_events`、`evidence`、`versions`、`hashes`。

可选（保留 P0 `ar-result-1` 词汇，便于迁移）：`precondition_missing_events`、`agent_interventions`、`errors`、`input_event_count`、`input_action_count`、`actual_action_count`、`unauthorized_extra_actions`。

- `execution_status` ∈ `COMPLETED / INVALID_TRACE / PRECONDITION_MISSING / EXECUTION_UNRESOLVED / INFRA_ERROR / DEVICE_MISMATCH`。
- `oracle_status` ∈ `TARGET_VIOLATION / NOT_REPRODUCED / PRECONDITION_MISSING / NOT_EVALUABLE`。
- `target_reproduced`：`TARGET_VIOLATION` ↔ `true`；`NOT_REPRODUCED` ↔ `false`；其余为 `null`。
- 非 `COMPLETED` 执行 ⇒ `oracle_status=NOT_EVALUABLE` 且 `target_reproduced=null`。
- `COMPLETED` ⇒ `unresolved_events` 必须为空（有未解决动作不得报 COMPLETED）。
- `TARGET_VIOLATION` ⇒ `violation_details` 至少 1 条；`NOT_REPRODUCED` / `NOT_EVALUABLE` ⇒ `violation_details` 为空；`PRECONDITION_MISSING` 可在 `violation_details` 中记录缺失前置的 observed/expected 证据。
- 每条 violation 必须含 `observed`、`expected`、`step`（1 起 `source_line_1based`）、`context`、`evidence_path`；可选 `code`、`event_id`、`pbt_id`。
- `errors`（可选）同时接受两种形状：`{code, message?, ...}`（trace/adapter/audit 错误，例如 `UNSUPPORTED_ACTION`、`ACTION_AUDIT_VIOLATION`）与 P0 执行器的 `{event_id, reason}`（`reason` 为字符串或 `{code, message, ...}` 对象）；D6–D7 可统一归一化为 `{code}` 形状，但两种都通过校验。
- `skipped_events` 每条含 `event_id`、`reason`，可选 `after_event_id`；禁止静默 skip。
- `evidence`：`run_dir` 必填；`manifest`、`events`、`oracle_result`、`replay_log` 必填；`candidate_trace`、`request`、`device_profile`、`reset_xml`、`xml_dir`、`screenshots_dir`、`files` 可选。除 `run_dir` 外，所有路径均为相对 `run_dir` 的 POSIX 相对路径（无前导 `/`、无 `..`、无盘符、无反斜杠、无 CR/LF），`evidence_path` 同理。
- `versions`：必填 `replayer_version`、`oracle_version`；可选 `platform_version`、`adapter_version`、`oracle_policy`、`reset_policy`、`agent_policy`、`agent_model`、`agent_prompt_version`。
- `hashes`：必填 `candidate_trace_sha256`（实际回放候选 trace 的 SHA-256）、`device_profile_hash`（必须等于 `device-profile-1.profile_hash`）；可选 `source_trace_sha256`（原始 `steps.log`）、`normalized_trace_sha256`、`request_sha256`、`manifest_sha256`、`app_apk_sha256`（回放安装的 APK）、`reset_preset_sha256`（reset 使用的预置库，如 `restart/preset_3lists.db`）、`vc_sha256`（VC/Oracle 规则文件）。
- `evidence.files` 可选列出关键证据文件的 `{path, sha256}`（如 Oracle 观察 XML、违规截图、回放日志）。

### 4.2 五态展示的推导（UI 用，不新增存储字段）

| 展示结论 | 判定条件 |
|---|---|
| `TARGET_VIOLATION` | `execution_status=COMPLETED` 且 `oracle_status=TARGET_VIOLATION`（`target_reproduced=true`） |
| `NOT_REPRODUCED` | `execution_status=COMPLETED` 且 `oracle_status=NOT_REPRODUCED`（`target_reproduced=false`） |
| `PRECONDITION_MISSING` | `execution_status=PRECONDITION_MISSING`（Oracle 未判定），或 `execution_status=COMPLETED` 且 `oracle_status=PRECONDITION_MISSING` |
| `EXECUTION_UNRESOLVED` | `execution_status=EXECUTION_UNRESOLVED` |
| `INFRA_ERROR` | `execution_status` ∈ `INFRA_ERROR / DEVICE_MISMATCH`（建议展示时保留子原因） |
| 输入无效（非五态） | `execution_status=INVALID_TRACE`；显示为 trace 校验失败，不得显示成 `NOT_REPRODUCED` 或目标复现 |
| 未判定 | `execution_status=COMPLETED` 且 `oracle_status=NOT_EVALUABLE`；必须显示“未判定/NOT_EVALUABLE”，不得显示成 `NOT_REPRODUCED` |

> 五态是 `execution_status` + `oracle_status` 的确定性派生；`target_reproduced` 不得单独作为最终结论。

### 4.3 与 P0 旧结果的关系

- P0 `runs/p0-offline-example-r1/result.json` 的 `schema_version` 为 `ar-result-1`，且没有 `evidence`/`versions`/`hashes` 块，**不满足**本契约；D1 未修改 `agentic_replayer/`，旧结果不回填、不冒充新回放。
- D6–D7 适配层必须为新回放产出 `replay-result-1`（P0 的 `violation_details/extra_violations/unresolved_events/skipped_events` 等字段名直接沿用）。
- P0 结果里的扁平 `oracle_version` 在 `replay-result-1` 中迁移为 `versions.oracle_version`，不再保留同义顶层字段；`precondition_missing_events`、`agent_interventions`、`errors`、计数字段仍以可选顶层字段保留。
- **P0 不变量差异（D8 必须扩展）**：P0 `oracle.py` 的 `validated_target_reproduced` 目前接受 `COMPLETED + TARGET_VIOLATION`、`COMPLETED + NOT_REPRODUCED` 与任意执行状态 + `NOT_EVALUABLE`；本契约允许 `COMPLETED + oracle_status=PRECONDITION_MISSING`（`target_reproduced=null`，`violation_details` 可记录缺失前置证据），P0 现有函数会对其抛 `RESULT_INVARIANT_VIOLATION`。D8 的独立 Oracle 与结果组装器必须同步扩展该不变量，不能把该组合误判为非法或把 `target_reproduced` 填成 `false`。
- **P0 `errors[]` 形状差异**：P0 执行器（`executor.py:88-91`）的 `INFRA_ERROR` 条目是 `{event_id, reason}`；本契约 `errors[]` 已同时接受该形状与 `{code}` 形状（见 §4.1），D6–D7 无需为此改 P0。

## 5. 验证命令与结果（2026-12-17 实跑）

项目自带解释器与 `pyproject.toml` 依赖中没有 `jsonschema`/`pydantic`；本机 `D:\Anaconda\python.exe`（3.11.7）已装 `jsonschema 4.19.2`，用于 Draft 2020-12 完整校验。未联网安装任何包。

```powershell
# 1) 四份 schema 可被 Python 加载（项目自带 Python 3.12.14）
& 'C:\Users\Lenovo\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe' -c `
  "import glob,json; fs=sorted(glob.glob('contracts/*.schema.json')); [json.load(open(f,encoding='utf-8')) for f in fs]; print('LOAD OK', len(fs), [f.split('\\')[-1] for f in fs])"
# 实际输出: LOAD OK 4 ['device-profile-1.schema.json', 'graph-1.schema.json', 'replay-result-1.schema.json', 'trace-event-1.schema.json']

# 2) Draft 2020-12 元校验 + 70 条真实规范化事件校验
& 'D:\Anaconda\python.exe' -c `
  "import glob,json,jsonschema; [jsonschema.Draft202012Validator.check_schema(json.load(open(f,encoding='utf-8'))) for f in glob.glob('contracts/*.schema.json')]; print('SCHEMA CHECK OK', len(glob.glob('contracts/*.schema.json'))); s=json.load(open('contracts/trace-event-1.schema.json',encoding='utf-8')); v=jsonschema.Draft202012Validator(s); ev=[json.loads(l) for l in open('experiments/wiki_rename102_v2/organized/normalized.jsonl',encoding='utf-8')]; errs=[e for x in ev for e in v.iter_errors(x)]; print('TRACE EVENTS', len(ev), 'ERRORS', len(errs))"
# 实际输出: SCHEMA CHECK OK 4 ; TRACE EVENTS 70 ERRORS 0
```

- 另用合成自检夹具（**仅 schema 自检，非样本/回放结果**）验证：`graph-1` 正例通过，`boundary_only` 带 `state_id` 被拒、缺 `coverage` 被拒；`device-profile-1` 正例（含可选 `timezone`/`rotation`/`emulator_flags`）通过，缺 `profile_hash`、AVD 缺 `avd_name`、`font_scale=0`、`timezone` 类型错误被拒；`replay-result-1` 的 TARGET_VIOLATION / NOT_REPRODUCED / PRECONDITION_MISSING / NOT_EVALUABLE / EXECUTION_UNRESOLVED / DEVICE_MISMATCH / INVALID_TRACE 正例（含可选 `app_apk_sha256`/`reset_preset_sha256`/`vc_sha256`）通过，`errors[]` 的 `{code}` 与 P0 `{event_id, reason}` 两种形状均通过，8 组跨字段矛盾与路径逃逸负例全部被拒（含 CR/LF 注入）。
- 业务层校验（如 `sum(len(events)) == count`、`self_loops` 与自环边一一对应、`coverage` 三数组与 `event_state` 分区一致、`profile_hash` 复算）无法由 JSON Schema 表达，须由 D2–D3 的 graph builder、D3 的 profile 探测器和 D6–D8 的结果组装器在写盘前断言；这些断言必须在各组件实现时落地。

## 6. 冻结决定与待裁决项

以下为 D1 已按建议冻结、但建议指挥确认的决策；若裁决不同，应发布 v2 或书面修订，不得只改实现不改契约：

1. **`trace-event-1` 的 wire `schema_version` 保持 `ar-event-1`**（兼容现有 `normalized.jsonl` 与 P0 校验器）；如指挥要求 wire 值改为 `trace-event-1`，需同步修改 `agentic_replayer/` 与 `experiments/`（当前禁止）。
2. **`replay-result-1` 的 `schema_version` 为 `replay-result-1`**，新增 `evidence`/`versions`/`hashes` 必填；P0 旧 `ar-result-1` 结果不回溯兼容。
3. **`graph-1.coverage.event_level_events` 计 56 条**（50 Monkey + 6 ScriptInfo 边界捕获），同时以 `by_event_type` 与文档明确“50 Monkey event-level / 14 Script boundary-only / 0 Script event-level”；动作事件口径为 50/14/0。如指挥希望 `event_level_events` 只列 50 个动作事件、ScriptInfo 另列，需改契约。
4. **`graph-1` 的签名/计数/建边口径**：MD5-10 规范化、`visit_count` 按不同事件观测去重、`edges` 仅由 event-level action 事件（pre+post 齐备）产生。
5. **`device-profile-1`**：AVD 同时必填 `avd_name` 与 `image_id`；`profile_hash` 采用 §3.2 规范化 SHA-256。
6. **D1 不产出 `graph.json`、`device_profile.json`、`replay-result-1` 实例**；本目录只冻结 schema 与语义，避免用伪造实例冒充真实产物。
7. **`graph-1` 签名的内容盲区**：resource-id 集合签名会把初始态与 PBT 结束态合并为同一状态（wiki 样本 `cc3bda1eca`），不能替代 Oracle；D1 按计划保持该口径。若 D2–D3 需要区分标题内容，发布 `graph-2`（如纳入关键文本）或由 Oracle 读取 XML 文本，不在 v1 上静默改语义。
8. **`device-profile-1` 的可选扩展字段**：`timezone`/`rotation`/`emulator_flags` 为 D1 建议的可选字段（用于回放一致性）；APK/preset/VC 哈希放在 `replay-result-1.hashes` 的可选字段；如指挥认为应全部收紧为必填或改名，按 v2 处理。
