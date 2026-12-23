# LT-27 回执：运行详情页 06「产物」区改版（RR / 缩减时间 / 可读操作序列 / 原始产物折叠）

- 任务：LT-27（司令部新增前端改进）
- 状态：已实施并通过真实浏览器验收，等待司令部验收
- 日期：2026-12-23T14:35:13+08:00
- 修改源码：`web/src/pages/runs/detail.vue`（唯一前端源码改动；其余为守卫测试 revision 断言、构建产物、验收脚本与记录）
- 后端：保持在线，`127.0.0.1:8000`，PID **145132**，`/api/health` = `ok` / `0.4.0` / reduction `real-model` / `deepseek-chat` / `real_model_called=false`；未重启、未停服
- 基线：`web/docs/verify/lt25_file_hashes.json` 升至 **LT-27 revision 8**，最终 entries **588**，**0 mismatch**
- 构建：`web/dist` 重建（16 文件），指纹 `68b4bcd30b582c1214260f5a4207be0d2b1de17afcb87c5dd687b0573f2b5738`

## 1. 问题与目标

06「产物」原先把 JSON artifact 列表直接堆在最前面，用户看不到「缩减了多少 / 花了多久 / 最终保留了哪些动作 / Oracle 为什么判违规」。LT-27 改为 **outcome-first**：先给 RR 与缩减时间，再给可读操作序列和 Oracle 落点，最后把原始产物收进默认折叠的 `原始产物文件（Raw Artifacts）`；请求（request）字段面板后移到操作序列之后，不再抢占首屏。

## 2. 实现口径（全部实时读取 run 产物/API，不硬编码）

### 2.1 RR（缩减率）
- 明确口径：**按事件数（events）**；公式 `RR = 1 - 保留事件数 / 原始事件数`。平台当前没有其他缩减率字段，本卡片由数据实时计算，不写死结果。
- 原始事件数优先取 `result.validation.events_total`，缺失时回退 `run.graph.summary.event_count`；保留事件数取 `candidate.keep_count`（缺失时取 `candidate_keep.keep` 长度）；任一缺失显示 **未记录**，不估算、不伪造。
- 同时展示 `原始 N 事件 → 保留 M 事件（丢弃 N-M）` 及代入数字的公式。
- 实测：
  - LT-23 `lt23_create_ds_5556_02`：**RR 75.9%**，`原始 29 事件 → 保留 7 事件（丢弃 22）`，公式 `1 - 7 / 29 = 75.86%`
  - LT-21 `lt21_real_ds_5556_v4`：**RR 94.2%**，`原始 103 事件 → 保留 6 事件（丢弃 97）`，公式 `1 - 6 / 103 = 94.17%`
  - mock `lt20_real_5556_v3`：**RR 94.2%**，`原始 103 事件 → 保留 6 事件（丢弃 97）`

### 2.2 缩减时间
- 真实模型 run：读取 `reducer_model_call.json` 的 `latency_ms`（缺失时才回退 `candidate_keep.json` 的 `model_call.latency_ms`，再回退 `finished_at - started_at`），展示秒与毫秒、模型名、`call_id`，并标明来源文件。
- 管线总耗时：`run.created_at → run.updated_at` 的全流程墙钟时间（未回放 run 仅含缩减与校验），与模型调用耗时**分开展示**；时间戳缺失时显示 **未记录**。
- mock run：模型调用耗时固定显示 **规则基线（mock）**，副说明 **无模型调用（未调用真实模型，不伪造耗时）**；管线总耗时正常显示。
- 实测：
  - LT-23：模型调用 **1.211 秒（1211 ms）**；管线总耗时 **2 分 46.7 秒（166.7 秒）**
  - LT-21：模型调用 **1.429 秒（1429 ms）**；管线总耗时 **2 分 7.8 秒（127.8 秒）**
  - mock `lt20_real_5556_v3`：**规则基线（mock）/ 无模型调用**；管线总耗时 **2 分 13.2 秒（133.2 秒）**

### 2.3 最终结果的操作序列
- 以 `candidate_keep.keep` 顺序为准，逐事件展开为时间线：序号（01…）、动作类型（`click` / `setText` / 边界标记）、目标控件或点击坐标、输入文本、源事件行号 `Lx` 与 `event_id`。
- 数据来源：`replay/events.jsonl`（保留事件、执行/跳过状态、边界）+ `replay/candidate.jsonl`（`Info` 里的 `method/params`，如 `setText` 的 `resourceId` 与文本、`click` 的坐标）。
- 无回放产物的旧/mock run：回退 `graph_build_report.json` 的事件类型与行号；未记录的目标控件/输入文本明确显示 **未记录（该 run 尚未回放，未生成 replay/candidate.jsonl）**，不编造动作名称或目标。
- 锚点/边界/违规标记：
  - `validation.anchors.required`（兼容数组）按 `event_id` 映射为 `锚点 · 轮次起点 / 关键输入 / 失败边界`；
  - 失败边界边界事件（`pbt_fail` / `ScriptInfo state=fail`）标注 `失败边界`；
  - `replay-result.violation_details` 按 `event_id` 映射为红色高亮步骤，带 `违规证据` 徽标，并展开 `code / expected / observed / evidence_path`；
  - 顶部 Oracle banner 显示 `oracle_status`、`target_reproduced`、`verdict.kind` 与关键违规步摘要，与高亮步骤一一对应。
- 实测 LT-23 共 **7 步**（L1 轮次起点锚点；L2–L4 click；L5 `setText` → `org.wikipedia.alpha:id/text_input`，输入 `P$<bHtzH`，关键输入锚点；L6 click；L7 失败边界 + 违规证据 `TITLE_TRUNCATED_PREFIX`，期望 `P$<bHtzH` → 观测 `P$`，证据 `replay/xml/replay_after.xml`）。
- 实测 LT-21 共 **6 步**（L14 轮次起点；L15–L16 click；L17 `setText` 输入 `:xXL<2+-`；L18 click；L19 失败边界 + `TITLE_TRUNCATED_PREFIX`，期望 `:xXL<2+-` → 观测 `:xXL`，证据 `replay/xml/replay_after.xml`）。
- 实测 mock `lt20_real_5556_v3` 共 **6 步**（L14–L19），序列、锚点与违规步骤同样正常展示。
- 序列末尾标明数据来源（`replay/events.jsonl + replay/candidate.jsonl` 或 `graph_build_report.json` 回退）。

### 2.4 原始产物文件（Raw Artifacts）
- 保留原有完整 artifact 列表（文件名、大小、sha256、media_type），但默认折叠在 `原始产物文件（Raw Artifacts）` 按钮下（`aria-expanded=false`），首屏不显示原始文件行。
- 点击展开后每行保留 `打开` 并新增 `下载`；再次点击收起。
- 实测 LT-23 展开后 97 个 artifact 行，每行均有 `打开` + `下载`，默认状态无 `.raw-artifacts__body`。

### 2.5 版式与兼容
- 06 节顺序：`RR / 缩减时间` 两列卡片（≤720px 单列）→ `最终结果 · 操作序列`（Oracle banner + 时间线）→ `请求 · 输入` 面板（后移）→ `原始产物文件（Raw Artifacts）`（折叠）。
- 保持现有中英层级：自然中文标题/说明为主，技术字段（`RR`、`reducer_model_call.json`、`click`、`setText`、`pbt_fail`、`TITLE_TRUNCATED_PREFIX` 等）与徽标保留英文。
- 未改后端、未改 `tests/test_web_api_contract.py`（SHA-256 `f1ce3d93d77bd0d4eddaad894817399bc00af8e9ae0a4ca989885a016376c5c7`，历史字节不变）、未改历史 manifests/旧 run/旧截图/旧回执；LT-26 scroll-spy 行为保留，滚动到 06 时 active 仍为 `artifacts`。

## 3. 真实浏览器验收（Puppeteer + Edge headless，只读）

- 脚本：`web/docs/verify/lt27_artifacts_capture.mjs`
- 结果：`web/docs/verify/lt27_artifacts_assertions.json`
- **160/160 checks 通过，45 张截图，0 page errors / 0 console errors。**
- 视口：真实 DeepSeek run `lt23_create_ds_5556_02`、`lt21_real_ds_5556_v4` 各覆盖 **1440×900 / 1920×1080 / 390×844 / 360×800**；mock run `lt20_real_5556_v3` 覆盖 1440×900 / 390×844；合计 10 个 run×viewpoint 组合。
- 断言：RR 数值/流程/公式与 API 一致；真实模型时间来自 `reducer_model_call.json`、mock 显示规则基线/无模型调用；管线总耗时独立存在；Oracle 与违规步骤/证据匹配；序列事件 ID 顺序与 keep 一致、动作/目标/输入/行号正确、锚点徽标齐全；Raw Artifacts 默认折叠、可展开、行数等于 API artifact 数、打开/下载按钮齐全、可再次收起；文档与关键节点无横向溢出；滚动到 06 时 scroll-spy active 为 `artifacts`。
- 实测评测矩阵（每项 overflow 均为 0）：

| run | 视口 | RR | 模型调用耗时 | 管线总耗时 | 步骤数 | 横向溢出 |
|---|---|---|---|---|---|---|
| lt23 | 1440 | 75.9% | 1.211 秒（1211 ms） | 2 分 46.7 秒（166.7 秒） | 7 | 0 px |
| lt23 | 1920 | 75.9% | 1.211 秒（1211 ms） | 2 分 46.7 秒（166.7 秒） | 7 | 0 px |
| lt23 | 390 | 75.9% | 1.211 秒（1211 ms） | 2 分 46.7 秒（166.7 秒） | 7 | 0 px |
| lt23 | 360 | 75.9% | 1.211 秒（1211 ms） | 2 分 46.7 秒（166.7 秒） | 7 | 0 px |
| lt21 | 1440 | 94.2% | 1.429 秒（1429 ms） | 2 分 7.8 秒（127.8 秒） | 6 | 0 px |
| lt21 | 1920 | 94.2% | 1.429 秒（1429 ms） | 2 分 7.8 秒（127.8 秒） | 6 | 0 px |
| lt21 | 390 | 94.2% | 1.429 秒（1429 ms） | 2 分 7.8 秒（127.8 秒） | 6 | 0 px |
| lt21 | 360 | 94.2% | 1.429 秒（1429 ms） | 2 分 7.8 秒（127.8 秒） | 6 | 0 px |
| mock | 1440 | 94.2% | 规则基线（mock） | 2 分 13.2 秒（133.2 秒） | 6 | 0 px |
| mock | 390 | 94.2% | 规则基线（mock） | 2 分 13.2 秒（133.2 秒） | 6 | 0 px |

- 截图文件名（45 张，均位于 `web/docs/verify/`）：`lt27_<tag>_<vp>_artifacts.png`（06 顶部：RR/时间/序列头）、`_sequence.png`（Oracle banner + 前几步）、`_sequence_end.png`（末步违规证据高亮）、`_raw.png`（折叠 Raw Artifacts）、`_full.png`（1440/390 全页）、`lt27_lt23_1440_raw_expanded.png`（展开后的原始文件与打开/下载）。
- 已目视复核：`lt27_lt23_1440_artifacts.png`、`lt27_lt23_1440_sequence.png`、`lt27_lt23_390_artifacts.png`、`lt27_lt23_390_sequence_end.png`、`lt27_lt23_360_sequence_end.png`、`lt27_lt23_390_raw.png`、`lt27_lt23_1440_raw_expanded.png`、`lt27_lt23_1920_artifacts.png`、`lt27_lt21_1440_artifacts.png`、`lt27_lt21_390_artifacts.png`、`lt27_mock_1440_artifacts.png`；版式清晰、非法断词/溢出未见。说明：截图脚本已弃用整元素拼接截图（sticky nav 会出现在拼接中段），改为滚动到目标位置的视口截图。

## 4. 构建、备份与哈希

- 改前备份（全部 `.bak_lt27_pre_20261223`，SHA-256 见 `lt27_backup_record.json`）：
  - `web/src/pages/runs/detail.vue.bak_lt27_pre_20261223`（125269 bytes，`56559c92d9b23dd7a569a9aab9ad9ab6b442d42a693d6b07c4b4aa3beed4a46c`）
  - `tests/test_web_lt14.py` / `test_web_lt15e.py` / `test_web_lt17b.py` 同名备份
  - `web/docs/verify/lt25_file_hashes.json.bak_lt27_pre_20261223`（`c6524056afab5b39b95080223fe7336f1803d6777d8e1dc56e718f2dc072249c`）
  - 旧 16 文件 dist：`web/dist.bak_lt27_pre_20261223_dist/`
- 源码改后 `detail.vue` SHA-256：`f9a0d53a5752d321a63e876cf2e9314811eb2668cb5409443613da26d32bdcac`
- 构建记录：`web/docs/verify/lt27_build_record.json`（16 文件，指纹 `68b4bcd30b582c1214260f5a4207be0d2b1de17afcb87c5dd687b0573f2b5738`，`build_inputs` 19 项，日志 `experiments/lt27_ui_work/build_lt27.log`）
- 基线：`lt25_file_hashes.json` → schema `llm-tr-lt25-file-hashes-1`、task `LT-27`、revision **8**、entries **588**、**0 mismatch**；历史 manifests 不变，runtime lock 未纳入（后端在线）。

## 5. 回归

- Node：**16/16** 通过（`experiments/lt27_ui_work/node_tests_lt27_final.log`）
- Web Python：**43/43** 通过（`experiments/lt27_ui_work/web_tests_after_baseline.log`；含 `test_web_api_contract.py`、`test_web_lt14/15b/15e/17b/m3_package`）
- 平台后端：**201/201** 通过（`experiments/lt27_ui_work/backend_tests_lt27_final.log`）
- 浏览器：**160/160**，45 截图，0 error（`lt27_artifacts_assertions.json`）
- 汇总：`web/docs/verify/lt27_regression.json`

## 6. 边界与未改项

- 未触碰 `5554`；未启动云设备或新的真实回放；`real_model_called=false`。
- 仅使用现有 run 的只读产物/API 验收；未造新 run、未改历史 run/报告/冻结清单/旧证据/旧 manifests。
- 未改后端源码、未重启后端：PID 145132 仍监听 `127.0.0.1:8000`；provider 条目名/key/endpoint 未写入任何文件或回复。
- LT-24 OmniNotes #938 仍为历史暂停项，未推进。

## 7. 证据清单

见 `web/docs/verify/LT27_EVIDENCE_MANIFEST.json`（含 screenshots、assertions、build/backup/startup/regression、receipt、日志与基线备份）。
