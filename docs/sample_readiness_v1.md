# `wiki_rename102_v2` 样本就绪审计（v1）

> **元数据勘误（2026-12-17，追加）**：`manifest.json` 所写 `app_version_name/code=2.12.0/149`、历史日志 `[ENV] app=2.12.0/149 sig=1dcabb6a593f00b7` 以及据此填写的 `app_signature_hash_in_reduction_log` 均为**已知错误元数据**；本样本 app 基线以 APK 实测 **`2.7.50550-alpha-2025-11-17` / `50550`**、APK SHA-256 `fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1`、录制时 `device_config.json` 记录的 `apk_md5=9eaa8295aa2a963770f58213c2930102` 为准。详见 [sample_metadata_erratum_v1.md](sample_metadata_erratum_v1.md)（`docs/sample_metadata_erratum_v1.md`）。本审计正文保留原始轨迹未改写；§2 的 app 版本字段与 §7.4 的 `app_signature_hash_in_reduction_log` 引用均以勘误为准；源包、`canonical.json` 与原始证据未修改。

- **工单**：LT-WO-02（【工兵】甲）
- **周期**：D1（2026-12-18）
- **审计执行日期**：2026-12-17（本机系统时间）；样本录制日期：2026-10-08
- **审计对象**：规范样本 `wiki_rename102_v2`
  - 登记：`experiments/wiki_rename102_v2/canonical.json`
  - 源包：`D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2`
  - 组织产物：`experiments/wiki_rename102_v2/organized/`（`normalized.jsonl`、`source_map.jsonl`、`organization_report.json`）
  - 包校验报告：`experiments/wiki_rename102_v2/package_verification.json`
- **审计边界**：仅离线只读核验；未启动设备、未调用网络或模型、未执行新回放、未修改源包 / `experiments/` / `agentic_replayer/` / K2R。文中历史回放数字只作历史参考，不是新 Replayer 的资格结果。

## 0. 结论摘要

| 维度 | 结论 |
|---|---|
| 离线数据可用性 | **可用于 D2–D3 的离线图构建 / 缩减开发**：70 个事件已规范化且字段可核验；XML 映射 0 条未解决；源包校验 PASS；四份契约已冻结于 `contracts/` |
| 逐事件 XML 完整性 | **不完整**：50 个 Monkey 有 event-level XML（按 Kea2 命名规则映射）；14 个 Script 只有 PBT 边界上下文；**0 个 Script 有 event-level XML**；6 个 ScriptInfo 为 PBT 起止边界标记（各带边界捕获）。源 70 个事件均无显式 `stateXml` 字段，所有 event-level 映射均为规则推断 |
| 目标缺陷证据 | 打包 XML 直接显示截断：`:xXL<2+-` → `:xXL`、`f}&(<%xW` → `f}&(`（见 §5.3）；历史 property 断言受 XML 转义影响，不能单独证明截断 |
| P0 直接回放 | **不可用**：P0 只执行 `click` / `setText`；规范样本在源 Trace 第 4 行因 `scroll_left_right` 触发 `UNSUPPORTED_ACTION`（`p0_direct_compile=false`）；另有 10 个坐标 Script click 与 3 个仅 class+bounds 的 Monkey click 存在载荷/定位缺口 |
| 独立 Oracle | **未实现**（`independent_oracle_status=NOT_IMPLEMENTED`）；历史 property 脚本不能直接充当独立 Oracle |
| 设备 profile | **未冻结**：源包无 `device_profile.json`；历史记录只有 serial、设备备注、屏幕尺寸与 reduction log 的 app signature 提示 |
| 重置环境 | **硬编码包外路径**：`restart/RestartWiki_rename.py` 第 26 行 `PRESET` 指向包外；本次审计未执行 reset；canonical 记 `historical script inspected; not executed`，但同包历史日志显示该 reset 在历史流水线成功运行 7 次（`attempts:7/failures:0`），两种口径并存，见 §7.5 |
| 新回放 / 资格实验 | **未运行**：`new_device_replay_run=false`；Q1/Q3/Q4/Q5/Q6 = `NOT_RUN`；Q2 = `NOT_RUN_AND_REQUIRES_NO_TARGET_LIST_RESET` |
| P0 离线测试基线 | **23/23 通过**（`python -m unittest discover -s tests`，实测 `Ran 23 tests ... OK`）；仅覆盖离线合成夹具，不覆盖本样本真实回放 |

> 一句话：**样本可用于离线开发，但当前不可直接回放、不可声称逐事件 XML 全覆盖、不可声称 Oracle/设备/资格已就绪。**

## 1. 输入与证据来源

| 项目 | 值 / 状态 | 备注 |
|---|---|---|
| 源包目录 | `D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2` | 只读引用 |
| 源 ZIP | `D:\KEA\v1.0.3\Kea2\LLM_TR\LLM_TR_wiki_rename102_v2.zip`（64,989,045 bytes） | sha256 `bcfa07cc98804021016aaa87799a3955df6c861100d70ca35a500b205ddab934` |
| `steps.log` | 33,435 bytes，70 行 | sha256 `7bc19cafc4656f84b32206fe6c2c93640b18a6fe5a96aa2384428984e3476e2a`（现算与 manifest / canonical 一致） |
| `manifest.json` | 3,589 bytes | sha256 `9762c81a813fb4ae01df2e0c0a5e4bbb73ae548fec05110603738e65cb85a8e5`；schema `llm-tr/trace-package@v1` |
| 包校验 | `PASS`（`package_verification.json`） | ZIP CRC OK；ZIP 与目录逐文件一致；105 个 XML 全部可解析；70 个截图引用全部可解析 |
| 规范登记 | `selected-canonical-for-offline-development`（2026-12-16） | canonical 输入为 70 事件原始 `steps.log`，不是 38 事件前缀或 6 事件缩减版；`seed102_indep` 被排除 |
| 源包是否被修改 | `source_package_modified=false`；本次审计未写入源包 | — |

本次审计独立复算并核对了以下计数：`steps.log` 70 行；`xml/` 105 个 XML（51 base + 54 detailed）与 53 个 XML 状态 PNG；`screenshots/` 70 个 PNG；关键文件 sha256 与 manifest / canonical 一致。

## 2. 样本身份与目标

| 字段 | 值 |
|---|---|
| trace_id | `wiki_rename102_v2` |
| 录制日期 / seed | 2026-10-08 / `102` |
| 应用 | `org.wikipedia.alpha`，version_name `2.12.0`，version_code `149` |
| APK | `app/org.wikipedia.alpha-2.12.0-vc149.apk`（58,331,310 bytes；sha256 `fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1`） |
| Property | `Wikipedia_RenameListTest.test_rename_list` |
| 目标缺陷 | 含 `<` 的重命名阅读列表标题在 Saved 页只显示截断前缀；打包 XML 帧中可直接观察到该截断（见 §5.3） |
| 录制时观察到的失败输入 | `:xXL<2+-`、`f}&(<%xW` |
| 第三轮锚点 | 源第 36 行（setText 输入）、第 38 行（fail 边界）；`monkey_steps_count=18` |
| 历史重置期望 | 预置 3 个列表 `alpha` / `beta` / `gamma`；初始页 `Saved`；预置库 `restart/preset_3lists.db` |

## 3. 事件构成与 PBT 轮次

### 3.1 事件类型（总数 70）

| 类型 | 数量 | 说明 |
|---|---:|---|
| Monkey | 50 | 全部为 GUI 动作；带 `MonkeyStepsCount` 与 event-level XML（映射） |
| Script | 14 | 全部为 GUI 动作；由 PBT 脚本发出；**无 event-level XML** |
| ScriptInfo | 6 | PBT 边界标记：start 3 / pass 1 / fail 2；不是 GUI 动作 |
| **合计** | **70** | GUI 动作 64（Monkey 50 + Script 14） |

其他计数：截图 70；accessibility XML 105；`xml/` 内 XML 状态 PNG 53；PBT 轮次 3；`normalized.jsonl` 70 行；`source_map.jsonl` 70 行。

### 3.2 动作分布

Monkey 动作（共 50）：

| `act` | 数量 |
|---|---:|
| `CLICK` | 27 |
| `SCROLL_BOTTOM_UP` | 10 |
| `SCROLL_LEFT_RIGHT` | 5 |
| `SCROLL_RIGHT_LEFT` | 3 |
| `SCROLL_TOP_DOWN` | 3 |
| `LONG_CLICK` | 1 |
| `BACK` | 1 |

Script 方法（共 14）：

| `method` | 数量 | 备注 |
|---|---:|---|
| `click` | 10 | 坐标型点击；`payload={"jsonrpc_params":[...]}`；`locator_hints` 全空 |
| `setText` | 3 | 源第 24、30、36 行；`payload={"text":...}` |
| `pressKey` | 1 | 源第 21 行；`payload={"key":"back"}` |

规范化后动作计数（GUI 动作 64）：`click` 37（Monkey 27 + Script 10）、`setText` 3、`pressKey` 1、`back` 1、`long_click` 1、`scroll_left_right` 5、`scroll_right_left` 3、`scroll_top_down` 3、`scroll_bottom_up` 10。

### 3.3 PBT 轮次与源行区间

| 轮次 | 源行区间（1 起） | 起始/结束标记 | Script 行 | 状态 | start XML | end XML |
|---|---|---|---|---|---|---|
| `pbt-01` | 19–26 | 19 / 26 | 20–25 | pass | `xml/18-150041377-00019.xml` | `xml/18-150126724-00020.xml` |
| `pbt-02` | 27–32 | 27 / 32 | 28–31 | fail | `xml/18-150126724-00020.xml` | `xml/18-150152542-00021.xml` |
| `pbt-03` | 33–38 | 33 / 38 | 34–37 | fail | `xml/18-150152542-00021.xml` | `xml/18-150218899-00022.xml` |

- Monkey 事件位于源第 1–18 行（18 个）与第 39–70 行（32 个），共 50 个；所有 Monkey 事件 `pbt_id=null`；第 19–38 行（3 个 PBT 轮）的所有事件 `monkey_steps_count=18`。
- 3 个 Script setText 输入依次为 `s];Tv)|[`（第 24 行）、`:xXL<2+-`（第 30 行）、`f}&(<%xW`（第 36 行）；审计用 `random.Random(102)` + 8 位 `ascii_letters+digits+punctuation` 复算得到同一序列，与 seed 102 登记一致。`pbt-02`、`pbt-03` 的 ScriptInfo 状态为 fail；对应显示状态见 §5.3，历史 property 断言的局限见 §7.3。
- 6 个 `ScriptInfo` 的 `monkey_steps_count` 均为 18；Script 事件沿用当前 Monkey 步计数（18），因此第 24 行的 `source_line_1based=24`、`source_idx_0based=23`、`monkey_steps_count=18` 三者互不相等。

## 4. XML 覆盖与映射（核心审计项）

### 4.1 结论表

| 事件类型 | 事件数 | 有 event-level XML（映射） | 仅有 PBT 边界上下文 | 无任何 XML | 是否有 event-level XML |
|---|---:|---:|---:|---:|---|
| Monkey | 50 | **50** | 0 | 0 | 是（每个 Monkey 事件均有可解析的 pre + post 映射） |
| Script | 14 | **0** | **14** | 0 | **否（0 个 Script 有 event-level XML）** |
| ScriptInfo | 6 | 6（PBT 起/止边界捕获，映射） | 0 | 0 | 边界捕获，不是动作事件 XML |
| **合计** | **70** | **56**（50 Monkey + 6 ScriptInfo） | **14** | **0** | 动作事件口径：50 / 14 / 0 |

> **映射性质（重要）**：源 `steps.log` 的 70 个事件均只有 `Type/MonkeyStepsCount/Time/Info/Screenshot` 五个键，**没有任何显式 `stateXml`/`StateXml` 字段**。因此 50 个 Monkey 的 pre/post 映射与 14 个 Script 的边界上下文一样，都是由 Kea2 命名（step + 本地时间戳 + 全局捕获序号）推断的；审计核对了 50/50 Monkey 映射可解析、0 条未解决。本文“50 个 Monkey 有 event-level XML”指**可解析的映射结果**，不表示源记录显式逐事件携带 XML；不得写成“Monkey 事件自带逐事件 XML”。

**明确表述（与 canonical 一致）**：

- **50 个 Monkey 有 event-level XML**（`monkey_event_level_mappings=50`）；
- **14 个 Script 只有 PBT 边界上下文**（`script_boundary_contexts=14`）；
- **0 个 Script 有 event-level XML**（`script_event_level_xml=0`）；
- 6 个 ScriptInfo 边界标记分别绑定所在 PBT 轮的起/止 XML（3 个 start 绑 pre 捕获、3 个 pass/fail 绑 end 捕获），不计入“Script 事件级 XML”。

> 在 `graph-1.coverage` 中：70 个事件的 `event_level_events` 为 56 条（50 Monkey + 6 ScriptInfo），`boundary_only_events` 为 14 条（Script 动作），`missing_events` 为 0 条；只看 64 个 GUI 动作事件则为 50 / 14 / 0。任何“每个事件都有独立控件树”的说法都不成立。

### 4.2 文件计数与映射规则

| 资产 | 数量 | 说明 |
|---|---:|---|
| accessibility XML | **105** | `xml/*.xml`：51 个 base（`<step>.xml`，step 0–50）+ 54 个 detailed（`<step>-<HHMMSSmmm>-<seq>.xml`，seq 1–54）；每个 base 等于该 step 最后一个 detailed 捕获 |
| XML 状态 PNG | 53 | `xml/*.png`；与 `screenshots/` 的 70 张事件截图分开计数 |
| 事件截图 | **70** | `screenshots/screenshot-*.png`；70 个事件均带截图引用且全部可解析 |
| 未解决映射 | **0** | `unresolved_mappings=[]`；`source_map.jsonl` 70 行 |

- **映射规则**（canonical `xml_mapping.rule`）：按 Monkey step、本地时间戳与全局捕获序号映射；70 个源事件均无显式 `stateXml`（`script_has_explicit_stateXml=false`），Monkey 事件映射到 pre/post 捕获，Script 动作只能拿到包裹它的 PBT start/end 上下文（无 event-level 映射）。
- **时间戳口径**：`steps.log` 的 `Time` 与截图文件名是 UTC（如 `06:59:42.681` ↔ `screenshot-1-065942676.png`），XML 文件名是 UTC+8（`0-145942727-00001.xml` = 14:59:42.727）；`kea2_adapter.py` 统一 +8h 后按捕获序号映射。独立复算时间戳时必须统一时区。
- **54 个 detailed 与 51 个 base 的准确关系**：54 个 detailed = 1 个 step-0 初始捕获 + 50 个 Monkey post 捕获 + 3 个额外 PBT 边界捕获（seq 20/21/22）；等价地，`xml/` 有 51 个 base（每个 step 一个）外加 3 个非 base 的 step-18 早期捕获（seq 19/20/21）。step 18 是唯一有 4 个 detailed 捕获的 step：`18-150041377-00019.xml`（Monkey-18 post 兼 pbt-01 start）、`18-150126724-00020.xml`（pbt-01 end 兼 pbt-02 start）、`18-150152542-00021.xml`（pbt-02 end 兼 pbt-03 start）、`18-150218899-00022.xml`（pbt-03 end，等于可复算的 base `18.xml`）。不能把 base `18.xml` 当作 Monkey-18 的 post 捕获。
- `normalized.jsonl` 的 `evidence_refs` 可核对上述映射：50 个 Monkey 均有 `pre_xml` + `post_xml`；14 个 Script 的 `pre_xml`/`post_xml` 均为 `null`（仅有截图）；3 个 start 只有 `pre_xml`，3 个 pass/fail 只有 `post_xml`。70 个事件 `screenshot` 均非空。
- 14 个 Script 的 `locator_hints`：3 个 setText（源第 24、30、36 行）均带 `resource_id=org.wikipedia.alpha:id/text_input`；其余 11 个（10 个坐标点击 + 1 个 pressKey）为空提示；10 个坐标点击只有 `jsonrpc_params`（4 个 3 参数含 `1000`、6 个 2 参数），没有结构化定位锚点。
- 105 个 XML 中部分首节点为 `com.android.systemui`（状态栏），每帧同时含 `org.wikipedia.alpha` 与 systemui 节点；`graph-1` 签名按全部节点的非空 `resource-id` 计算，不做 package 过滤（systemui 的 18 个 rid 在本样本中稳定）。
- 映射产物：`experiments/wiki_rename102_v2/organized/source_map.jsonl`；`xml/` 与 `steps.log` 必须保持同目录（`directory_must_remain_with_steps_log=true`）。

### 4.3 对图构建的直接约束

1. 只有 50 个 Monkey 动作能提供完整的 pre/post 状态转移；14 个 Script 动作不得被静默映射到上一帧或任一状态，必须在 `coverage.boundary_only_events` 中显式出现（`state_id=null`）。
2. 6 个 ScriptInfo 边界捕获可作为状态节点/边界上下文来源，但不得把 PBT 轮内未知的中间转移伪造成逐 Script 事件转移。
3. 图构建器必须输出 `coverage` 与 `event_state.coverage`，并在页面/报告中如实显示“50 Monkey 有 event-level；14 Script 仅 boundary-only；0 Script event-level”。
4. 本审计**未生成 `graph.json`**，不预填节点数、边数、自环数；这些必须由 D2–D3 的真实图构建结果给出。

## 5. 证据与历史回放记录

### 5.1 源包内证据文件

| 文件 | 大小 | 作用 |
|---|---:|---|
| `evidence/reduce_rename102v2.log` | 88,132 bytes | 历史缩减/回放日志；canonical 引用行 48–56、303–328、821–840、1354–1388 |
| `evidence/report-20261008_rename_closeout.md` | 3,804 bytes | 2026-10-08 收口报告（历史） |
| `evidence/property_exec_info.json` | 1,200 bytes | 历史 property 执行信息（含 fail traceback，引用 `wiki_seed_rename102.py` 第 207 行断言） |
| `evidence/record_result.json` | 169 bytes | 历史 property 统计：precond_satisfied 4 / executed 3 / fail 2 / error 0 |
| `evidence/bug_report_config.json` | 313 bytes | 历史配置（只读审计参考） |
| `evidence/function_registry.json` | 48 bytes | 历史注册表（只读审计参考） |

历史 `property_exec_info.json` 显示 3 次 property 执行中 2 次 fail，失败断言为“新名未完整出现在 Saved 页（或显示截断）”，是“目标缺陷存在”的历史线索；它**不**构成新 Replayer 或独立 Oracle 的判定结果。

### 5.2 历史回放数字（仅作历史参考）

| 历史模式 | 输入事件 | 结果 | 关键数字 | 边界说明 |
|---|---:|---|---|---|
| Mode1 全量原始 | 70 | `bug_reproduced=true` | ok=59、failed_actions=0、stuck=false、`skipped_monkey_side_events=5`（源行 8,9,10,11,18） | **不是**零跳过 70 事件回放，**不是**本 Replayer 的资格结果；证据 `evidence/reduce_rename102v2.log` 行 821–840 |
| Mode0 尾部裁剪前缀 | 38 | `bug_reproduced=true` | gui_actions=32、ok=32、failed_actions=0 | 仅适用于 38 事件前缀；证据行 48–56、303–328 |
| Mode1 缩减终版 | 6 | `bug_reproduced=true` | gui_actions=4、stuck=false | 历史缩减结果；证据行 1354–1388 |

**口径纪律**：上述数字来自 2026-10-08 的历史回放/缩减日志，不能写成 D1 之后的新回放结果，也不能替代独立 Oracle 的五态判定。当前资格状态：`new_device_replay_run=false`；`Q1_complete_trace`、`Q3_minimal_positive_control`、`Q4_key_input_deletion`、`Q5_three_of_three_repeatability`、`Q6_agent_locator_comparison` 为 `NOT_RUN`；`Q2_precondition_control` 为 `NOT_RUN_AND_REQUIRES_NO_TARGET_LIST_RESET`（需“无目标列表”的专门 reset，见 §7.5）。原始缩减工作目录 `_wiki_reduce_rename102_v2` 不在包内且已不存在；38/6 事件结果仅存于历史日志与 canonical 登记，无法在包内复核；`seed102_indep` 未随包提供。

### 5.3 打包 XML 中的截断直接证据（录制态，不是新回放）

审计直接解析 `xml/` 相关帧中 `org.wikipedia.alpha:id/item_title` 的文本（XML 实体已解码）：

| 帧 | 角色 | 显示的 `item_title`（按出现顺序） | 对照输入 |
|---|---|---|---|
| `0-145942727-00001.xml` | step 0 初始 | `alpha`、`beta`、`gamma` | 预置三列表 |
| `18-150041377-00019.xml` | Monkey-18 post / pbt-01 start | `alpha`、`beta`、`gamma` | 第 1 轮开始 |
| `18-150126724-00020.xml` | pbt-01 end | `beta`、`gamma`、`s];Tv)\|[` | 第 1 轮输入 `s];Tv)\|[` 完整显示 |
| `18-150152542-00021.xml` | pbt-02 end | `:xXL`、`gamma`、`s];Tv)\|[` | 第 2 轮输入 `:xXL<2+-` 显示为 `:xXL` |
| `18-150218899-00022.xml` | pbt-03 end | `:xXL`、`f}&(`、`s];Tv)\|[` | 第 3 轮输入 `f}&(<%xW` 显示为 `f}&(` |

（表中 `\|` 为 Markdown 表格转义；第 1 轮输入原文为 `s];Tv)|[`，含竖线字符。）

- `18-150218899-00022.xml` 中第三轮标题的原始 XML 文本为 `f}&amp;(`（解码后 `f}&(`）；105 个 XML 中不存在 `&lt;`。即含 `<` 的输入在显示时被截断到 `<` 之前，缺陷可在录制帧中直接观察到；这是 **2026-10-08 录制状态** 的证据，不是新回放或独立 Oracle 判定。
- **历史 property 断言的局限**：`property/wiki_seed_rename102.py` 第 204–207 行取 `dump_hierarchy()` 并用原始字符串做 `'>%s<'` 或 `text="%s"` 子串匹配；XML dump 会把 `<`/`&` 转义为 `&lt;`/`&amp;`，含这些字符的新名即使完整显示也匹配不到。因此历史 `AssertionError` 不能单独证明“截断”，历史 property 也不能直接当 Oracle。
- **对新 Oracle 的要求**：读取回放后的结构化 XML，对属性值做 XML 实体解码，取出实际 `item_title`，与精确输入 payload 逐字符比较；只有完整相等才可判 `NOT_REPRODUCED`，截断前缀等具体偏差记为 `TARGET_VIOLATION` 并附 observed/expected/step/context/evidence_path。ScriptInfo 的 fail 状态不足以替代该证据。

## 6. P0 兼容性核验

### 6.1 P0 动作覆盖

`agentic_replayer/trace_compiler.py` 的 `SUPPORTED_ACTIONS = {"click", "setText"}`；除此之外的动作在编译期 fail-closed，报 `UNSUPPORTED_ACTION`，不会产生任何观测或动作。

本样本 64 个 GUI 动作中：

| 类别 | 数量 | P0 兼容性 |
|---|---:|---|
| `click`（Monkey，`payload={}`，带 rid/text/content-desc 提示） | 24 | 动作名支持；需由 P0 定位器命中，且整条 trace 在更早的第 4 行即被拒绝 |
| `click`（Monkey，`payload={}`，仅 class+bounds） | 3 | 源第 1、44、52 行（Monkey 步 1/24/32）无 rid/text/content-desc；P0 定位器不以 bounds 单独选中（`locator.py:30,53-65`），只剩 class 回退，存在不唯一/误命中风险；历史日志行 25–27 记为 `FIX5-POS` bare-coordinate CLICK |
| `setText`（Script，`payload={"text": ...}`） | 3 | 动作名与 payload 形式均受支持，3 个均带 `resource_id` 定位提示；但均处于 PBT 轮内，且整条 trace 在更早的第 4 行即被拒绝 |
| `click`（Script，`payload={"jsonrpc_params":[...]}`） | 10 | **不兼容**：P0 要求 click 的 `payload` 为空（若执行到该步会报 `INVALID_PAYLOAD`）；且坐标点击没有结构化 locator，禁止把坐标直接当定位执行 |
| `pressKey` / `back` / `long_click` | 3 | 动作名不支持 |
| `scroll_left_right` / `scroll_right_left` / `scroll_top_down` / `scroll_bottom_up` | 21 | 动作名不支持 |

即：动作名受支持的共 40 个（37 click + 3 setText），其中 10 个 Script click 的 payload 仍会被 P0 的 click 空 payload 规则拒绝；未支持动作名共 24 个（10+5+3+3+1+1+1）。结构化定位缺口至少 13 个动作：10 个 Script 坐标点击（`jsonrpc_params`，无 selector）+ 3 个仅 class+bounds 的 Monkey click（源第 1、44、52 行）。

### 6.2 直接编译结果（可复现）

对 `experiments/wiki_rename102_v2/organized/normalized.jsonl` 执行 `agentic_replayer.trace_compiler.compile_trace_file`：

```text
ERROR UnsupportedActionError code= UNSUPPORTED_ACTION
message= event wiki_rename102_v2-line-000004 uses unsupported action 'scroll_left_right'
```

- 失败发生在源第 4 行（`source_line_1based=4`、`source_idx_0based=3`、`monkey_steps_count=4`，Monkey 动作 `SCROLL_LEFT_RIGHT`）。
- 与 `organization_report.json` 的 `p0_compile` 一致：`status=INVALID_TRACE`、`executable=false`、`error_code=UNSUPPORTED_ACTION`。
- 与 canonical 一致：`replayer_compatibility.p0_direct_compile=false`；`required_before_replay` 列出四项前置（补 P1 动作且保持 fail-closed、为坐标 Script click 定义结构化 locator、实现独立 Oracle 与前置控制、冻结并授权 reset/设备环境）。
- 规范化本身未丢失事件：`lossless_checks_passed=true`、`normalized_events=70`；P0 失败是**动作覆盖与定位能力**问题，不是规范化丢数据。
- 即使进入执行器，6 个 `ScriptInfo` 边界标记也会被 `PBT_BOUNDARY_ONLY` 跳过；历史 Mode1 还额外跳过 5 个 Monkey 侧事件，说明“零跳过”从未成立。

## 7. 当前缺口（P0 / P1 必须解决）

### 7.1 P0 动作覆盖不足（已证实）
- P0 只执行 `click` / `setText`；本样本源第 4 行 `scroll_left_right` 直接触发 `UNSUPPORTED_ACTION`，70 事件无法用 P0 直接编译与回放。
- 64 个 GUI 动作中 24 个动作名不受支持（scroll 21、long_click 1、back 1、pressKey 1）；10 个 Script click 带 `jsonrpc_params` 坐标 payload，若执行到该步会触发 P0 `INVALID_PAYLOAD`（`trace_compiler.py:53-54`）。
- 结构化 locator 缺口：10 个 Script 坐标点击无任何 `locator_hints`；另有 3 个 Monkey click（源第 1、44、52 行，Monkey 步 1/24/32）仅 class+bounds、无 rid/text/content-desc 锚点；P0 定位器明确不以 bounds 单独选中（`locator.py:30,53-65`），历史 reducer 日志行 25–27 也把这些 step 记为 bare-coordinate CLICK。共 13 个动作需要 P1 的结构化定位策略。
- canonical 明确要求“为坐标型 Script click 定义结构化 locator，禁止静默只执行坐标”。
- P1 只能显式增加受支持动作，未知动作继续 fail-closed；不得用“跳过不支持动作”伪装成完整回放。即使只补 scroll 等动作名，仍存在上述 10+3 个定位/载荷问题，不能直接宣称 70 事件可回放。

### 7.2 XML 覆盖不是逐事件全覆盖（已证实）
- 50 个 Monkey 有 event-level XML（映射）；14 个 Script 只有 PBT 边界上下文；**0 个 Script 有 event-level XML**。
- 源 70 个事件均无显式 `stateXml`/`StateXml` 字段；50 个 Monkey 的 event-level 映射同样是按 Kea2 命名（step + 本地时间 + 捕获序号）推断的结果（50/50 可解析、0 未解决），不是源事件逐条自带 XML；报告中不得写成“显式逐事件 XML”。
- 图构建器、LLM 上下文与 UI 必须显示覆盖率；`boundary_only` 事件不得被静默映射到上一帧或任意状态；不得把 105 个 XML 文件等同于“70 个事件各有完整控件树”。
- 按 `graph-1` 的 resource-id 签名，初始态与 3 个 PBT 结束态同签名（`cc3bda1eca`），图无法区分截断前后与 pass/fail；Oracle 必须读取 XML 文本（见 §5.3、`contracts/README.md` §2.1）。
- 若后续要求“全事件 event-level XML”，需在本地 AVD 重录更完整 Trace，或接受覆盖缺口并显式标注。

### 7.3 独立 Oracle 未实现（已证实）
- canonical：`oracle_boundary.independent_oracle_status="NOT_IMPLEMENTED"`。
- 历史 property 脚本 `property/wiki_seed_rename102.py`（sha256 `6eb8e93f52e56f15b9e40f7d6843b00bff43f7b415babac17dc944ecd243c2ce`）同时完成定位、导航、恢复、输入与断言，**不是独立 Oracle**，不能直接复用为 Oracle。
- 历史断言（新完整名必须出现在 Saved 页；旧名必须消失）还有转义缺陷：脚本第 204–207 行取原始 `dump_hierarchy()` 做 `'>%s<'`/`text="%s"` 子串匹配，含 `<`/`&` 的新名会被 XML 转义为 `&lt;`/`&amp;`，即使完整显示也匹配不到；因此历史 `AssertionError` 不能单独证明截断（见 §5.3）。
- `oracle.py` 目前只有 `OfflineOracle`（固定返回 `NOT_EVALUABLE`）；没有 XML 解析、`item_title` 比对或前置缺失 Oracle。
- 新 Oracle 所需证据：动作后的结构化 XML 或截图，必须对 XML 属性做实体解码后识别实际显示的 `item_title` 值，并与精确输入 payload 逐字符比较；**ScriptInfo fail 不足以充当 Oracle 判定**（`scriptinfo_fail_is_insufficient=true`）。打包 XML 已直接显示截断（§5.3），但那是录制态证据；新 Oracle 必须在回放后重新取得同类证据。
- 每条 violation 必须给出 observed / expected / step / context / evidence_path；当前尚无实现产出该证据。

### 7.4 设备 profile 未冻结（已证实）
- 源包无 `device_profile.json`；`manifest.recorded_environment` 只记录 4 项：`device_serial=emulator-5554`、`device_note="Pixel_9, no-window (historical report)"`、`screen_size_in_trace="1080x2424"`、`app_signature_hash_in_reduction_log="1dcabb6a593f00b7"`；canonical 未记录这些设备值，仅在 `p1_blockers` 要求先冻结 profile。
- 距 `contracts/device-profile-1.schema.json` 的必填项仍缺：`device_type`、`avd_name`、`image_id`、`manufacturer`、`model`、`build_fingerprint`、`android_release`、`sdk_int`、`abi`、`density`、`locale`、`font_scale`、`profile_hash`；`width`/`height` 仅有 `screen_size_in_trace=1080x2424` 与 XML bounds（如 `0-145942727-00001.xml` 首节点 `[0,0][1080,2424]`）佐证，尚无实测 AVD 值与 hash。
- 回放一致性还建议冻结可选字段 `timezone`、`rotation`、`emulator_flags`、`snapshot_name` 并记录探测时间/来源；APK、reset 预置库、VC 规则哈希应写入 `replay-result-1.hashes` 的可选字段。历史记录里的 `app_signature_hash_in_reduction_log` 只是 reduction log 中的签名提示，不是 APK 哈希，也不是实测冻结值。
- P1 回放前必须从实际 AVD 探测并冻结 profile；不匹配必须 `DEVICE_MISMATCH` fail-closed，不得绕过。

### 7.5 reset 脚本硬编码路径，本次审计未执行（已证实）
- 历史脚本 `restart/RestartWiki_rename.py`（sha256 `0c472b325e1e4294410c7e8ac4a08d21fec399ca17ebb93c81c80d47568743eb`）：
  - 第 26 行：`PRESET = r"D:\KEA\v1.0.3\Kea2\BL006_dispatch\logs\db_probe\preset_3lists.db"`（包外路径；当前存在，且其 sha256 与包内 DB 相同）；
  - 第 21 行：`ADB = r"D:\AndroidStudio\sdk\platform-tools\adb.exe"`；
  - 第 22 行：`SERIAL = "emulator-5554"`（硬编码 serial）。
- 包内已有可替代的预置库 `restart/preset_3lists.db`（sha256 `7c559f66c30906e9208637e2bb797be4088d15dbaed97082e378b456f6140367`）；P1 适配器必须使用包内 DB，且**不修改历史源文件**。
- **历史执行口径（重要）**：canonical 记录 `historical script inspected; not executed`，但同包历史日志显示该 reset 在 2026-10-08 流水线中成功运行 **7 次**（`evidence/reduce_rename102v2.log` 第 42、343、378、858、1157、1250、1319 行 `RESTART-WIKI-RENAME OK`；第 1385 行 `restart=attempts:7/failures:0/recovered:0/unrecovered:0`）。因此只能说“本次离线审计/P0 未执行 reset”，不能写成“历史上从未执行”；也不能把历史 7 次 reset 当作新回放的授权。
- reset 涉及 force-stop、`pm clear`、数据库替换与 UI 导航，需要单独的设备授权。
- canonical 的前置资格规则（`qualification_rule`）：仅执行重命名（rename-only）的负对照必须显式省略目标列表；正常三列表 reset 下，rename-only 不是 `PRECONDITION_MISSING` 对照。Q2 需要“无目标列表”的专门 reset 构造。

### 7.6 平台组件不在本次审计范围（D2+ 范围）
- graph builder、LLM reducer、确定性校验器、FastAPI 本地服务、Vue3 页面、设备适配与回放状态机属于 D2+ 范围，不在本次样本审计的核验对象内；本审计不声称它们已实现或已联调。D1 并行的设备侦察/前端脚手架由其他工单负责，本审计不评价。
- D1 工单只产出 `contracts/` 契约（四份 schema + 说明）与本审计文档；`graph.json`、`device_profile.json`、`replay-result-1` 实例均未产出。

### 7.7 历史证据不是资格结果（口径风险）
- 历史 Mode1 全量 70 事件虽然 `bug_reproduced=true`，但 `skipped_monkey_side_events=5`、`ok=59`，不是零跳过完整回放；历史 Mode0 只覆盖 38 事件前缀；历史 6 事件缩减版只覆盖 6 事件。三者都只能作为历史参考。
- 任何报告/UI 不得把历史 `bug_reproduced=true`、`ScriptInfo fail` 或 `target_reproduced` 单一布尔值当作新 Replayer 的资格结论；新回放必须走独立 Oracle 五态与证据链。

## 8. 当前确实具备的基线（不夸大）

- `canonical.json` 登记与来源哈希一致；源包校验 PASS（离线范围）；本次复算关键文件 sha256 与计数均一致。
- `normalized.jsonl`：70 条事件，`lossless_checks_passed=true`；全部 70 条通过 `contracts/trace-event-1.schema.json` 校验（Draft 2020-12，0 错误）。
- `source_map.jsonl`：70 条映射，0 条未解决；`xml_captures` 报告 50 Monkey event-level、14 Script boundary-only、0 Script event-level（映射结果，非源显式字段）。
- 打包 XML：可直接观察到截断（§5.3）；这是 2026-10-08 录制帧证据，不是新回放或独立 Oracle 判定。
- 契约：`contracts/` 下四份 schema 已冻结（trace-event-1 / graph-1 / device-profile-1 / replay-result-1），可被 Python 加载与 Draft 2020-12 校验；语义与待裁决项见 `contracts/README.md`。
- P0 离线测试：`python -m unittest discover -s tests` → **23/23 通过**（详见 §9）。该基线只证明 P0 离线骨架/合成夹具行为，不证明本样本可回放。

**本审计未核验 / 尚未具备**（避免误读）：新设备回放、独立 Oracle 判定、设备 profile 冻结与匹配、reset 适配执行、`graph.json` 生成、LLM 候选与校验、Q1–Q6 资格实验；平台 API/UI 等 D2+ 组件不在本审计范围。

## 9. 复现命令与实际输出

> 本机 PATH 中的 `python` 指向 WindowsApps 占位符、直接调用会失败；以下使用项目自带 Python 3.12.14（DSH runtime）。计划口径命令为 `python -m unittest discover -s tests`。

```powershell
$py = 'C:\Users\Lenovo\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
```

### 9.1 测试基线（23/23）

```powershell
cd D:\KEA\LLM-TR
& $py -m unittest discover -s tests
```

实际输出摘要：

```text
.......................
----------------------------------------------------------------------
Ran 23 tests in 0.610s

OK
```

（独立复验复跑记录为 `Ran 23 tests in 0.975s`，同为 23/23 `OK`；耗时随机器负载浮动，不改变结果。）

### 9.2 事件/XML/截图计数

```powershell
# steps.log 70 行；xml 105 个 xml + 53 个 png；screenshots 70 个 png
& $py -X utf8 -c "import os; p=r'D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2'; print('steps', len(open(os.path.join(p,'steps.log'),encoding='utf-8').read().splitlines())); print('xml', len([f for f in os.listdir(os.path.join(p,'xml')) if f.endswith('.xml')]), 'xml_png', len([f for f in os.listdir(os.path.join(p,'xml')) if f.endswith('.png')])); print('screenshots', len([f for f in os.listdir(os.path.join(p,'screenshots')) if f.endswith('.png')]))"
```

实际输出：

```text
steps 70
xml 105 xml_png 53
screenshots 70
```

事件类型、动作、PBT 轮次与 XML 覆盖的计数来自 `steps.log`、`normalized.jsonl`、`source_map.jsonl`、`organization_report.json` 的交叉核对（见 §3、§4）。

### 9.3 P0 直接编译失败

```powershell
cd D:\KEA\LLM-TR
& $py -X utf8 -c "from agentic_replayer.trace_compiler import compile_trace_file; from agentic_replayer.errors import ReplayError; p=r'experiments\wiki_rename102_v2\organized\normalized.jsonl';
try: compile_trace_file(p); print('COMPILED')
except ReplayError as e: print('ERROR', type(e).__name__, 'code=', getattr(e,'code',None)); print('message=', str(e))"
```

实际输出：

```text
ERROR UnsupportedActionError code= UNSUPPORTED_ACTION
message= event wiki_rename102_v2-line-000004 uses unsupported action 'scroll_left_right'
```

### 9.4 契约加载与校验（LT-WO-01，配合证据）

```powershell
cd D:\KEA\LLM-TR
# 四份 schema 可被 Python 加载
& $py -c "import glob,json; fs=sorted(glob.glob('contracts/*.schema.json')); [json.load(open(f,encoding='utf-8')) for f in fs]; print('LOAD OK', len(fs))"
# Draft 2020-12 元校验 + 70 条 normalized 事件校验（使用本机已装 jsonschema 的 Anaconda Python）
& 'D:\Anaconda\python.exe' -c "import glob,json,jsonschema; [jsonschema.Draft202012Validator.check_schema(json.load(open(f,encoding='utf-8'))) for f in glob.glob('contracts/*.schema.json')]; print('SCHEMA CHECK OK', len(glob.glob('contracts/*.schema.json'))); s=json.load(open('contracts/trace-event-1.schema.json',encoding='utf-8')); v=jsonschema.Draft202012Validator(s); ev=[json.loads(l) for l in open('experiments/wiki_rename102_v2/organized/normalized.jsonl',encoding='utf-8')]; errs=[e for x in ev for e in v.iter_errors(x)]; print('TRACE EVENTS', len(ev), 'ERRORS', len(errs))"
```

实际输出：`LOAD OK 4`；`SCHEMA CHECK OK 4`；`TRACE EVENTS 70 ERRORS 0`。

### 9.5 其他审计复核（事件键 / reset / XML 截断 / seed / 签名）

```powershell
@'
import json, random, string, hashlib, os, xml.etree.ElementTree as ET
pkg = r'D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2'
evs = [json.loads(l) for l in open(os.path.join(pkg, 'steps.log'), encoding='utf-8')]
print('event keys:', sorted({tuple(sorted(e)) for e in evs}))
log = open(os.path.join(pkg, 'evidence', 'reduce_rename102v2.log'), encoding='utf-8', errors='replace').read().splitlines()
print('reset OK lines:', [i+1 for i, l in enumerate(log) if 'RESTART-WIKI-RENAME OK' in l])
for f in ('0-145942727-00001.xml','18-150126724-00020.xml','18-150152542-00021.xml','18-150218899-00022.xml'):
    root = ET.parse(os.path.join(pkg, 'xml', f)).getroot()
    print(f, [n.get('text') for n in root.iter('node') if n.get('resource-id') == 'org.wikipedia.alpha:id/item_title'])
rng = random.Random(102); chars = string.ascii_letters + string.digits + string.punctuation
print('seed102 inputs:', [''.join(rng.choice(chars) for _ in range(8)) for _ in range(3)])
def sig(p):
    ids = sorted({n.get('resource-id') for n in ET.parse(p).getroot().iter('node') if n.get('resource-id')})
    return hashlib.md5('\n'.join(ids).encode()).hexdigest()[:10], len(ids)
rows = {f: sig(os.path.join(pkg, 'xml', f)) for f in os.listdir(os.path.join(pkg, 'xml')) if f.endswith('.xml') and '-' in f}
print('unique detailed signatures:', len({v[0] for v in rows.values()}), 'of', len(rows))
print('0/20/21/22:', [rows[f] for f in ('0-145942727-00001.xml','18-150126724-00020.xml','18-150152542-00021.xml','18-150218899-00022.xml')], '19:', rows['18-150041377-00019.xml'])
'@ | & $py -X utf8 -
```

实际输出：

```text
event keys: [('Info', 'MonkeyStepsCount', 'Screenshot', 'Time', 'Type')]
reset OK lines: [42, 343, 378, 858, 1157, 1250, 1319]
0-145942727-00001.xml ['alpha', 'beta', 'gamma']
18-150126724-00020.xml ['beta', 'gamma', 's];Tv)|[']
18-150152542-00021.xml [':xXL', 'gamma', 's];Tv)|[']
18-150218899-00022.xml [':xXL', 'f}&(', 's];Tv)|[']
seed102 inputs: ['s];Tv)|[', ':xXL<2+-', 'f}&(<%xW']
unique detailed signatures: 12 of 54
0/20/21/22: [('cc3bda1eca', 61), ('cc3bda1eca', 61), ('cc3bda1eca', 61), ('cc3bda1eca', 61)] 19: ('a48b1609a1', 67)
```

## 10. 待裁决项 / 风险

1. **`graph-1.coverage` 的口径呈现**：契约把 6 个 ScriptInfo 边界捕获计入 `event_level_events`（共 56），同时以 `by_event_type` 和本审计明确“50 Monkey event-level / 14 Script boundary-only / 0 Script event-level”。若指挥要求 `event_level_events` 只列 50 个动作事件、ScriptInfo 另列，需修订契约后再进入 D2–D3。
2. **`trace-event-1` 的 wire `schema_version` 保持 `ar-event-1`**：为兼容现有 `normalized.jsonl` 与 P0 校验器；如要求改为 `trace-event-1`，需同步修改 `agentic_replayer/` 与 `experiments/`（当前禁止）。
3. **`replay-result-1` 与 P0 旧结果**：新契约要求 `evidence`/`versions`/`hashes`，P0 旧 `ar-result-1` 结果不满足；D6–D7 需产出 `replay-result-1`，旧结果不得冒充。
4. **设备 profile 字段口径**：`device-profile-1` 要求 AVD 同时提供 `avd_name` 与 `image_id`；若 D3 侦察发现镜像信息不可得或命名不同，需裁决填法或修订契约。
5. **reset 适配范围**：P1 适配器需读取包内 `preset_3lists.db` 并替换硬编码路径；是否允许复制/改写历史脚本、是否需要为 Q2 构造“无目标列表”reset，需指挥授权（涉及设备操作）。
6. **重录 vs 接受 XML 覆盖缺口**：若 D2–D3 演示要求 Script 事件也有 event-level XML，需要新录制；否则按当前边界-only 方案并在 UI 明示。
7. **历史证据引用边界**：本审计仅引用历史日志作为背景；若后续报告要展示历史回放，必须标注“历史、非新回放、含 5 个跳过事件”，不得与新结果混用。
8. **`graph-1` 签名的内容盲区**：resource-id-only 签名把初始态与 3 个 PBT 结束态合并为 `cc3bda1eca`（54 个 detailed 仅 12 个唯一签名），图无法区分截断前后或 pass/fail；D1 按计划冻结该口径。若 D2–D3 需要内容敏感状态，发布 `graph-2`（如纳入 `item_title` 文本）或由独立 Oracle 解析 XML，不得在 v1 上静默改签名。
9. **历史 reset 的表述**：canonical 写 `historical script inspected; not executed`，但同包历史日志显示 7 次成功 reset。对外统一口径建议为“本次审计/P0 未执行 reset；历史流水线曾成功运行 7 次（attempts:7/failures:0）”，避免“从未执行”的误读。
10. **设备 profile 可选字段**：`device-profile-1` 已含可选 `timezone`/`rotation`/`emulator_flags`，`replay-result-1.hashes` 已含可选 APK/preset/VC 哈希；是否要求必填、以及 D3 侦察后是否需要增补字段，待指挥裁决（破坏性变更走 v2）。
11. **`replay-result-1` 与 P0 的两处衔接**：`errors[]` 已同时接受 `{code,...}` 与 P0 的 `{event_id, reason}` 两种形状；`COMPLETED + oracle_status=PRECONDITION_MISSING` 是本契约允许、但 P0 `validated_target_reproduced` 目前会拒绝的组合，D8 独立 Oracle/组装器必须扩展该不变量（`target_reproduced=null`），不得把前置条件缺失误记为 `NOT_REPRODUCED`。

## 11. 附件：关键哈希（本次复算）

| 文件 | sha256 |
|---|---|
| `steps.log` | `7bc19cafc4656f84b32206fe6c2c93640b18a6fe5a96aa2384428984e3476e2a` |
| `manifest.json` | `9762c81a813fb4ae01df2e0c0a5e4bbb73ae548fec05110603738e65cb85a8e5` |
| `property/wiki_seed_rename102.py` | `6eb8e93f52e56f15b9e40f7d6843b00bff43f7b415babac17dc944ecd243c2ce` |
| `restart/RestartWiki_rename.py` | `0c472b325e1e4294410c7e8ac4a08d21fec399ca17ebb93c81c80d47568743eb` |
| `restart/preset_3lists.db` | `7c559f66c30906e9208637e2bb797be4088d15dbaed97082e378b456f6140367` |
| `app/org.wikipedia.alpha-2.12.0-vc149.apk` | `fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1` |
| `organized/normalized.jsonl` | `21bf1d6d5677ac414a436b7392014d14162c9dea3e40fa70fec01d274a1f8390` |
| `organized/source_map.jsonl` | `6964e2261ea37ccb44a102bd9e48f87880223981871bb6a339c98a94440a25a1` |

（`normalized_sha256`、`source_map_sha256` 与 `organization_report.json` 一致；源包关键文件哈希与 `manifest.json` / `canonical.json` 一致，且哈希大小写按小写记录。）
