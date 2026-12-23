# LT-WO-15A 失败/中止回执：D9 第二次同配置端到端重复运行未通过

- **结论：FAIL / ABORTED（未通过，已立即停住保留现场）。** 第 2 次 run `lt15_repeat_real_v2` 在 **REPLAYING** 阶段被**外部并发启动的只读后端**（127.0.0.1:8001，另一个 DSH 会话，默认无 adapter）触发的启动恢复（auto-recovery）标记为 `VERDICT / replay_interrupted`：`replay.status=INTERRUPTED`、`execution_status=INFRA_ERROR`、`oracle_status=NOT_EVALUABLE`、`target_reproduced=null`、`is_replay_result=false`，**无根 `replay-result-1.json`**。**LT-WO-15A 重复 #2 未达成**；未重试、未改代码/契约、未手工拼接/伪造成结论。
- 失败现场：`runs/lt15_repeat_real_v2/`（根 run，96 文件/6,641,854 B，**无根结果**）与 `runs/lt15_repeat_real_v2__device/`（子 run，89 文件/6,436,691 B，**已独立跑完** `COMPLETED + TARGET_VIOLATION` 并 clean 清理，但**未被后端 ingest/验收**）；子 run 证据已保留审计。
- 根因（外部）：`2026-12-18 09:54:18/19` 另一个 DSH 会话（`DeepSeek Harness.exe` PID 69628 → PowerShell 65784 → python PID 71548）启动 `python.exe -X utf8 -B platform\backend\api.py --port 8001`（默认 `replay_adapter=none`），**共享默认 `runs/`**；其 `RunService.__init__` 启动恢复扫描到我们仍在 **REPLAYING** 的 `replay-00f2dbacb3b5`，于 `09:54:21` 依据 fail-closed 规则将其写为 `INTERRUPTED/INFRA_ERROR`，关闭了根 job。
- 独立佐证：该并发会话随后生成的 `web/docs/verify/lt15_repeat_compare.md`（09:58:37 首版，10:01:54 更新；LT-WO-15B A 只读对照，后端 8001，仅 GET 63 次）明确记录：B `lt15_repeat_real_v2` 为 `VERDICT/replay_interrupted`、**未通过验收、不是有效重复运行**，`pair MISMATCH`，“等待甲 LT-WO-15A 排查重跑与正式验收；B 段未开始”。
- 处置：触发后仅一次 `POST /replay`、子 run 仅 1 次 reset、无重试、无 `-wipe-data`、无真实 LLM；本服务（8000）已停止，设备已释放（adb 空、5554 空闲、无 emulator/qemu）；外部 8001 及其并发会话随后于 **约 10:07 自行结束**（未由我们终止，最终 8000/8001/5554 均空闲、无 python/emulator）；**未改动** `lt11c_stage_b_real_v1`、`...__device`、LT-13、uploads、platform/device、后端代码/契约及既有 runs（`web/`/`tests/` 的并发新增见 §6，均由 LT-15B 会话产生）。

> 配套文件：[LT-WO-15A_INCIDENT_EVIDENCE.json](<LLM-TR/platform/backend/LT-WO-15A_INCIDENT_EVIDENCE.json>)（现场证据：时间线、外部进程、8001 响应、根/子状态、run.log、cleanup、对比数据）；[LT-WO-15A_INCIDENT_FILE_HASHES.json](<LLM-TR/platform/backend/LT-WO-15A_INCIDENT_FILE_HASHES.json>)（根/子 run 全量文件哈希、未改资产树摘要/关键哈希、阶段 B 对照差异、并发 web 文件哈希）。

## 1. 失败事实与根因证据

| 项 | 证据 |
|---|---|
| 外部并发后端 | PID 71548 `python.exe -X utf8 -B platform\backend\api.py --port 8001`，启动于 **09:54:19**；父 PowerShell 65784（09:54:19）；祖先进程 `DeepSeek Harness.exe` PID 69628（09:54:18，`dsh-subprocess-local\lib\runner.js -- powershell ... api.py --port 8001`） |
| 外部 8001 配置 | `GET http://127.0.0.1:8001/api/health`：`launch_options={replay_adapter:"none", allow_real_device:false, allow_oracle_verdict:false}`、`replay_real_device_enabled=false`、`oracle_verdict_capability=false`（未启动设备；为只读对照会话） |
| 外部 8001 观测 | `/api/runs` 中 `lt15_repeat_real_v2`：`state=VERDICT, status=replay_interrupted, device_started=false, replay_started=true, updated_at=2026-12-18T01:54:21.758Z` |
| 根因机制 | 生产后端默认 `runs_root=D:\KEA\LLM-TR\runs`；任一 `RunService.__init__` 都会执行 `_recover_interrupted_replay_jobs()`（fail-closed）。外部 8001 启动时我们 job 仍为 REPLAYING（09:53:55 入队、09:53:58 子进程启动、09:54:21 被恢复），共享 runs root 导致恢复把活跃 job 标记中断。**不是本服务重启，也不是本服务或设备脚本报错。** |
| 本服务日志 | 8000 仅收到一次 `POST /api/runs/lt15_repeat_real_v2/replay`（202），无第二次；启动/健康/创建/轮询均正常；服务在采集后停止 |
| 触发前检查 | 09:49:50 预快照时无 8001、无 emulator/qemu、adb 空、5554/8000 空闲；09:52 预检仍无 8001；外部 8001 于 09:54:18 才出现 |
| 并发会话报告 | `web/docs/verify/lt15_repeat_compare.md`（09:58:37 首版，**10:01:54 更新**；`lt15_repeat_compare.json`）：`status=MISMATCH`，B 已落盘但未通过验收；只读（仅 GET，63 次；8001 `launch_options=none`）；“等待甲 LT-WO-15A 排查、重跑并正式验收；B 段（platform/device）未开始” |
| 外部会话结束 | 并发 LT-15B 会话在 10:03–10:07 继续写入 web 对照截图/断言/备份与 `tests/test_web_lt15b.py`；其 8001 与临时 8000 后端均于约 10:07 自行停止；10:07:40 后 8000/8001/5554 全空闲、无 python/emulator/qemu/DSH（未由我们终止） |

## 2. 时间线（Asia/Shanghai）

| 时间 | 事件 |
|---|---|
| 09:49:50 | 预快照完成：20 个既有 run（含 114 关键文件哈希）、web 18,004 文件、uploads/device/backend 等；无 8001，设备空闲 |
| 09:53:31 | 本服务启动：`py -3.9 -B platform\backend\api.py --replay-adapter local-device --allow-real-device --allow-oracle-verdict`（PID 65728，8000；health: local-device/real=true/oracle=true/staging 0） |
| 09:53:39 | `POST /api/runs` 创建 `lt15_repeat_real_v2` → **201 VALIDATED**；package `pkg_cfde57d5823e9a96`、profile `1b1411be…8402`、候选 6 events/4 actions（keep 33–38）、根请求 1,649 B `06b23b2f…`（与 manifest.request 一致）；无 child/staging |
| 09:53:55 | **唯一一次** `POST /api/runs/lt15_repeat_real_v2/replay` → **202**，`job_id=replay-00f2dbacb3b5`；`QUEUED→REPLAYING` |
| 09:53:58 | progress `device-subprocess-starting`：child `lt15_repeat_real_v2__device`，runner real，v8.1；emulator PID 65788 启动（Pixel_9, port 5554） |
| **09:54:18/19** | **外部 DSH 会话启动 `api.py --port 8001`（默认无 adapter）** |
| **09:54:21** | 外部 8001 启动恢复写根 `manifest.json`：`VERDICT/replay_interrupted/INFRA_ERROR/NOT_EVALUABLE/target=null/REPLAY_INTERRUPTED`（`recovered_from=REPLAYING`） |
| 09:54:23 | 本服务轮询（第 10 次）观测到 `VERDICT/replay_interrupted`；本服务 worker 已无活跃 job；已启动的 `device_replay.py` 子进程继续运行（未中止，以便其自身完成设备清理） |
| 09:54:36–09:54:47 | 子进程 boot 完成（38.2s）、install PASS、profile gate match `1b1411be…` |
| 09:54:54–09:55:37 | IME `gboard-show-ime` ready；**1 次 reset**（09:55:01 开始，09:55:32 rc=0 lists `[alpha,beta,gamma]`）；binding valid target_row=beta；pre-replay gate PASS |
| 09:55:56–09:56:02 | Replayer v8.1 rc=0（18.6s）；独立 Oracle `TARGET_VIOLATION target=True`；IME restore `restored=True errors=[]` |
| 09:56:24–09:56:26 | 子进程 emulator stop clean、serials=[]、processes=0；child `replay-result-1.json` 写入（11,920 B，`COMPLETED + TARGET_VIOLATION`）；child 结束 |
| 09:56:26 | `LocalReplayAdapter` 返回：因根 run 已是 `VERDICT/INTERRUPTED`，worker 丢弃结果（**不写根 `replay-result-1.json`**，`is_replay_result=false`）；adapter 已将 88 个子 run 文件复制到根 `replay/`（审计保留，不暴露为结果） |
| 09:56:32 | 设备空闲：adb 空、5554 空闲、无 emulator/qemu；child cleanup clean/IME restored |
| 09:57:24 | 后快照：既有资产不变；新增根/子 run；web 新增 3 个并发 LT-15B 对照文件 |
| 09:58:37–10:01:54 | 并发 LT-15B 对照报告落盘并更新（`generated_at=10:01:54`；仍 MISMATCH；B 未验收；等待甲重跑；B 段未开始）；外部 8001 仍运行 |
| 10:03–10:07 | 并发 LT-15B 继续写 web 对照截图/断言/备份/哈希（最终 web +14 新增、2 既有 `verification.md`/`lt14_file_hashes.json` 由其更新并带自身 `.bak_lt15b_pre_*` 备份）及 `tests/test_web_lt15b.py`；其 8001/临时 8000 后端于约 10:07 自行停止 |
| 10:07:40 | 环境清空：8000/8001/5554 均无监听；adb 空；无 emulator/qemu/python/DSH；LT-15B 会话结束（非我们终止） |
| 09:5x–10:08 | 本服务已停止（8000 释放）；未重试、未重启、未改代码/契约；最终证据在 10:08 捕获 |

## 3. 新 run 预期 vs 实测（根 `lt15_repeat_real_v2`）

| 预期（工单） | 实测 | 判定 |
|---|---|---|
| `status=ok` | `status=replay_interrupted` | **FAIL** |
| `execution_status=COMPLETED` | `execution_status=INFRA_ERROR` | **FAIL** |
| `oracle_status=TARGET_VIOLATION` | `oracle_status=NOT_EVALUABLE` | **FAIL** |
| `target_reproduced=true` | `target_reproduced=null` | **FAIL** |
| `is_replay_result=true` | `is_replay_result=false`；无根结果；`GET replay-result` 409 `REPLAY_RESULT_UNAVAILABLE` | **FAIL** |
| `device_started=true` | 根 manifest `device_started=false`（恢复路径在 adapter 返回前写入；实际子进程已启动设备，见子 run 日志；fail-closed 根状态不伪造成功） | **FAIL/偏差** |
| `fixture=false`、`real_model_called=false` | 根 `real_model_called=false`；adapter_metadata 未写入（root job 已中断）；子 run real/no_real_llm=true、agent_model=null | 部分 |
| 6 events / 4 actions，skipped 2 | 根候选 6/4（keep 33–38）；子结果 `6/4/4`、skipped 2（33/38 PBT） | 配置正确；根未验收 |
| 43 个 `replay/...` 证据文件 | 子结果 43 项（`xml/...` 等原始路径）；根 `replay/` 有 88 个 adapter 复制文件（含 43 evidence 对应文件），但**无根结果**，未被校验/暴露 | **未达标** |
| violation 字段 `observed=f&(`、`expected=f&(<%xW`、`step=38`、`pbt-03`、`TITLE_TRUNCATED_PREFIX`、`event_id=…000038` | 子 run `replay-result-1.json` 中完全一致；根无结果，不构成验收 | 子证据保留；根未达标 |
| 根/子请求绑定分离 | 根请求 1,649 B `06b23b2f…`；子请求 46,874 B `c888a94e…`；根 manifest 存储的 `request_binding` 为恢复时（09:54:21）值：root-only、child=null、separate=false（早于 adapter 复制）；外部 8001 读取时 `request_binding_current` 显示 child `c888a94e…`、separate=true；无根结果故未做接受级绑定校验 | **未验收** |
| 根/子 cleanup clean、IME 恢复、模拟器停止 | **子 run**：clean=true、ime_restored=true、adb_serials=[]、5554=false、emulator/qemu=[]、emulator_stop stopped/clean、before_apply==after_restore；**根 run**：无 cleanup（未完成 ingest） | 子 clean；根未完成 |
| 服务停止、8000/5554 释放、staging 空 | 本服务已停止；8000/5554 空闲；adb 空；无 emulator/qemu；staging 空；外部 8001（及其临时 8000）运行至约 10:07 自行结束，最终 8000/8001/5554 均空闲（未由我们终止） | 本服务/设备已清理；外部会话已自行收口 |

**子 run 保留证据（不替代根验收）**：`runs/lt15_repeat_real_v2__device/` 89 文件/6,436,691 B；`replay-result-1.json` 11,920 B `7c9aa09d…`（`COMPLETED + TARGET_VIOLATION`、target=true、6/4/4、skipped 2、violation 1、evidence 43）；`oracle_result.json` 11,364 B `238f55ac…`；独立只读校验（`allow_oracle_verdict=True`、expected `1b1411be…`、`require_device_profile=True`）→ valid=true、errors=[]、warnings=[INPUT_HASH_UNVERIFIABLE×2]（raw child 无后端输入记录）、7/7 checks PASS；`cleanup_verification.json` clean=true/ime_restored=true；`emulator_stop.json` stopped/clean；`ime_environment.json` restored=true、before/after_restore 一致；`run.log` 完整记录 1 次 reset、Replayer rc=0、TARGET_VIOLATION。**该结果未写入根 run、未作为 LT-15A 重复运行验收，也不得据此宣称通过。**

## 4. 与 `lt11c_stage_b_real_v1`（重复 #1，PASS）对照表

| 维度 | 重复 #1 `lt11c_stage_b_real_v1`（已通过） | 重复 #2 `lt15_repeat_real_v2`（本次失败） |
|---|---|---|
| 触发/结束 | 2026-12-17 20:19:21 → 20:22:09（约 168 s） | 2026-12-18 09:53:55 → 根 09:54:23 中断（子进程 09:56:26 结束） |
| job_id | `replay-97b18e494f70` | `replay-00f2dbacb3b5` |
| 状态链 | UPLOADED→NORMALIZED→REDUCED→VALIDATED→QUEUED→REPLAYING→VERDICT（7 段） | 同样 7 段，但末段为恢复写入：`recovered interrupted replay job after process restart (was REPLAYING)` |
| 根 `status` / `replay` | `ok` / `COMPLETED` / `COMPLETED` / `TARGET_VIOLATION` / target=true / `oracle_verdict` | `replay_interrupted` / `INTERRUPTED` / `INFRA_ERROR` / `NOT_EVALUABLE` / target=null / `interrupted` |
| `is_replay_result` / 根结果 | true；12,289 B `3b4d59d2…` | **false；无根结果**（409 `REPLAY_RESULT_UNAVAILABLE`） |
| `device_started` / fixture / real_model | true / false / false | 根 false（恢复元数据；实际子进程启动设备）/ 未写入 / false |
| 根请求 / 子请求 | 1,651 B `eb8813a0…` / 46,882 B `9e291ef3…` | 1,649 B `06b23b2f…` / 46,874 B `c888a94e…` |
| 根 manifest | 52,525 B `32097e90…` | 14,730 B `630536a2…`（恢复写入） |
| 子 `replay-result-1` | 11,924 B `ccba4c39…`（被 ingest） | 11,920 B `7c9aa09d…`（**未 ingest**） |
| 候选 | 6 events/4 actions；keep 33–38；`candidate_keep` `e613d66b…`；candidate trace `7feb8423…` | **完全相同**（6/4、33–38、`e613d66b…`、`7feb8423…`） |
| counts / skipped | 6/4/4；skipped 2；unresolved 0 | 子结果 6/4/4；skipped 2；unresolved 0（根无结果） |
| violation | observed `f}&(`、expected `f}&(<%xW`、step 38、pbt-03、TITLE_TRUNCATED_PREFIX、event_id …000038、context 原文；evidence_path `replay/xml/replay_after.xml` | **子结果完全一致**（字段/值相同）；根无结果；`replay/xml/replay_after.xml` 仅子 run 与根 replay 副本，无验收 |
| evidence 数 | 根结果 43 项（`replay/...`）；根 replay/ 88 文件 | 子结果 43 项；根 replay/ 88 个 adapter 副本（未被校验/暴露） |
| 根/子请求绑定 | `bindings_separate=true`、`root_request_matches_record=true`、child `9e291e…` | 根存储 binding：child=null/separate=false（恢复时刻）；current 读侧：child `c888a94e…`/separate=true；**未验收** |
| 文件哈希差异 | 根 97 文件/6,179,830 B；子 89 文件/5,924,583 B | 根 96 文件/6,641,854 B（少根结果，多/变 replay 副本）；子 89 文件/6,436,691 B；根：35 同/61 变/移除 1（根结果）/无新增；子：30 同/59 变/无增删（候选、baseline、oracle contract、reference 等 30 项逐字节相同；run 相关时间/请求/响应等 59 项不同） |
| cleanup / IME | 子 clean、IME restored（20:22:05）；根 VERDICT 正常 | 子 clean、IME restored（09:56:24）；根未完成 ingest |
| 结论 | **有效重复 #1** | **无效/未通过；D9 重复 #2 未达成** |

## 5. 设备、服务与卫生清理证据

- **本服务**：8000 已停止（0 监听）；无本服务 python 进程；日志仅 1 次 `POST /replay`（无重试）。
- **外部 8001**：PID 71548（父 65784 ← DSH 69628）运行于 09:54:19–约 10:07；`launch_options none`；非本服务，未由我们终止；其会话自行结束后 8001 与临时 8000 均关闭。其进程/健康/运行列表证据已保留。
- **设备**：`adb devices -l` 仅空列表；5554 无监听；无 `emulator`/`qemu` 进程；无 replayer 进程；子 run `emulator_stop` stopped/clean、`cleanup_verification` clean/ime_restored；IME before/after_restore 一致（show_ime=0、AdbKeyboard）。
- **staging**：`runs/.replay_staging_*` 为空。
- **子 run**：保留（89 文件）审计；**根 run**：保留失败现场（96 文件，无根结果）；未重试、未清理/回滚根 manifest、未手工 ingest 子结果。
- **preflight pycache**：本轮全程 `python -B`；`platform/device`、`platform/backend` 前后一致（无新增 pycache）；`python/dsh` 进程证据见 EVIDENCE。

## 6. 未改资产确认（预快照 09:49:50 vs 后快照 09:57:24；并发 LT-15B 会话最终状态至 10:07 见 web/tests 行）

| 资产 | 结果（tree digest SHA-256 前 16 位） |
|---|---|
| `runs/lt11c_stage_b_real_v1`（重复 #1 根） | **完全一致**：97 文件/6,179,830 B，`6b9dbc2949e021d4` |
| `runs/lt11c_stage_b_real_v1__device` | **完全一致**：89 文件/5,924,583 B，`7d2d07394f6b3136` |
| `runs/lt13_device_replay_v81_negative_v1` | **完全一致**：89 文件/5,360,349 B，`4bcfda0a78f613ed` |
| `uploads/` | **完全一致**：499 文件/308,587,016 B，`2820d60275e69705`；包 `pkg_cfde57…` 只读复用 |
| `platform/device/`（含乙 LT-13/12C/14 相关） | **完全一致**：93 文件/2,912,021 B，`97c9c222c78ff5c0` |
| `platform/backend/`（旧文件 43 个） | **完全一致**：43 文件/1,988,716 B，`50bf6a7f6ec8575b`（仅新增本回执/证据/哈希 3 个新记录文件） |
| `tests/` | 既有 **56 文件/2,260,825 B 逐字节未改**（`0a9117b7864de919`）；并发 LT-15B 于 09:59:23 新增 `tests/test_web_lt15b.py`（21,187 B，`4ea95c7f…`），现共 57 文件；非本服务写入 |
| `contracts/` | **完全一致**：5 文件/78,448 B，`95cef8b4806a92d2`（`replay-result-1.schema.json` `67522927…`） |
| `packages/` | **完全一致**：4 文件/65,062,687 B，`ed316446f3c112cd`（zip `cfde57d5…`） |
| `experiments/` / `agentic_replayer/` | 完全一致：6 文件 `f81b79a04d16110f` / 40 文件 `077b80b839c83ecf` |
| 既有 `runs/`（20 目录，含 LT-10/12/12B/12C/13/stub/smoke/m3 等） | 114 关键文件逐字节一致；`runs/` 仅新增 `lt15_repeat_real_v2` 与 `lt15_repeat_real_v2__device`，无删除 |
| `web/` | **本服务未写 web；既有 18,004 文件中 18,002 个未改**。并发 LT-15B 会话：新增 14 文件（`docs/verify/lt15_repeat_compare.py/.md/.json`、`lt15_repeat_e2e_assertions.json`、6 张 `lt15_repeat_*` PNG、`lt15b_backup_record.json`、`lt15b_file_hashes.json`、`lt14_file_hashes.json.bak_lt15b_pre_…`、`verification.md.bak_lt15b_pre_…`）；更新 2 个既有文件 `docs/verify/verification.md`、`docs/verify/lt14_file_hashes.json`（带其自身 `.bak_lt15b_pre_*` 备份）；0 删除。**故不能声称整个 `web/` 逐字节未变**；全部归因 LT-15B，哈希见 FILE_HASHES |
| 乙 LT-14 | 无 LT-14 设备/runs 活动；其既有 web 验证文件 `verification.md`、`lt14_file_hashes.json` 被并发 **LT-15B** 更新（带 LT-15B 自身 `.bak_lt15b_pre_*` 备份，非本服务）；本次 8001/对照文件属 LT-15B 只读对照会话（报告 `task=LT-WO-15B`、B 段未开始），非 LT-14、未启动设备 |

## 7. 失败处理合规声明

- 发现根 `VERDICT/replay_interrupted` 后**立即停止推进**：不再 POST replay、不重启服务、不重试、不新增 run、不手工改写根 manifest、不手工把子结果拼进根 run、不伪造 PASS。
- 子设备进程已启动，不能强行丢弃：让其按自身逻辑完成唯一 1 次 reset、Replayer、IME 恢复与 emulator 停止，确保设备释放；未再触发第二次。
- 全场单次 `POST /replay`（202）、子 run 单次 reset、无 `-wipe-data`、无真实 LLM（`real_model_called=false`、`no_real_llm=true`、`agent_model=null`）。
- **未修改任何代码/契约/乙侧资产/既有 runs/uploads/device/web 既有文件**；仅新增本次失败 run 目录、3 个新记录文件，以及并发会话自行新增的 web 对照文件。
- 外部 8001 未由我们终止（其会话于约 10:07 自行结束）；未清理/覆盖根 run 的失败 manifest 与 `replay/` 副本；外部进程/健康/运行列表证据已保留。

## 8. 需要的裁决 / 后续建议（不擅自重试）

1. **LT-WO-15A 重复 #2 需在新工单/新窗口重跑**（建议新 run id，如 `lt15_repeat_real_v3`）：本次 `lt15_repeat_real_v2` 已按失败/未验收保留，不得复用为通过。
2. **先消除共享 runs root 的并发恢复源**：本次根因是另一 DSH 会话（LT-15B 只读对照）在 09:54:18 启动 `api.py --port 8001`（默认 `runs_root`）触发 auto-recovery。重跑前需：确保该会话（已于约 10:07 结束）及其它任何会创建 `RunService` 的并发进程不再启动；或为不同会话分配独立 `runs_root`/只读副本；或提供跨进程独占锁/租约，避免启动恢复误伤活跃 REPLAYING job（涉及代码变更需另开工单，本次未改）。
3. **与 LT-15B 协调**：其对照报告已明确 B 未通过、B 段（platform/device task tag 等）未开始，等待甲重跑验收后再重新生成对照；重跑窗口内不得再启动其 8001/8000 只读后端（其会话现已结束；web 新增/改动 14+2 文件与 `tests/test_web_lt15b.py` 属其资产，不属本服务）。
4. **现场保留**：根/子 run、`LT-WO-15A_INCIDENT_*` 文件、外部 8001 进程/健康/运行列表证据、LT-15B 对照文件均保留供验收/复盘；设备已释放，本服务已停止，外部会话已自行结束，最终 8000/8001/5554 均空闲。
5. **观察到的失败模式**：`RunService.__init__` 的启动恢复不区分“活跃运行中的进程”与“陈旧崩溃进程”，任一进程对同一 `runs_root` 启动即会把 REPLAYING 置为 INTERRUPTED；这对多会话/多服务共享 `runs` 是硬冲突，建议在后续工单中引入进程/实例 ownership 校验或独立 runs root。

## 9. 哈希与交付索引

- 本回执：`platform/backend/LT-WO-15A_INCIDENT_REPORT.md`（自身哈希见交付消息）。
- 现场证据：`platform/backend/LT-WO-15A_INCIDENT_EVIDENCE.json`（SHA-256 `4e43d66fe69c850603facf8b461a525e7304f8943580030272f69ec54e6ef8f9`，1,338,854 B；含最终 10:08 状态与并发 web/tests 归属）。
- 全量哈希清单：`platform/backend/LT-WO-15A_INCIDENT_FILE_HASHES.json`（根 96 文件 + 子 89 文件全量 SHA-256/bytes；阶段 B 对照差异；未改资产树摘要；并发 web 文件哈希；本回执/证据哈希）。
- 关键运行哈希：根 `manifest.json` 14,730 B `630536a2b3d6e51bc2952135a0de2714d4a11e20ba06a165504e8d0e4bc2526c`；根 `request.json` 1,649 B `06b23b2f80a9c142c4d3be8822fbef53279ba1cecf73bc2324a30bc14525456a`；子 `replay-result-1.json` 11,920 B `7c9aa09d3c10a45cdea11a96f20ee8ce27aab8f721d1843a882585c559146fd0`；子 `request.json` 46,874 B `c888a94e519708e48644483b430d680724c47e4ad92293c26ed66720e54ac17b`；子 `oracle_result.json` 11,364 B `238f55ac93ce34d1204a4dfabe72349d82db1c4bb9889c340ace05fd9d36e22a`；子 `manifest.json` `a7e69f5f…`；根无 `replay-result-1.json`。

**最终状态：LT-WO-15A 重复 #2 未通过（根 `replay_interrupted`），已停住、保留现场、无重试、无代码/契约修改；等待司令部裁决新工单/隔离窗口后重跑。**
