# LT-WO-11C 阶段 B 真机正例联调回执（真实平台后端 → 真实设备 → 真实 Oracle）

- **结论：PASS。** 2026-12-17 20:19:21 +08 单次触发，20:22:09 进入 `VERDICT`；根 run `lt11c_stage_b_real_v1` 得到 `status=ok`、`replay.status=COMPLETED`、`execution_status=COMPLETED`、`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`、`is_replay_result=true`、`device_started=true`、`fixture=false`、`real_model_called=false`。**1 次尝试、1 次 reset、无重试、无真实 LLM、无 `-wipe-data`；未修改代码/契约/乙侧资产。**
- 设备窗口：`Pixel_9` / `emulator-5554` 一次；完成后 `adb devices` 为空、5554 空闲、无 emulator/qemu 进程。
- 完整文件哈希清单：[LT-WO-11C_STAGE_B_FILE_HASHES.json](<LLM-TR/platform/backend/LT-WO-11C_STAGE_B_FILE_HASHES.json>)（新根 run 97 文件 + 子 run 89 文件全量 SHA-256/bytes + 未改资产树摘要/关键哈希）。
- 运行现场（服务已停止）：`runs/lt11c_stage_b_real_v1/`（根 run）、`runs/lt11c_stage_b_real_v1__device/`（子 run，保留审计）。

## 1. 前置确认与设备窗口

- 20:12–20:19 多次检查：`adb devices -l` 仅 `List of devices attached`（无设备）；5554 无监听；无 `emulator`/`qemu` 进程；8000 空闲（启动前）。
- 乙侧收口证据（只读）：`runs/lt13_device_replay_v81_negative_v1` 最后写入 `2026-12-17T20:01:53+08:00`（`DELIVERABLE_FILE_HASHES.json`；结果/清理在 20:00:05–20:00:06）；其 `cleanup_verification.json`: `clean=true, ime_restored=true, adb_serials=[], port_5554_in_use=false, emulator_qemu_processes_after=[]`；`runs/lt12c_device_replay_v81_v1` 最后写入 19:18:58；20:02 后无乙侧文件更新；无 python/replayer/emulator 进程。**乙 LT-13 目录已落盘收口（设备侧无活动）；其回执验收状态不在甲可见范围。** 司令部本次指令批准阶段 B，触发前再次确认设备空闲且乙侧设备工作已收口。
- 预检副作用披露：20:13:56 甲为核对 `device_replay.py` 默认输入而执行 `import device_replay`，生成了 `platform/device/__pycache__/device_replay.cpython-39.pyc`（非源码）；触发前已删除该文件。之后 `platform/device/` 93 个文件与预检前快照逐字节一致（源码/乙资产未改）；真实 `device_replay.py` 以 `-B` 运行未写 pycache。

## 2. 服务启动命令与 `/api/health` 快照

启动命令（固定回环、显式开关；`py -3.9` = Python 3.9.13）：

```powershell
cd D:\KEA\LLM-TR
py -3.9 platform\backend\api.py --replay-adapter local-device --allow-real-device --allow-oracle-verdict
```

启动日志（服务 stderr/stdout 摘要）：

```text
LLM-TR local backend starting on http://127.0.0.1:8000 (loopback only; replay_adapter=local-device; allow_real_device=True; allow_oracle_verdict=True; mock/stub never accept Oracle verdicts)
INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)
```

`GET /api/health`（回放前 20:18；回放后一致，仅时间变化）：

| 字段 | 值 |
|---|---|
| `status` / `bind` | `ok`；`host=127.0.0.1`, `port=8000`, `host_locked=true` |
| `adapter` / `replay_adapter` | `device-subprocess`；`{name:"local-device-replay-adapter", kind:"device-subprocess", is_mock:false, version:"8.1"}` |
| `replay_adapter_configured` / `replay_adapter_is_mock` | `true` / `false` |
| `replay_device_adapter_configured` | `true` |
| `replay_real_device_enabled` | **`true`** |
| `oracle_verdict_capability` / `oracle_verdict_enabled` | **`true`** / `true` |
| `oracle_verdict_policy` | `enabled: explicit allow_oracle_verdict=True with a non-mock adapter; mock/stub adapters are never allowed an Oracle verdict` |
| `mock_accepts_oracle_verdict` | `false` |
| `mock_only` / `offline_only` / `device_adapter` | `false` / `false` / `true` |
| `real_model_called` | `false` |
| `launch_options` | `{replay_adapter:"local-device", allow_real_device:true, allow_oracle_verdict:true}` |
| `replay_root_request_binding` | `true` |
| `replay_staging_cleanup` | `cleaned=[]`, `refused=[]`, `errors=[]`, `cleaned_count=0`, `scanned_matching=0` |
| `device_started` | **健康响应无此顶层字段**（11C health 未定义；未改代码）。以 `GET /api/runs/{run_id}.device_started=false`（回放前）+ 无 `*__device` 目录/无 staging/无 emulator 进程为准；回放后 `device_started=true`。 |
| 子 run / staging（回放前） | `runs/lt11c_stage_b_real_v1__device` 不存在；`runs/.replay_staging_*` 为空 |

## 3. 重新上传包与新 run 创建

- 包：`packages/wiki_rename102_v2_platform_package.zip`（64,999,523 B，SHA-256 `cfde57d5823e9a9630f97e79b7c3e3307cbea93cef4b4920c8566acaf5d4baa8`）。
- `POST /api/packages`（multipart `file`）→ **409 `PACKAGE_EXISTS`**（`package 'pkg_cfde57d5823e9a96' already exists (identical zip sha256); uploads never overwrite existing packages or runs`）。同 zip 重复上传按设计拒绝且不覆盖既有 `uploads/`（与 `packages/README.md` 一致）；`GET /api/packages/pkg_cfde57d5823e9a96` → 200，7/7 校验 PASS。**复用既有 `pkg_cfde57d5823e9a96` 创建新 run**；`uploads/` 499 文件前后整树逐字节一致。
- `POST /api/runs` `{"run_id":"lt11c_stage_b_real_v1","package_id":"pkg_cfde57d5823e9a96"}` → **201**，`state=VALIDATED`、`status=ok`：
  - `package_id=pkg_cfde57d5823e9a96`；`package_sha256=cfde57d5…d4baa8`；`device_profile_hash=1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402`；`source=uploaded_package`；`trace_id=wiki_rename102_v2`。
  - **候选 6 events / 4 actions**：keep = `wiki_rename102_v2-line-000033..000038`（6）；action = line 34 click、35 click、36 setText、37 click（4）；边界 33/38 为 PBT；`candidate_keep.json` sha256 `e613d66bee7b8dd71e5e441b5511491871c240826b6bbd41291a60f7ab31281c`；mock 候选（`mock=true`、`mock_run=true`），非真实 LLM。
  - **根请求记录**：`manifest.request={file:"request.json", bytes:1651, sha256:"eb8813a0122b0eb12da568b160d008ad29d9a6e72e35ff210f0caf3d33fa2fe2"}`；实际 `request.json` sha256 相同（1651 B）；`run_id/package/profile` 正确；`anchors` 未显式传（`null`，离线 reducer 用 canonical 第三轮锚点）。
  - 根目录 8 文件（request/manifest/graph/graph_build_report/reducer_prompt/reducer_raw_response/candidate_keep/validation）；`replay.status=NOT_STARTED`、`device_started=false`、`replay_started=false`、`is_replay_result=false`；无子 run、无 staging。

## 4. 触发与状态机（单次尝试）

触发前最终闸门（20:19:21）：`adb` 无设备、`emulator/qemu=[]`、5554 未监听、`state=VALIDATED`、`device_started=false`、无 `*__device`、无 staging、乙 LT-13 最后写入仍为 20:01:53。

- `POST /api/runs/lt11c_stage_b_real_v1/replay` → **202**，`job_id=replay-97b18e494f70`，`state=QUEUED`；入队记录 `root_request_sha256=eb8813a0…`（与根请求/记录一致）；**仅此一次 POST，无重试**。
- 状态机时间线（轮询，56 次）：
  - `20:19:21` `QUEUED` → `REPLAYING`（`status=replay_running`，`replay_started=true`，`device_started=false`，progress `starting`）。
  - `20:19:24` `REPLAYING` progress `{stage:"device-subprocess-starting", runner:"real", version:"8.1", child_run_id:"lt11c_stage_b_real_v1__device", package_id:"pkg_cfde57d5823e9a96"}`。
  - `20:22:09` **`VERDICT`**：`status=ok`、`replay.status=COMPLETED`、`execution_status=COMPLETED`、`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`、`device_started=true`、`replay_started=true`、`is_replay_result=true`、`errors=[]`；progress `device-result-ingested`。
- 子 run `run.log`（20:19:22–20:21:42，约 2m48s）：`candidate PASS: 6 events (4 actions), lines=[33..38], sha=7feb8423…`；`emulator launched pid=63772`（`Pixel_9 -port 5554 -no-window -no-audio -no-snapshot -no-boot-anim -gpu swiftshader_indirect`）；boot 42.8s；install PASS（actual 2.7.50550-alpha-2025-11-17/50550）；profile gate match stable `1b1411be…`；IME `gboard-show-ime` ready；**reset 1 次** rc=0 lists `[alpha,beta,gamma]`；clean-reset binding valid target_row=beta；pre-replay gate passed；Replayer v8.1 rc=0（19.6s）；独立 Oracle：`COMPLETED + TARGET_VIOLATION, target=True`；IME restore `restored=True errors=[]`；emulator 停止。
- 无 `-wipe-data`；无真实 LLM（`no_real_llm=true`、`agent_model=null`、`real_model_called=false`）；无重试；adapter `returncode=0`。

## 5. 结果与证据

根 run（`GET /api/runs/lt11c_stage_b_real_v1`、`GET /replay-result` 200）：

- `state=VERDICT`、`status=ok`、`offline_only=false`、`mock=true`（离线候选 mock）、`device_started=true`、`real_model_called=false`、`replay_started=true`、`reserved_states_entered=true`、`replay_result_path=replay-result-1.json`。
- `replay`: `status=COMPLETED`、`execution_status=COMPLETED`、`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`、`verdict.kind=oracle_verdict`、`attempt=1`、`oracle_verdict_allowed=true`、`require_device_profile=true`、`errors=[]`；`result_sha256=3b4d59d26835c246b3b7ca7180bb0c7d542eeee06417eda8f96132b0b90d4bdd`、`result_bytes=12289`。
- `adapter_metadata`: `runner="real"`、`device_started=true`、`fixture=false`、`real_model_called=false`、`returncode=0`、`version="8.1"`、`child_run_id="lt11c_stage_b_real_v1__device"`、`evidence_dir="replay"`。
- 根 `replay-result-1.json`（12,289 B，sha `3b4d59d2…`）：`COMPLETED + TARGET_VIOLATION`、`target_reproduced=true`；counts `input_event_count=6, input_action_count=4, actual_action_count=4`；`skipped_events` 2（33/38 PBT_BOUNDARY_ONLY）、`unresolved_events=[]`。
- **violation 保留**：`observed="f}&("`、`expected="f}&(<%xW"`、`step=38`、`pbt_id="pbt-03"`、`code="TITLE_TRUNCATED_PREFIX"`、`event_id="wiki_rename102_v2-line-000038"`、`context` 原文；`evidence_path="replay/xml/replay_after.xml"` 存在（39,383 B，sha `04e37ddddbcefe7074228c89bd59ad38d96b4d60bbc88cbe5af4c062f00e96da`）。
- **evidence**：`run_dir="runs/lt11c_stage_b_real_v1"`、`manifest="replay/device_manifest.json"`、`events="replay/events.jsonl"`、`oracle_result="replay/oracle_result.json"`、`replay_log="replay/replay_stdout.log"`、`candidate_trace="replay/candidate.jsonl"`、`request="replay/request.json"`、`device_profile="replay/device_profile_baseline.json"`；`evidence.files` **43 项全部 `replay/...`**，逐文件存在且 sha256/bytes 与复制字节一致；`replay/replay-result-1.json` 不存在（子根结果未复制）。
- hashes：`candidate_trace_sha256=7feb8423…bd9188`、`device_profile_hash=1b1411be…8402`、`source_trace_sha256=7bc19caf…`、`normalized_trace_sha256=21bf1d6d…`、`request_sha256=9e291ef3c12766a6d556ccf288b634d50c46fb26127a23151f91bfac9248e92b`（子请求）、`app_apk_sha256=fa74af46…`、`reset_preset_sha256=7c559f66…` 等；`versions.replayer_version="Replayer_Mode1 v8.1 (sha256=eb226d00…) [LT-WO-12C formal entry]"`、`oracle_version="independent-wiki-rename-oracle-1"`。
- **根/子请求分离绑定**：根 `request.json` 1,651 B sha `eb8813a0…`；子 `replay/request.json` 46,882 B sha `9e291ef3…`；两者不同；`evidence.request=replay/request.json`；`manifest.request.sha256 = replay.root_request_sha256 = eb8813a0…`；`replay.request_binding`: `root_request_sha256=eb8813a0…`、`root_request_recorded_sha256=eb8813a0…`、`root_request_replay_recorded_sha256=eb8813a0…`、`root_request_matches_record=true`、`evidence_request_path="replay/request.json"`、`child_request_sha256=9e291ef3…`、`bindings_separate=true`。
- **独立只读复验**：`replay_validation.validate_replay_result`（`allow_oracle_verdict=True`、`require_device_profile=True`、expected frozen `1b1411be…`）→ `valid=true`、errors `[]`、warnings `[]`、checks 7/7 PASS（schema/identity/execution_oracle_target/evidence/request_binding/hashes/counts）。
- 根 run 产物：97 文件 / 6,179,830 B（8 个离线根文件 + `replay/` 88 文件 + 根 `replay-result-1.json`）；`manifest.artifacts` 96 项；根 `manifest.json` sha `32097e90…`；根 `replay-result-1.json` 12,289 B `3b4d59d2…`。
- 子 run `lt11c_stage_b_real_v1__device`：89 文件 / 5,924,583 B；`replay-result-1.json` 11,924 B sha `ccba4c39…`；`oracle_result.json` 11,369 B sha `aea30d52…`；`summary`: `status=TARGET_VIOLATION`、`COMPLETED`、target true、candidate 6/4 lines 33–38、trace `7feb8423…`；`manifest`: `no_real_llm=true`、`mock_candidate=true`、replayer frozen `eb226d00…`、VC `c03da2cc…`、authorization 记录；保留作审计。

## 6. 子 run 清理、IME 恢复与设备释放

- `runs/lt11c_stage_b_real_v1__device/cleanup_verification.json`（20:22:05）：`clean=true`、`ime_restored=true`、`adb_serials=[]`、`port_5554_in_use=false`、`emulator_qemu_processes_after=[]`、`emulator_stop={status:"stopped", pid:63772, adb_emu_kill returncode:0}`。
- `emulator_stop.json`：`status=stopped`、`still_running=false`、`stopped_at=20:21:45`、`adb_serials_after=[]`、`port_5554_in_use_after=false`、`emulator_qemu_processes_after=[]`、`clean=true`。
- IME（`ime/ime_environment.json`）：模式 `gboard-show-ime`，`restored=true`、`errors=[]`；`before_apply` 与 `after_restore` 一致：`show_ime_with_hard_keyboard="0"`、`default_input_method="com.github.uiautomator/.AdbKeyboard"`；restore 命令 rc=0。
- 回放完成后实测（服务仍在时与停止后）：`adb devices -l` 仅空列表；5554 无监听；无 `emulator`/`qemu` 进程；无 replayer 进程；`runs/.replay_staging_*` 为空。
- 服务在结果/证据/清理/快照全部采集后停止：端口 8000 已释放（0 监听）；无残留 python/uvicorn 进程；子 run 保留审计（不自动清理）。**未重启、未二次尝试。**

## 7. 旧资产未改确认

前后整树/关键哈希快照对比（预快照在服务启动前采集；详见 FILE_HASHES）：

| 资产 | 对比结果 |
|---|---|
| `uploads/`（`pkg_cfde57…`、`pkg_6e452…`） | 499 文件前后逐字节一致；重新上传 409 未覆盖 |
| 既有 `runs/`（18 目录，含 `m3_upload_ui_v1`、`lt10_*`、`lt12_*`、`lt12b_*`、`lt12c_*`、`lt13_*`、stub/smoke 等） | 114 个关键文件（manifest/request/replay-result/candidate_keep/summary/cleanup/oracle_result/run.log/DELIVERABLE 等）逐字节一致；`runs/` 新增目录恰为 `lt11c_stage_b_real_v1` 与 `lt11c_stage_b_real_v1__device`，无删除 |
| `platform/device/`（含乙 LT-12C/13 文件） | 93 文件前后一致（排除并已删除预检误生成的 `device_replay.cpython-39.pyc`，见 §1）；`device_replay.py`/`oracle_contract`/README 等未改 |
| `web/` | 17,956 文件前后整树一致 |
| `contracts/` | 5 文件前后一致（`replay-result-1.schema.json` sha `67522927…` 未改） |
| `packages/` | 4 文件前后一致（zip `cfde57d5…`、build.json/build_package.py/README） |
| 后端代码/文档/测试 | `replay_validation.py` `553b58da…`/`87e57478…`、`run_service.py` `e9ff040c…`/`2617bf1a…`、`api.py` `e22a6791…`/`474e8345…`、`local_replay_adapter.py` `105be128…`/`108a7e7c…`、`README.md` `c0e1e4f7…`/`a61960c6…`、`test_platform_lt11c.py` `f3da000e…`/`8518106c…`、`test_platform_replay_jobs.py` `d32b0605…`/`0e06f24b…` 均与阶段 A 终态一致；无 `.py`/契约/README 修改 |
| 乙侧资产 | LT-13 `manifest/replay-result/cleanup/emulator_stop/run.log/DELIVERABLE`、LT-12C 关键文件、`platform/device` 均一致；未触碰乙文件 |

- 20:02 之后仓库内新增/变更仅：新根 run、新子 run、本回执与 `LT-WO-11C_STAGE_B_FILE_HASHES.json`（新交付记录）。服务运行未产生新的 backend pycache 更新（19:23 后无）；`platform/device` 预检 pycache 已移除。
- 未改：`platform/device/` 源码、`web/`、`contracts/`、`experiments/`、`agentic_replayer/`、源包、既有 `runs/`、`uploads/`、`packages/`、后端代码/README/测试。

## 8. 异常/偏差与说明

1. **重新上传返回 409 `PACKAGE_EXISTS`**：同一 zip（`cfde57d5…`）在 `uploads/` 已存在；后端设计拒绝重复上传且不覆盖。按 `packages/README.md` 复用既有 `pkg_cfde57d5823e9a96` 创建新 run；`uploads/` 499 文件哈希前后一致。
2. **health 无顶层 `device_started`**：`/api/health` 未定义该字段（阶段 A health 字段集）；以 `GET /api/runs/{run_id}` 的 `device_started=false`（回放前）/`true`（回放后）+ 无 child/staging/emulator 进程核对；未改代码。
3. **预检 pycache**：甲预检导入 `device_replay` 生成 `platform/device/__pycache__/device_replay.cpython-39.pyc`（20:13:56），触发前已删除；设备源码未改；真实执行 `-B` 未再生成。快照对比已排除该临时文件。
4. **乙 LT-13 回执验收状态**：甲可见范围内 乙 LT-13 目录已落盘、设备清理 clean、无活动进程/设备；回执验收由司令部另行确认。甲在触发前再次确认设备空闲；本次指令为阶段 B 放行。
5. **单次成功**：首次尝试即通过；无失败/重试/异常结论，故未触发“停住保留现场”分支；无 `-wipe-data`；无真实 LLM；无并发 AVD。
6. **服务已停止**：所有验证与快照完成后停止，端口 8000 释放；子 run 保留；未重启服务。

## 9. 哈希索引

- 本回执：`platform/backend/LT-WO-11C_STAGE_B_RECEIPT.md`（自身哈希见交付消息；不嵌入自引用）。
- 全量哈希清单：`platform/backend/LT-WO-11C_STAGE_B_FILE_HASHES.json`（含本回执哈希、新根 run 97 文件、子 run 89 文件、未改资产树摘要与关键哈希）。
- 关键运行哈希：根 `replay-result-1.json` `3b4d59d26835c246b3b7ca7180bb0c7d542eeee06417eda8f96132b0b90d4bdd`；根 `request.json` `eb8813a0…`；子 `replay/request.json` `9e291ef3…`；根 `manifest.json` `32097e90…`；子 `manifest.json` `236fc4d7…`；`replay/xml/replay_after.xml` `04e37ddd…`；子 `oracle_result.json` `aea30d52…`；子 `replay-result-1.json` `ccba4c39…`；包 zip `cfde57d5…d4baa8`。
- 新 run/子 run 的所有文件完整 SHA-256/bytes 见 FILE_HASHES；未改资产的全量预/后快照对比证据（upload/web/device/contracts/packages/existing-runs key）亦已在 §7 与 FILE_HASHES 记录。

## 10. 结论

**LT-WO-11C 阶段 B 真机正例联调一次通过。** 平台后端真实执行链（上传接口 → 新 run → CLI 显式 opt-in 服务 → `POST /replay` → `LocalReplayAdapter` 真实子进程 `device_replay.py` → Pixel_9/emulator-5554 → Replayer_Mode1 v8.1 → 独立 Oracle → 后端校验/改写/绑定）产出预期的 `COMPLETED + TARGET_VIOLATION` 根结果；证据/哈希/violation 字段/根-子请求分离绑定全部满足；子 run cleanup clean、IME 已恢复、设备释放；旧资产与乙侧资产未改；无真实 LLM、无 `-wipe-data`、无重试、无代码/契约修改。
