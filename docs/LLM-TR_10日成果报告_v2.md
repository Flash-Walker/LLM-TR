# LLM-TR 本地网页平台 MVP 十日成果报告（v2）

- 项目目录：`D:\KEA\LLM-TR`
- 报告日期：2026-12-18（Asia/Shanghai）
- 版本说明：v2 补入 D10-4 真机 profile 不匹配负例（lt18d_device_profile_mismatch_v1）；v1 保留为历史冻结版本。
- 计划依据：`LLM-TR_10个工作日工作计划_v1_20261217.md`
- 文档定位：D10（LT-18）最终验收报告；数字均可追溯到 `runs/`、`platform/backend/`、`web/docs/verify/` 中的冻结证据。
- 收尾范围：本次仅新增 `docs/` 下 3 个文件（本报告、最终冻结清单、最终测试记录）；未修改已锁定代码、`contracts/`、`web/dist/`、`runs/`、历史 manifest/证据；未启动 AVD、未启动 Replayer、未调用真实模型。

## 1. 总结论

**M1–M6 里程碑已达成，最终交付物 5/5 已具备；D10 七项验收问题为 7 项全部满足。** D10-4 已用真实 `Pixel_9` 设备补齐 profile 不匹配负例（`lt18d_device_profile_mismatch_v1`），在 reset 与 Replayer 之前被 `DEVICE_MISMATCH` 拦截；测试后设备 `font_scale` 已恢复 `1.0` 并复核基线 `MATCH`。

| 最终交付物 | 状态 | 证据位置 |
|---|---|---|
| 1. 本地网页（上传、运行列表、运行详情五态） | 已交付 | `web/dist/`（15 文件、387,341 B，指纹 `8d946646…`）；`web/docs/verify/LT-WO-17C_RECEIPT.md` |
| 2. 端到端演示运行目录 | 已交付 | A：`runs/lt11c_stage_b_real_v1/`；C：`runs/lt15_repeat_real_v3/`；负对照：`runs/lt13_device_replay_v81_negative_v1/`；profile 不匹配负例：`runs/lt18d_device_profile_mismatch_v1/` |
| 3. 四份契约 schema | 已冻结 | `contracts/trace-event-1.schema.json`、`graph-1.schema.json`、`device-profile-1.schema.json`、`replay-result-1.schema.json` |
| 4. 测试与文档（含一页报告） | 已补全 | 本报告（v2）、`docs/LLM-TR_10日最终测试记录_v2.txt`、`docs/LLM-TR_10日最终冻结清单_v2.json`（v1 保留）；后端 201 tests OK；D10-4 真机负例已落盘 |
| 5. 至少 2 个模型的缩减结果记录 | 已交付（经司令部变更授权） | `runs/lt16b_model_a_v1/`（`deepseek-v4.1-flash-1214`）、`runs/lt16b_model_b_v1/`（`qwen-max`） |

## 2. D10 七项验收逐项回答

| 编号 | 验收问题 | 结论 | 核验摘要 |
|---|---|---|---|
| D10-1 | 输入包是否强制 `steps.log + xml + apk + device_profile + VC`？缺项是否 fail-closed？ | **满足** | `platform/backend/package_store.py` 与契约校验强制输入项、哈希绑定和缺项拒绝；后端 10 模块 201 tests OK（失败即非 0）。 |
| D10-2 | 图是否包含显式节点、边、自环、访问次数、事件→状态映射？覆盖率是否如实显示？ | **满足** | `runs/graph_smoke_v1/graph.json`：12 nodes、17 edges、3 self_loops、70 event_state；12 个节点均含 `visit_count`（合计 70）；70 事件全覆盖：56 event-level（Monkey 50 + ScriptInfo 6）+ 14 boundary-only（Script 14），missing 0。SHA-256 `4121c5f2…`。 |
| D10-3 | 至少 2 个模型的候选 keep 是否记录 token、耗时、原始响应与校验结果？ | **满足** | 模型 A `deepseek-v4.1-flash-1214`：keep 6（33–38），tokens 6,992/2,982/9,974，耗时 23,510 ms，HTTP 200；模型 B `qwen-max`：keep 3（33/36/38），tokens 7,788/99/7,887，耗时 4,584 ms，HTTP 200；两者校验 9/9 PASS、无重试、`temperature=0`、`max_tokens=4096`、`timeout=180s`，计费调用共 2/2 次，已用尽授权。实际模型名与原计划列表不同，属于**司令部变更授权**（原列 `kimi-k3.1-pro` 与 doubao/qwen 中至少一个）。 |
| D10-4 | 回放前是否校验设备 profile？不匹配是否 `DEVICE_MISMATCH`？ | **满足** | `profile_compare.py` 与 `device_replay.py` 比较 20 个稳定字段；真机负例 `runs/lt18d_device_profile_mismatch_v1`（Pixel_9/emulator-5554）中 live `font_scale=1.15` vs baseline `1.0`，结果 `FAILED_DEVICE_MISMATCH`，`replay-result-1.json`（7,141 B，SHA-256 `11781941…`）为 `DEVICE_MISMATCH` / `NOT_EVALUABLE` / `target_reproduced=null`、`actual_action_count=0`；reset 与 Replayer 均未执行，schema 校验 PASS，自动清理 `clean=true`；测试后 `font_scale` 已恢复 `1.0` 并复核 `MATCH`。 |
| D10-5 | Oracle 是否给出具体 observed/expected/step/context？是否至少有一个负对照？ | **满足** | A/C 均得到 `COMPLETED + TARGET_VIOLATION + target_reproduced=true`；违规为 `TITLE_TRUNCATED_PREFIX`，`observed="f}&("`、`expected="f}&(<%xW"`、`step=38`、`pbt_id=pbt-03`、`event_id=wiki_rename102_v2-line-000038`、`evidence_path=replay/xml/replay_after.xml`，附 context 与 43 个证据文件。负对照 `lt13_device_replay_v81_negative_v1`：`COMPLETED + PRECONDITION_MISSING`，`target_reproduced=null`，`violation_details=[]`，原因 `TARGET_ACTION_NOT_IN_CANDIDATE`（候选缺失第 37 步目标动作，重命名弹窗仍开）。 |
| D10-6 | 是否还存在把 `bug_reproduced` 单一布尔值当最终结论的情况？ | **满足** | 正式链路以独立 Oracle 的 `oracle_status`、`target_reproduced`、`violation_details` 为结论；`replay_validation.py` 拒绝把 legacy `bug_reproduced` 当最终判定；UI 展示五态与证据。LT-10 早期假阳性 run 仅保留为历史，不参与最终结论。 |
| D10-7 | `runs/<run_id>/` 是否能从 request 追溯到原始证据与版本哈希？ | **满足** | A：`replay-result-1.json`（12,289 B，SHA-256 `3b4d59d2…`）记录 request `9e291ef3…`、source trace `7bc19caf…`、normalized `21bf1d6d…`、APK `fa74af46…`、profile `1b1411be…`、43 个证据文件；C：结果 SHA-256 `5e7259ac…`、request `573dc8e2…`。根目录与子目录证据完整，版本字段见各结果 `versions`。 |

## 3. 样本基线与关键运行

- 规范样本：`wiki_rename102_v2`，70 事件（Monkey 50 / Script 14 / ScriptInfo 6）、70 截图、105 XML、3 个 PBT 轮；APK 为 `org.wikipedia.alpha 2.7.50550-alpha-2025-11-17`（versionCode 50550）。
- 平台上传包：`uploads/pkg_cfde57d5823e9a96`；设备 profile hash：`1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402`；冻结设备档位为 Pixel_9 / `emulator-5554`。
- 图产物：`runs/graph_smoke_v1/graph.json`（SHA-256 `4121c5f2518b34fab71a60761ecea0231f89a0c8e901ae7fd01c9ed3e520db3d`）。

| Run | 定位 | 执行 / Oracle 结论 | 关键字段 |
|---|---|---|---|
| `lt11c_stage_b_real_v1` | 有效正例重复 A | `COMPLETED` / `TARGET_VIOLATION` | `target_reproduced=true`；violation 1 条（step 38，`f}&(` vs `f}&(<%xW`）；actual actions 4；skipped 2；根 job `replay-97b18e494f70` |
| `lt15_repeat_real_v3` | 有效正例重复 C（与 A 对照一致） | `COMPLETED` / `TARGET_VIOLATION` | 全部结论字段与 A 一致（LT-15E 对照 MATCH）；根 job `replay-41f5e8e164a8` |
| `lt13_device_replay_v81_negative_v1` | 负对照 | `COMPLETED` / `PRECONDITION_MISSING` | `target_reproduced=null`；`violation_details=[]`；`TARGET_ACTION_NOT_IN_CANDIDATE`；独立设备入口，未由根 API ingest |
| `lt18d_device_profile_mismatch_v1` | D10-4 真机 profile 不匹配负例 | `FAILED_DEVICE_MISMATCH` / `NOT_EVALUABLE` | live `font_scale=1.15` vs baseline `1.0`（仅此 1 字段不同）；`target_reproduced=null`；`actual_action_count=0`；reset/Replayer 未执行；`replayer_stdout.log` 为 `replayer was not executed in this attempt`；schema PASS；cleanup `clean=true` |
| `lt15_repeat_real_v2` | 事故无效样本（保留只读） | `REPLAY_INTERRUPTED` / `INFRA_ERROR` / `NOT_EVALUABLE` | 根目录无 `replay-result-1.json`；`target_reproduced=null`；**明确排除，不计为正例** |

**模型缩减结果（LT-WO-16B，真实调用共 2 次）**

| 模型 | 调用 ID | keep 行号 | tokens（prompt/completion/total） | 耗时 | 校验 | 原始响应 |
|---|---|---|---|---|---|---|
| A `deepseek-v4.1-flash-1214` | `llmcall-08f6beec428f` | 6（33–38） | 6,992 / 2,982 / 9,974 | 23,510 ms | 9/9 PASS，HTTP 200，stop | 369 B，SHA-256 `c95a866d…` |
| B `qwen-max` | `llmcall-760e21e379f0` | 3（33/36/38） | 7,788 / 99 / 7,887 | 4,584 ms | 9/9 PASS，HTTP 200，stop | 323 B，SHA-256 `70782660…` |

两模型 prompt 完全一致（SHA-256 `fb9718c6…`），与 `runs/graph_smoke_v1/reducer_prompt.txt` 一致；无 retry、无 best-of。**边界说明：** A/C 真机回放使用的是 mock reducer 生成的 6 事件候选（manifest 中 `mock=true`、`real_model_called=false`），模型 A 的 keep 集合恰好同为 33–38 行，但属于独立运行；LT-16B 两个模型结果仅是 reducer 级结果，未送入设备回放/Oracle，不能表述为“模型 A 驱动了真机回放”。

## 4. 本地网页与演示验收（LT-17C）

- 最终 `web/dist/`：15 文件 / 387,341 B，指纹 `8d946646d945f839dd3febd9dfc6bbf8737896b6d84c449d2e55dc635d1b12e0`（规则：按路径排序后 `path<TAB>sha256<TAB>bytes + LF` 的 SHA-256）。
- LT-17C 重采：112/112 checks PASS，页面错误/控制台错误 0；259 次请求均为 GET；桌面 13/13 与 17A 逐字节一致，移动 18/18 与 17B 一致；390 与 360 视口横向溢出均为 0；36 张截图；`lt17c_file_hashes.json` 374 条、0 mismatch。
- 最终桌面演示录屏：`web/docs/verify/lt17c_demo_full_flow.mp4`，112.561 s、1440×900、10 fps、1126 帧、33,907,177 B，SHA-256 `50e859022ae4c862745bb77f77c2eff5610b68070ec379e3ea49bedb8dd83271`。
- 最终海报：`web/docs/verify/lt17c_demo_poster.png`（580,200 B，SHA-256 `97ecc866…`）。

![LT-17C 最终海报](../web/docs/verify/lt17c_demo_poster.png)

![LT-17C 移动端 C 详情（390×844 视口）](../web/docs/verify/lt17c_runC_390_viewport.png)

## 5. 测试与启动/复现

- 后端最终回归（Python 3.9.13）：10 个测试模块 **Ran 201 tests in 112.862s / OK**，退出码 0，wall 116.059 s；原始输出见 `docs/LLM-TR_10日最终测试记录_v2.txt`（含 v1 原始输出与 D10-4 真机负例复核附录）。
- Web/Node 既有回归（`web/docs/verify/lt17c_test_results.json`，LT-17C 未改代码）：`web_py39` 43 OK、`web_conda` 43 OK、`node_replay` 9 pass / 0 fail。
- 默认本地启动：在 `D:\KEA\LLM-TR` 执行 `py -3.9 -B platform\backend\api.py --port 8000`，打开 `http://127.0.0.1:8000`。
- 只读演示启动：`py -3.9 -B platform\backend\api.py --port 8000 --read-only --runs-root D:\KEA\LLM-TR\runs`（只读观察者为展示通道，不触发真实回放）。
- 复现后端测试：见 `docs/LLM-TR_10日最终测试记录_v2.txt` 中的完整 `python.exe -B -m unittest ...` 命令。

## 6. 已知限制与未解决项（如实列出）

| 项目 | 状态与影响 | 后续建议 |
|---|---|---|
| LT-14 受限 LLM locator | **未实现**（计划允许砍） | 若论文演示需要，另立工单；不得写成已完成 |
| 模型选择与计划差异 | 实际为 `deepseek-v4.1-flash-1214 + qwen-max`，已由司令部变更授权；2/2 预算已用尽 | 不追加调用；报告已注明差异 |
| 模型结果未接真机回放 | LT-16B 仅 reducer 级验证；A/C 回放候选来自 mock reducer | 若需“真实模型→回放→Oracle”证据，需另批预算与设备工单 |
| `runs/` 目录数与 API 列表数 | 磁盘 27 个目录；此前 `/api/runs` 9 条（本轮未启动 API 复测）；新增 lt18d 有完整 manifest/request；LT-16B 两个中间目录无 manifest/request | 作为审计边界记录，不补写历史 manifest |
| UI/证据细小差异 | UI `FIXTURE null` 而 artifact 为 `fixture=false`；259 次请求含 13 次外部 CDN 静态图 GET；移动截图为 Chromium 390/360 视口非真机；只读演示不是现场回放 | 演示时口头说明；如需完全离线可后续内置该静态图 |
| 录屏编码 | `mp4v/FMP4`、无音轨，部分播放器可能不兼容 | **暂不转码**；若演示机不认，再用带 ffmpeg 的环境转 H.264 并登记新哈希 |
| 锁文件 | `.runs.llm-tr-backend.lock`（450 B，SHA-256 `d8acf78a…`）为运行锁文本，OS 锁已释放 | 不当 run 证据；冻结清单中单独标注排除 |
| 设备历史标签 | A/C 等历史 run 保留旧任务标签（如 LT-WO-12C） | 不回写历史证据；以计划中的 A/C 对照关系说明 |
| D10-4 负例入口 | 走 device_replay.py 正式设备入口（未由根 API ingest）；临时修改的 Pixel_9 ont_scale 已恢复 1.0，复核 profile MATCH（0 diff） | 作为设备级证据；设备已关机、无残留进程/端口 |

## 7. 冻结清单与追溯入口

- 最终冻结清单：`docs/LLM-TR_10日最终冻结清单_v2.json`（列出报告、测试记录、核心代码、契约、关键 run、模型结果、演示材料与哈希；清单自身不入自哈希）；v1 清单保留为历史版本。
- D10-4 真机负例回执：`docs/LLM-TR_D10-4真机Profile不匹配负例回执_v1.md`（含构造过程、恢复复核与关键哈希）。- 后端模型回执：`platform/backend/LT-WO-16B_RECEIPT.md`、`LT-WO-16B_EVIDENCE.json`、`LT-WO-16B_FILE_HASHES.json`。
- Web 演示回执：`web/docs/verify/LT-WO-17C_RECEIPT.md`、`lt17c_e2e_assertions.json`、`lt17c_file_hashes.json`、`lt17c_final_dist.json`。
- 冻结外部 Replayer 基线：`Replayer_Mode1.py`（LT-10 使用的 v8.1，SHA-256 `eb226d009e52246fddbe06ea5362b9dca6b8d62e0362b912c0eac4321e7ae39b`）；本报告不改该文件。
- 安全边界：真实模型 key 不写入仓库、README、日志或 `runs/`；任何后续调用须重新获得授权。