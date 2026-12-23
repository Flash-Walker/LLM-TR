# LT-WO-15D 回执：独占窗口有效重复 #3（`lt15_repeat_real_v3`，PASS）

- **结论：PASS。** 2026-12-18 独占窗口、单次尝试、单次 `POST /replay`、1 attempt / 1 reset、无重试 / 无 `-wipe-data` / 无真实 LLM；真实平台后端 → 真实设备（Pixel_9 / emulator-5554）→ 真实 Oracle 产出预期 **`COMPLETED + TARGET_VIOLATION`**。根 run `lt15_repeat_real_v3`：`state=VERDICT`、`status=ok`、`execution_status=COMPLETED`、`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`、`is_replay_result=true`（API detail 与 manifest `replay.verdict`；见 §4 说明）、`device_started=true`、`fixture=false`、`real_model_called=false`；根 `replay-result-1.json` 已生成，子 run `lt15_repeat_real_v3__device` 正常被根 ingest。
- **D9 口径**：有效重复 #1 `lt11c_stage_b_real_v1` + 有效重复 #3 `lt15_repeat_real_v3` = **2 次有效端到端重复**；中间 `lt15_repeat_real_v2` 因外部启动恢复失败（已由 LT-WO-15C 机制修复，本次写锁持有期间无冲突）。
- **未改**代码/设备文件/契约/冻结 Replayer/历史 run；仅新增 `runs/lt15_repeat_real_v3/` + `runs/lt15_repeat_real_v3__device/`、仓库根锁文件 `.runs.llm-tr-backend.lock`（LT-WO-15C 设计，允许保留；已记录且 OS 锁已释放）与 LT-WO-15D 文档/证据/哈希。
- **交付**：本回执；[LT-WO-15D_EVIDENCE.json](<LLM-TR/platform/backend/LT-WO-15D_EVIDENCE.json>)（86,295 B，SHA-256 `943607f8d8825def73f8b663259cba072edf6b6ea84b01cf83edbe8276b2428f`，含命令/health/时间线/trigger/verification/原始 child run.log/清理/对比/受保护资产）；`LT-WO-15D_FILE_HASHES.json`（根 97 + 子 89 全量文件哈希、关键哈希、A/B/C 对比、锁文件、受保护资产与最终状态）。

## 1. 启动前检查与唯一写后端

- 预快照 11:57:19：`runs/` 22 目录；`runs/lt15_repeat_real_v3`、`...__device` 不存在；无 staging；仓库根无锁文件；8000/8001/5554 空闲；`adb devices` 空；无 emulator/qemu/replayer/python backend；`runs/lt11c_stage_b_real_v1*`（`6b9dbc29…`/`7d2d0739…`）、`runs/lt15_repeat_real_v2*`（`c0bb220a…`/`5e5c1b9c…`）、`runs/lt13_*`（`4bcfda0a…`）、uploads/web/device/contracts/Replayer 与 LT-15C 一致。
- 启动命令（唯一可写后端，默认仓库 `runs/`；后台任务）：
  `py -3.9 -B platform\backend\api.py --port 8000 --replay-adapter local-device --allow-real-device --allow-oracle-verdict`
- 进程：PID **70676**（`C:\Users\Lenovo\AppData\Local\Programs\Python\Python39\python.exe -B platform\backend\api.py --port 8000 --replay-adapter local-device --allow-real-device --allow-oracle-verdict`）；启动行：`LLM-TR local backend starting on http://127.0.0.1:8000 (loopback only; read_only=False; runs_root=D:\KEA\LLM-TR\runs; replay_adapter=local-device; allow_real_device=True; allow_oracle_verdict=True; mock/stub never accept Oracle verdicts)`。
- `/api/health`（启动后 11:57:47，及触发前后一致）：
  - `status=ok`；`read_only=false`；`auto_recover_replay=true`；`runs_root=D:\KEA\LLM-TR\runs`；
  - `runs_root_lock.mode=exclusive-writer`、`held=true`、`lock_path=D:\KEA\LLM-TR\.runs.llm-tr-backend.lock`、`mechanism=msvcrt.locking(LK_NBLCK,1)`、`pid=70676`、`acquired_at=2026-12-18T03:57:38.706Z`（holder 元数据一致；锁文件 450 B）；
  - `replay_adapter={name:"local-device-replay-adapter", kind:"device-subprocess", is_mock:false, version:"8.1"}`；`replay_real_device_enabled=true`；`oracle_verdict_capability=true`；`oracle_verdict_enabled=true`；`launch_options={replay_adapter:"local-device", allow_real_device:true, allow_oracle_verdict:true}`；
  - `replay_staging_cleanup={scanned_matching:0, cleaned:[], refused:[], errors:[], cleaned_count:0}`；`device_started` 在 run detail 触发前为 `false`、无 child、无 staging。
- 独占性监测：整个服务期 8000 仅本后端监听，8001/5554 空闲；锁 holder 始终 PID 70676（触发前/VERDICT 后/停止后元数据一致）；进程列表除本后端与短命 trigger/verify 脚本外无其他 python/uvicorn；无其他后端/run writer 触碰 `runs/`。预检时 DSH 子进程计数为 3（本触发 shell + 旧 DSH helper shell；其中 2026-12-17 的旧 helper 只跑过 adb/AVD 列表命令，无 backend/python、不占用 runs/）；未观察到其他 DSH 后端，亦无 8001 只读观察者（详见 §8 说明）。

## 2. 创建、候选与唯一触发

- 包只读复用：`GET /api/packages/pkg_cfde57d5823e9a96` → 200，sha256 `cfde57d5823e9a9630f97e79b7c3e3307cbea93cef4b4920c8566acaf5d4baa8`，7/7 checks PASS；未重复上传、未改 `uploads/`。
- `POST /api/runs` `{"run_id":"lt15_repeat_real_v3","package_id":"pkg_cfde57d5823e9a96"}` → **201 VALIDATED**：
  - `package_id=pkg_cfde57d5823e9a96`、`trace_id=wiki_rename102_v2`、`device_profile_hash=1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402`；
  - 候选 **6 events / 4 actions**：`keep=["wiki_rename102_v2-line-000033" … "…000038"]`（33–38；33/38 为 PBT 边界）；`candidate_keep.json` 1,199 B SHA-256 `e613d66bee7b8dd71e5e441b5511491871c240826b6bbd41291a60f7ab31281c`；candidate trace SHA-256 `7feb842305af8ea7b82190a40e15236c1ea10d8f10151f60660cea39f4bd9188`；mock 候选；
  - 根请求 `request.json` 1,649 B SHA-256 `c0af2f06d8198575b6a353488c76a1bf66368145940f48a146fe1af3e3900de4`，与 manifest.request/root replay recorded 一致；`anchors=null`（canonical）；8 个初始文件；`replay.status=NOT_STARTED`；`device_started=false`；child 不存在；staging 空。
- **唯一一次** `POST /api/runs/lt15_repeat_real_v3/replay`（11:57:57）→ **202**，`job_id=replay-41f5e8e164a8`，`QUEUED→REPLAYING`；响应 `root_request_sha256=c0af2f06…`；**服务日志审计：POST `/api/runs` 1 次、POST `/replay` 1 次、无第二次触发、无 DELETE/PUT/PATCH、无重试**。

## 3. 时间线（Asia/Shanghai）

| 时间 | 事件 |
|---|---|
| 11:57:19 | 预快照：22 runs、目标不存在、无锁/无 staging；受保护资产与 LT-15C 一致 |
| 11:57:38–47 | 后端 PID 70676 启动、取锁并健康检查（见 §1）；GET 包 200（7/7） |
| 11:57:47 | 创建 `lt15_repeat_real_v3` → 201 VALIDATED；6/4 候选（33–38）、profile `1b1411be…`、根请求 `c0af2f06…`；无 child/staging |
| 11:57:57 | 触发前闸门 PASS；唯一 POST replay → 202 `replay-41f5e8e164a8`；`REPLAYING` |
| 11:57:58 | 子 run 启动：`LT-WO-12C formal replay start`；candidate PASS 6 events/4 actions lines 33–38 sha `7feb8423…` mock=True |
| 11:57:59 | 根 progress `device-subprocess-starting`：child `lt15_repeat_real_v3__device`、runner real、v8.1 |
| 11:58:00 | emulator 启动 PID **70516**：`-avd Pixel_9 -port 5554 -no-window -no-audio -no-snapshot -no-boot-anim -gpu swiftshader_indirect`（命令中**无 `-wipe-data`**） |
| 11:58:36 | boot 完成 36.2s（AVD=Pixel_9）；11:58:46 install PASS（2.7.50550-alpha-2025-11-17 / 50550）；11:58:48 profile gate match `stable_live=1b1411be…` |
| 11:58:55 | IME `gboard-show-ime` ready（show_ime 0→1，AdbKeyboard→Gboard） |
| 11:59:02 | reset 开始；**11:59:29 reset finished rc=0**（duration 26.8s，lists=True）→ **唯一 1 次 reset**；11:59:33 reset PASS `['alpha','beta','gamma']`、clean-reset binding valid `target_row=beta`、pre-replay gate PASS |
| 11:59:53 | Replayer v8.1 子进程 rc=0、timed_out=False、duration 19.1s、old_result=True |
| 11:59:57 | Replayer outcome=COMPLETED；Oracle `mode=completed_oracle`、`status=TARGET_VIOLATION`、`target=True` |
| 11:59:59 | IME restore `restored=True errors=[]`；emulator 停止请求；12:00:01 `adb emu kill` OK；cleanup 等待 35s |
| 12:00:23 | emulator stop `status=stopped clean=True serials=[] processes=0 ime_restored=True`；`cleanup_verification` checked 12:00:23：`clean=true`、`ime_restored=true`、`adb_serials=[]`、`port_5554_in_use=false`、`emulator_qemu_processes_after=[]` |
| 12:00:25 | 子 `replay-result-1.json` 写入：`COMPLETED + TARGET_VIOLATION target=True`、violation 1、unresolved 0、schema PASS；child 结束（43 evidence 就绪） |
| 12:00:26 | 根 **VERDICT**：`progress.device-result-ingested`、`status=ok`、`COMPLETED/TARGET_VIOLATION/target=true`、`is_replay_result=true`、`device_started=true`、`real_model_called=false`、adapter returncode 0；根 `replay-result-1.json` 12,285 B `5e7259ac…`；child 被正常 ingest |
| 12:00:2x–12:01 | 根/子/证据/validator/cleanup/健康复核；服务日志显示仅 1 次 POST replay；随后停止后端 |
| 12:01:43 | 停止后核查：8000/8001/5554 均空闲；无 python backend/emulator/qemu/replayer；adb 空；staging 空；锁文件保留 450 B `d8acf78a…`；非破坏性 OS 锁探测 **acquired=true**（已释放；探测不改文件字节） |
| 12:01:48 | 后快照：24 runs（仅 +v3 root/child）；既有 22 runs 关键文件一致；受保护资产全部一致；backend/tests 未变；staging 空 |

## 4. 根 run 验收

| 预期 | 实测 |
|---|---|
| `state=VERDICT`、`status=ok` | **VERDICT / ok** |
| `execution_status=COMPLETED` | **COMPLETED** |
| `oracle_status=TARGET_VIOLATION` | **TARGET_VIOLATION**（`oracle_verdict_allowed=true`、manifest `replay.verdict.kind=oracle_verdict`、`is_oracle_verdict=true`、`errors=[]`） |
| `target_reproduced=true` | **true** |
| `is_replay_result=true` + 根结果存在 | API detail `is_replay_result=true`；manifest `replay.verdict.is_replay_result=true`；根 `replay-result-1.json` 存在（12,285 B，`5e7259acba70692a1280764f90e9210ba736eea55d18132938d66f42c9a782ee`）；`GET /replay-result` 200 且响应体与文件逐字节一致。**说明**：raw `replay-result-1.json` 契约本身没有顶层 `is_replay_result` 字段（与有效重复 #1/A 相同），该标志位于 API detail 与 manifest `replay.verdict`；validator 7/7 PASS |
| `device_started=true`、`fixture=false`、`real_model_called=false` | root detail `device_started=true`、`real_model_called=false`；`adapter_metadata={runner:"real", device_started:true, fixture:false, real_model_called:false, returncode:0, version:"8.1", child_run_id:"lt15_repeat_real_v3__device", evidence_dir:"replay", stage:"device-result-ingested"}`；manifest `replay.errors=[]`、`attempt=1`、`result_sha256=5e7259ac…`、`result_bytes=12285`、`replay_result_path="replay-result-1.json"` |
| 根 `manifest.json` | 52,323 B，SHA-256 `4296c8aab4ece8172dee551102b3b16666ddd2b2aa1d624ba8e83d9dd0e7b97a`；`state_history` 完整 7 阶段 `UPLOADED→NORMALIZED→REDUCED→VALIDATED→QUEUED→REPLAYING→VERDICT`；`reserved_states_entered=true`、`device_started=true`、`replay_started=true`、`real_model_called=false` |
| 根/子请求分离绑定 | 根请求 1,649 B `c0af2f06d8198575b6a353488c76a1bf66368145940f48a146fe1af3e3900de4`；子请求 46,874 B `573dc8e21a636e7fdceb1ee0fa8405f5c52bd2cab17d6dac52d92fd3c89ec041`；`evidence.request="replay/request.json"`；`request_binding.bindings_separate=true`、`root_request_matches_record=true`、`child_request_sha256=573dc8e2…`、`evidence_request_path="replay/request.json"`；根 manifest.request/root replay recorded 均等于实际 `request.json` |

### 违规与证据

- `violation_details[0]`（与 A 完全一致）：
  - `observed="f}&("`；`expected="f}&(<%xW"`；`step=38`；`pbt_id="pbt-03"`；`code="TITLE_TRUNCATED_PREFIX"`；`event_id="wiki_rename102_v2-line-000038"`；`evidence_path="replay/xml/replay_after.xml"`；`context` 原文：`post-replay Saved page at pbt-03 fail boundary (step 38): target reading list at recorded row index 1 (container bounds [42, 1255, 804, 1312]) displays truncated item_title 'f}&('; old target title 'beta' is absent; surrounding rows match recorded context; rename dialog is closed; target binding established (row slot/geometry + context + old-name removal).`
  - `replay/xml/replay_after.xml`：39,383 B，SHA-256 `04e37ddddbcefe7074228c89bd59ad38d96b4d60bbc88cbe5af4c062f00e96da`（与 A 相同哈希）。
- 计数：`input_event_count=6`、`input_action_count=4`、`actual_action_count=4`；`skipped_events` 2 项（33/38，`PBT_BOUNDARY_ONLY`）；`unresolved_events=[]`（0）；`extra_violations=[]`（0）；`violation_details` 1；`evidence.files` **43**。
- 证据：`evidence={run_dir:"runs/lt15_repeat_real_v3", manifest:"replay/device_manifest.json", events:"replay/events.jsonl", oracle_result:"replay/oracle_result.json", replay_log:"replay/replay_stdout.log", candidate_trace:"replay/candidate.jsonl", request:"replay/request.json", device_profile:"replay/device_profile_baseline.json"}`；**43 个 evidence 文件全部 `replay/...`，逐个存在、bytes 一致、SHA-256 一致**；根 `replay/` 88 文件/6,402,852 B；根总 97 文件/6,669,813 B（tree digest `d9054e84fb74b1a35e907d3eba21386bb007d9d6e193b8ff3e7c954651260fa3`）。
- 独立只读校验：`replay_validation.validate_replay_result(..., expected_device_profile_hash=1b1411be…, allow_oracle_verdict=True, require_device_profile=True)` → **valid=true、errors=[]、warnings=[]、7/7 checks PASS**（schema / identity / execution_oracle_target / evidence / request_binding / hashes / counts）。
- 关键哈希：`hashes.app_apk_sha256=fa74af46…`、`candidate_trace_sha256=7feb8423…`、`device_profile_hash=1b1411be…`、`normalized_trace_sha256=21bf1d6d…`、`request_sha256=573dc8e2…`、`reset_preset_sha256=7c559f66…`、`source_trace_sha256=7bc19caf…`、`vc_sha256=220f1980…`；`versions.replayer_version="Replayer_Mode1 v8.1 (sha256=eb226d00…e39b) [LT-WO-12C formal entry]"`、`oracle_version="independent-wiki-rename-oracle-1"`、`reset_policy="one reset per run …; no -wipe-data"`、`agent_model=null`、`agent_policy="no-agent"`。

## 5. 子 run 与 ingest

- `runs/lt15_repeat_real_v3__device/`：**89 文件 / 6,414,772 B**，tree digest `7fa475515aee9dd993ce168b21ea6f85a807566f9084da3d8daec070dc6b84dc`；`replay-result-1.json` 11,920 B SHA-256 `621379c573d0c2b51dce5e2784abefcadbeab4a501584e3194b7f2ec58435dad`（`COMPLETED + TARGET_VIOLATION`、target=true、6/4/4、skipped 2、unresolved 0、violation 1、evidence 43）；`oracle_result.json` 11,365 B `25c3b6e7…`（`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`）；`manifest.json` 44,958 B `8a774334…`（`no_real_llm=true`、`mock_candidate=true`、`agent_model=null`、`candidate_lines=[33..38]`、`candidate_action_count=4`、`replayer.version=8.1`、`replayer_sha256=eb226d00…`、`known_pair=true`）；`request.json` 46,874 B `573dc8e2…`；`run.log` 2,619 B `0aec4377…`。
- 根 ingest 正常：根结果包含子请求哈希 `573dc8e2…` 与全部 8 个 hashes；43 evidence 与子一致；根 `replay/` 88 文件（含子 `run.log` 等；root `replay/run.log` 与 child `run.log` 逐字节一致）；根 RR 写入后 `GET /replay-result` 200 与文件一致；根 manifest `replay.result_sha256=5e7259ac…`、`result_bytes=12285`；adapter returncode 0。
- 子 `cleanup_verification.json`（572 B `6d1479f6…`）：`checked_at=12:00:23`、`clean=true`、`ime_restored=true`、`adb_serials=[]`、`port_5554_in_use=false`、`emulator_qemu_processes_after=[]`、`emulator_stop={status:"stopped", pid:70516, adb_emu_kill rc=0}`；`emulator_stop.json`（691 B `82978545…`）：`started_at=11:59:59`、`stopped_at=12:00:01`、`cleanup_wait_seconds=35.0`、`still_running=false`、`adb_serials_after=[]`、`port_5554_in_use_after=false`、`emulator_qemu_processes_after=[]`、`clean=true`（cleanup 初次列表曾含一个 emulator 进程 68020，等待后清空；启动 emulator PID=70516，最终无残留）。`ime/ime_environment.json`（11,095 B `e7f4df35…`）：`mode=gboard-show-ime`、`restored=true`、`before==after_restore`（`show_ime_with_hard_keyboard="0"`、`default_input_method="com.github.uiautomator/.AdbKeyboard"`）。
- 子 run 保留审计，未删除；根/子合计新增 2 目录。

## 6. 清理、服务停止与锁释放

- **reset**：`reset finished` 计数 **1**（11:59:02→11:59:29，26.8s，rc=0，lists=True）；`reset PASS` 1 次；clean-reset binding valid、target_row=beta、pre-replay gate PASS；**无 `-wipe-data`**（run.log 无 wipe；emulator 参数无 `-wipe-data`；reset_policy 明示 one reset/no -wipe-data）；Replayer rc=0 19.1s；attempt=1。
- **设备清理**：cleanup clean=true、IME restored=true、emulator stopped、adb_serials=[]、`port_5554_in_use=false`、`emulator_qemu_processes_after=[]`；最终 `adb devices` 空、无 emulator/qemu/replayer、5554 空闲。
- **服务停止**：证据采集完毕后停止后端（PID 70676 结束）；最终 8000/8001/5554 全空闲；无残留 python backend/uvicorn/replayer/emulator；无 staging。
- **锁释放（保留锁文件）**：`D:\KEA\LLM-TR\.runs.llm-tr-backend.lock` 保留（450 B，SHA-256 `d8acf78a815e03f37550a86387b953b674263b2a9f927dd44c4ec4fe706424f2`，MD5 `6d39802d2ee8cf0c70c1fbc0a1b22421`），元数据 `pid=70676`、`acquired_at=2026-12-18T03:57:38.706Z`、`service=llm-tr-backend`、`lock_mechanism=msvcrt.locking(LK_NBLCK,1)`、`runs_root=D:\KEA\LLM-TR\runs`。停止后做**非破坏性 OS 锁探测**（byte 0 非阻塞加锁成功→立即解锁，不写元数据）：`acquired=true` → **锁已释放**；探测前后锁文件字节一致（`bytes_unchanged_by_probe=true`）；未在持锁期间删除锁文件，也未在停止后删除（按指令保留并记录）。
- 最终环境：8000/8001/5554 0 监听；`adb devices` 空；无 emulator/qemu/replayer/python backend；`runs/` 无 `*.replay_staging_*`；无 `platform/backend/__pycache__`、`tests/__pycache__`；repository 根锁文件存在（已释放，元数据保留）。

## 7. 与有效重复 #1（A）及失败 #2（B）对照

| 维度 | A `lt11c_stage_b_real_v1`（有效 #1） | B `lt15_repeat_real_v2`（失败 #2） | C `lt15_repeat_real_v3`（有效 #3，本次） |
|---|---|---|---|
| 触发 / 结束 | 2026-12-17 20:19:21 → 20:22:09 | 2026-12-18 09:53:55 → 根 09:54:23 中断（子 09:56:26） | **2026-12-18 11:57:57 → 12:00:26** |
| job_id | `replay-97b18e494f70` | `replay-00f2dbacb3b5` | **`replay-41f5e8e164a8`** |
| 状态链 | 7 阶段 → VERDICT | 7 阶段 → INTERRUPTED（外部恢复） | **7 阶段 → VERDICT** |
| 根判定 | ok / COMPLETED / TARGET_VIOLATION / true / is_replay_result=true | replay_interrupted / INFRA_ERROR / NOT_EVALUABLE / null / false | **ok / COMPLETED / TARGET_VIOLATION / true / is_replay_result=true** |
| 根结果 | 12,289 B `3b4d59d2…` | 无（409） | **12,285 B `5e7259ac…`** |
| 根 manifest | 52,525 B `32097e90…` | 14,730 B `630536a2…`（恢复写入） | **52,323 B `4296c8aa…`** |
| 根请求 / 子请求 | 1,651 B `eb8813a0…` / 46,882 B `9e291ef3…` | 1,649 B `06b23b2f…` / 46,874 B `c888a94e…` | **1,649 B `c0af2f06…` / 46,874 B `573dc8e2…`** |
| 子结果 | 11,924 B `ccba4c39…`（ingest） | 11,920 B `7c9aa09d…`（未 ingest） | **11,920 B `621379c5…`（ingest）** |
| 候选 / 计数 / 违规 | 6/4（33–38）；`e613d66b…` / `7feb8423…`；6/4/4、skipped 2、violation 同、evidence 43 | 候选/子结果相同但未 ingest | **完全相同**（6/4、33–38、`e613d66b…`/`7feb8423…`、6/4/4、skipped 2、unresolved 0、extra 0、violation 字段/值/context 同、evidence 43、`replay_after.xml` sha `04e37ddd…` 同） |
| 根/子文件 | 97 / 89 | 96（无根结果）/ 89 | **97 / 89** |
| 字节 / tree digest（根 / 子） | 6,179,830 `6b9dbc29…` / 5,924,583 `7d2d0739…` | 6,641,854 `c0bb220a…` / 6,436,691 `5e5c1b9c…` | **6,669,813 `d9054e84…` / 6,414,772 `7fa47551…`** |
| 文件哈希差异 vs C | 根 37 同/60 变/0 增删；子 32 同/57 变 | 根 35 同/61 变/+1（根结果）；子 30 同/59 变 | — |
| cleanup / IME / emulator | clean / restored / stopped（20:22:05） | 子 clean / restored / stopped（09:56:24）；根未 ingest | **clean / restored / stopped（12:00:23）**；根 ingest |
| 结论 | **有效重复 #1** | 失败（外部共享 root 启动恢复；LT-15C 已修复） | **有效重复 #3（本次）** |

- A vs C 相同文件（37 根 / 32 子）：`candidate_keep.json`、`graph.json`、`reducer_prompt.txt`、`reducer_raw_response.txt`、`replay/candidate.jsonl`、`replay/candidate_keep.json`、`replay/device_profile_baseline.json`、`replay/events.jsonl`、`replay/oracle/input_contract_clean_reset.json`、`replay/reference/lt10_v81_reset_after_reference.xml`、`replay/xml/replay_after.xml`、多数 raw 设置/安装/参考文件与 6 张截图、`validation.json`（子对应路径同）；差异集中在 manifest/request/结果/时间戳/运行日志/IME/cleanup 等运行相关文件。
- **A + C 两次有效重复**满足 D9 “同一配置至少重复 2 次端到端运行”；B 为失败运行保留现场，不计为有效重复。

## 8. 未改资产、说明与后续

- **未改资产（pre/post 全量对比）**：`runs/lt11c_stage_b_real_v1`（97 文件 `6b9dbc29…`）、`...__device`（89 `7d2d0739…`）、`runs/lt15_repeat_real_v2`（96 `c0bb220a…`）、`...__device`（89 `5e5c1b9c…`）、`runs/lt13_device_replay_v81_negative_v1`（89 `4bcfda0a…`）逐字节不变；既有 22 runs 的 114 关键文件一致；`uploads/` 499（`2820d602…`）、`web/` 18,018（`aebbd0c2…`，LT-15B 终态）、`platform/device/` 93（`97c9c222…`）、`contracts/`（`95cef8b4…`）、`packages/`（`ed316446…`）、`experiments/`、`agentic_replayer/`、冻结 Replayer `eb226d00…e39b` 均与预快照逐字节一致；`platform/backend` 43 文件与 `tests` 33 文件在 pre/post 快照间一致（**无代码/测试/README/LT-15C 文档改动**；仅 post 后新增本 LT-15D 三份文档/证据/哈希）；无 pycache；`runs/` 仅新增 v3 root/child（22→24），无删除；无 staging；无仓库根默认写锁持有（锁文件已释放并保留）。
- **独占性说明**：本次服务期写锁始终由 PID 70676 持有；8000 仅本后端；8001/5554 空闲；未观察到其他可写或只读后端/DSH run writer。预检时存在一个 2026-12-17 的旧 DSH helper shell（只执行 adb/AVD 列表，非 backend/python，不占用 runs/）；若另一个 DSH 会话在此期间启动只读观察者，LT-15C 的设计不会阻止只读观察（只阻止第二写者）；但本次未观察到（无 8001 监听、无额外 python/uvicorn、锁 holder 不变、runs 仅由本次运行写入）。因此本次满足“唯一写后端、无其他后端占用 runs/”的独占窗口要求。
- **说明**：(1) 根 `is_replay_result=true` 位于 API detail 与 manifest `replay.verdict`（raw replay-result-1 契约无顶层字段；与 A 一致）；(2) emulator cleanup 初次列表中的 PID 68020 为停止过程中短暂残留，等待 35s 后清空；最终无 emulator/qemu；(3) 锁文件按 LT-WO-15C 设计保留在仓库根（450 B，`d8acf78a…`），OS 锁已释放，探测不改字节；未在持锁时删除；(4) 本次未调用真实 LLM（`agent_model=null`、`no_real_llm=true`、`real_model_called=false`、mock 候选）；(5) 未做修复后重试/手工 ingest；根结果由后端正常 ingest 产生。
- **后续**：LT-WO-15D 验收通过后，LT-15B 可在只读/隔离方式下用 A 与 C 重新生成对照；D9 现已有 A + C 两次有效重复。本次未再运行其他真机/未改历史 run；`runs/lt15_repeat_real_v2*` 与 `lt11c_stage_b_real_v1*` 保持原样。

## 9. 关键哈希与交付索引

- 根 `replay-result-1.json`：12,285 B `5e7259acba70692a1280764f90e9210ba736eea55d18132938d66f42c9a782ee`；根 `manifest.json`：52,323 B `4296c8aab4ece8172dee551102b3b16666ddd2b2aa1d624ba8e83d9dd0e7b97a`；根 `request.json`：1,649 B `c0af2f06d8198575b6a353488c76a1bf66368145940f48a146fe1af3e3900de4`；子 `request.json`/根 `replay/request.json`：46,874 B `573dc8e21a636e7fdceb1ee0fa8405f5c52bd2cab17d6dac52d92fd3c89ec041`；子 `replay-result-1.json`：11,920 B `621379c573d0c2b51dce5e2784abefcadbeab4a501584e3194b7f2ec58435dad`；子 `oracle_result.json`：11,365 B `25c3b6e7…`；`replay/xml/replay_after.xml`：39,383 B `04e37ddd…`；`candidate_keep.json`：1,199 B `e613d66b…`；`run.log`：2,619 B `0aec4377…`；tree digest 根 `d9054e84…` / 子 `7fa47551…`；锁文件 450 B `d8acf78a…`。
- 全量哈希：`LT-WO-15D_FILE_HASHES.json`（根 97 + 子 89 全量逐文件 SHA-256/bytes、关键哈希、A/B/C 对比、pre/post 受保护资产、锁、最终状态与文档哈希）；现场证据：`LT-WO-15D_EVIDENCE.json`（86,295 B，SHA-256 `943607f8d8825def73f8b663259cba072edf6b6ea84b01cf83edbe8276b2428f`）。

**最终状态：LT-WO-15D 独占窗口单次真机重复 #3 一次通过（`lt15_repeat_real_v3`：COMPLETED + TARGET_VIOLATION，子结果正常 ingest）；设备/IME/模拟器清理干净；服务停止、OS 锁释放、锁文件保留并记录；历史 run 与受保护资产未改；无重试、无手工 ingest、无代码/设备改动。**
