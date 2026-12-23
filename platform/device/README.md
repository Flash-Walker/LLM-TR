# platform/device — AVD 生命周期、profile 基线、LT-WO-10/12B/12C 真实回放、LT-WO-13 负对照、LT-WO-12 独立 Oracle 与假阳性复评

- 状态：
  - **D2–D3 原型已实跑通过**（2026-12-17，Asia/Shanghai）
  - **D4–D5 / LT-WO-07B 已完成**（2026-12-17）：冻结 profile 基线 + 比较逻辑（无任何设备操作）
  - **D6–D7 / LT-WO-10 已完成**（2026-12-17）：Replayer_Mode1 子进程适配器 + Pixel_9 真实回放（v8.1 基线 + v9.0 对照；合计 2 次 reset）
  - **D8 / LT-WO-12 已完成**（2026-12-17）：LT-10 假阳性复评（确认旧 `bug_reproduced=true` 为假阳性，第 37 行未解决）+ 独立 Wiki rename Oracle + 离线正/负例/前置缺失/行位扰动验证（**未启动设备/未运行 Replayer/未调用模型**）
  - **D8 收尾 / LT-WO-12B 已完成**（2026-12-17）：干净 reset 目标重绑定 + IME 环境修复后，在 Pixel_9 完成一次真实 v8.1 正例回放（attempt 2 `runs/lt12b_replay_v81_positive_v2`）：`execution_status=COMPLETED`、`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`；attempt 1 在 Replayer 前因就绪检查误报安全中止；2 次尝试共 2 次 reset；每次均停 emulator、恢复 IME、清理确认。
  - **LT-WO-12C 已完成**（2026-12-17）：`device_replay.py` 改造为 `LocalReplayAdapter` 可直接调用的正式 v8.1 入口（通用候选、IME 记录/恢复、clean-reset gate、独立 Oracle、失败 fail-closed）；完成**一次**真机冒烟 `runs/lt12c_device_replay_v81_v1`（1 次尝试/1 次 reset）：`COMPLETED + TARGET_VIOLATION`、`target_reproduced=true`、schema PASS、IME 恢复、清理干净。
  - **LT-WO-13 真机负对照已完成**（2026-12-17）：用正式入口跑 5-event 负向候选（33/34/35/36/38，删除 line37 OK 点击；3 actions），独立 run `runs/lt13_device_replay_v81_negative_v1`（1 次尝试/1 次 reset）：`execution_status=COMPLETED`、`oracle_status=PRECONDITION_MISSING`、`target_reproduced=null`、`violation_details=[]`；`target_action_present_in_candidate=false`；弹窗仍打开、重置态 Saved 行仍 `alpha/beta/gamma`；未出现 TARGET_VIOLATION/NOT_REPRODUCED/EXECUTION_UNRESOLVED/NOT_EVALUABLE；schema PASS、IME 恢复、清理干净、退出 0。
  - **LT-WO-15E B 段已完成**（2026-12-18，仅离线；**不跑真机**）：正式入口任务标签参数化（默认中性 `LLM-TR`，可选 `--task`，request/manifest/summary/clean-reset binding 四处一致，兼容既有 `LocalReplayAdapter` CLI）；`replay_gates.py` 候选缺目标动作归一化收紧为必须 `dialog_open=true` + `status="RENAME_DIALOG_OPEN"`，并在 `candidate_policy` 保留被抑制原始 finding 摘要（不再只留数量）；非 RENAME/非 dialog_open 负例不归一、不丢原始 finding。136 项设备离线测试双解释器通过。A/C 历史 run 由旧 device hash 生成，未改写。
- 范围：目标 AVD 生命周期、包内 APK 安装与版本校验、`device-profile-1` 采集、reset 包装器、冻结基线与 profile 比较、LT-WO-10 Replayer 子进程适配器与回放证据/结果产出、LT-WO-12 独立 Oracle/replay-result-1 组装/假阳性复评、LT-WO-12B clean-reset 绑定/IME 环境卫生/真实正例回放、LT-WO-12C 正式平台回放入口（CLI 兼容、通用候选、IME、clean-reset、独立 Oracle）、**LT-WO-13 5-event 真机负对照**。
- 边界：D2–D5 历史阶段不含 Replayer；LT-WO-10 只运行冻结的 `Replayer_Mode1.py`；LT-WO-12 离线分析；LT-WO-12B 仅按授权操作 Pixel_9/emulator-5554、最多 2 次 v8.1 尝试（每次最多 1 次 reset）；LT-WO-12C 仅 1 次 v8.1 冒烟/1 次 reset；LT-WO-13 仅 1 次尝试/1 次 reset；无 `-wipe-data`、无真实 LLM、不改冻结 Replayer/VC、源包、候选 trace、原始契约、`contracts/`、`experiments/`、`agentic_replayer/`、`platform/backend/`、`web/` 或既有 `runs/lt10_*`/`runs/lt12_*`/`runs/lt12b_*`/`runs/lt12c_*` 目录。候选是 M3 **mock candidate**（`mock_candidate=true`），不是真实模型结果；真实正例/负对照指在设备上真实执行指定 mock 候选并得到独立 Oracle 判定，不等于真实模型候选或真实用户缺陷已复现。

## 严格的启动护栏

- 只允许 AVD **`Pixel_9`**；
- 只允许 serial **`emulator-5554`** / console port **5554**；
- 启动参数必须含 **`-no-window`**；
- 禁止 `-wipe-data`；
- 启动前检查 5554 端口与 `emulator-5554`：已存在时直接中止，不抢占、不停止别人的 emulator；
- 结束时只停本次 `launch_emulator()` 启动的进程：先 `adb -s emulator-5554 emu kill`，失败才 `taskkill /PID <我们的 pid> /T /F`；
- 本次实跑只做了**一次** reset（历史 `RestartWiki_rename.py` 的一次 `pm clear`）；不删除 AVD、不安装其他 APK、不换 AVD/serial。

## 文件

| 文件 | 职责 |
|---|---|
| `device_common.py` | 目标常量、哈希/命令/ADB 辅助、路径与证据读写 |
| `device_lifecycle.py` | 启动护栏、preflight、启动、`boot_completed` 轮询、AVD 名称核对、停止 |
| `device_app.py` | APK SHA-256 校验、`adb install -r -d -t`、安装输出与 `dumpsys package` 版本核对 |
| `device_profile.py` | 采集 `getprop`/`wm size`/`wm density`/`settings`/`dumpsys`，解析并生成 `device_profile.json` 与 `profile_hash` |
| `device_reset.py` | 不改历史脚本的 reset 包装器：校验 preset SHA-256，加载脚本后覆盖 `ADB`/`SERIAL`/`PRESET` 再调用 `main()`；LT-WO-10 增加可选 `--script-path`/`--preset-path` 以使用上传包内对应文件，默认值不变 |
| `device_smoke.py` | 串行编排全流程并落盘证据；任一步失败即停止并退出 |
| `replayer_adapter.py` | **LT-WO-10**：Replayer_Mode1 Python runner（显式构造 `Mode1Replayer(...)`，无 argparse 假设）+ 旧结果解析/状态映射/证据校验/`replay-result-1` 组装 |
| `device_replay.py` | **LT-WO-12C 正式 v8.1 回放入口**（`LocalReplayAdapter` CLI 兼容）：通用候选 → 输入/契约预检 → Pixel_9 安装/profile gate → IME 环境记录/设置/恢复 → 一次 reset + clean-reset binding + pre-replay gate → Replayer → 独立 Oracle → `replay-result-1`/证据/schema → 停设备清理；新增可选 `--oracle-contract`/`--reference-reset-xml`/`--ime-mode`/`--desired-ime` |
| `candidate_preparation.py` | **LT-WO-12C**：通用候选动态生成与校验（存在、保序、无重复、非空、来自上传包；无固定 6 事件/33–38/`MonkeyStepsCount==18` 约束） |
| `ime_environment.py` | **LT-WO-12C**：Gboard LatinIME + `show_ime_with_hard_keyboard=1` 的记录/就绪判定/恢复（observer 整型仅记录；可离线注入 shell runner 测试） |
| `replay_gates.py` | **LT-WO-12C/13**：clean-reset+IME pre-replay gate、独立 Oracle 选择（动作目标不匹配→`EXECUTION_UNRESOLVED`；候选缺目标确认动作且 Oracle 为前置缺失→`COMPLETED+PRECONDITION_MISSING`，`violation_details=[]`、显式 `TARGET_ACTION_NOT_IN_CANDIDATE` precondition 事件；旧 `bug_reproduced` 不参与） |
| `oracle_fixtures/lt13_candidate_keep_5event.json` | **LT-WO-13** 负对照 keep（M3 keep 删去 line-000037；5 events/3 actions；mock） |
| `validate_replay_result.py` | **LT-WO-10**：用 Anaconda/jsonschema 校验 `replay-result-1.schema.json`，并复算证据路径/SHA-256 |
| `independent_oracle.py` | **LT-WO-12**：独立 Wiki rename Oracle（只读 post-action XML + 冻结输入契约；目标绑定/行位扰动 fail-closed；不 import/调用旧 VC/Replayer） |
| `oracle_result.py` | **LT-WO-12**：platform 层 `replay-result-1` 组装与不变量校验；支持 `COMPLETED + oracle_status=PRECONDITION_MISSING`（D8 扩展），不调用 P0 `validated_target_reproduced` |
| `run_oracle.py` | **LT-WO-12**：离线 CLI；`evaluate` / `selftest` / `audit-lt10`（只读复制证据、重算哈希、写复评 `replay-result-1` 与审计报告） |
| `oracle_inputs/wiki_rename102_v2.json` | **LT-WO-12** 冻结输入契约：expected new name `f}&(<%xW`、old target `gamma`、目标行槽位/上下文、OK 点击目标与行位扰动绑定策略（**LT-WO-12B 未修改**） |
| `oracle_inputs/wiki_rename102_v2_clean_reset.json` | **LT-WO-12B** run-specific 契约：clean reset 状态 old target `beta`、row1、上下文 `alpha`/`gamma`、expected `f}&(<%xW` |
| `clean_reset_binding.py` | **LT-WO-12B** reset-after XML 前置绑定校验（row1=beta、上下文 alpha/gamma、长按点入 row1、几何/旧名/无前缀）；fail-closed |
| `lt12b_replay.py` | **LT-WO-12B** 单次尝试编排：IME 环境卫生（Gboard+show_ime=1，记录/恢复）、reference/actual binding 校验、Replayer v8.1、独立 Oracle 与 `replay-result-1`、清理确认 |
| `oracle_fixtures/` | **LT-WO-12 / 12B** 正例/负例/前置缺失/行位扰动离线 fixtures；`oracle_fixtures/clean_reset/` 为 clean-reset 专用 fixtures + 生成脚本 |
| `LT-WO-10_REMEDIATION.md` | **LT-WO-12** 对 LT-WO-10 缺少 `.bak`/MD5 的整改记录、旧版可恢复性核查与后续备份规则 |
| `validate_device_profile.py` | 用 JSON Schema Draft 2020-12 校验 `device_profile.json` 并复算 `profile_hash`（需要 `jsonschema`） |
| `profile_compare.py` | **LT-WO-07B**：冻结基线（去 `captured_at`/`notes`，重算 `profile_hash`）与稳定字段比较；mismatch 返回 `DEVICE_MISMATCH` |
| `profiles/wiki_rename102_v2_device_profile_v1.json` | **LT-WO-07B** 冻结基线（v1），不随 live 采集变化 |
| `profiles/wiki_rename102_v2_device_profile_v1.schema_validation.json` | 基线的 schema + hash 校验报告（Anaconda/jsonschema） |
| `profiles/wiki_rename102_v2_device_profile_v1.live_smoke_comparison.json` | 用 `profile_compare.py compare` 对 `runs/device_smoke_v1/device_profile.json` 与基线比较的结果（`MATCH`, diff 0） |

> 注意：本仓库没有顶层 `platform/__init__.py`，而 Python 标准库已有顶层 `platform` 模块，因此不要用 `import platform.device...`。脚本直接执行，或把 `platform/device` 加入 `sys.path`（测试即如此）。

## 实跑命令

已在 `runs/device_smoke_v1/` 生成证据；`device_smoke.py` 对非空 run 目录会拒绝覆盖，避免重跑 reset。

```powershell
# 设备写操作；仅在有 LT-WO-07/LT-10 授权时执行。
py -3.9 -B platform\device\device_smoke.py
```

该命令依次执行：preflight（校验 APK/preset/脚本哈希、端口与目标 serial 空闲）→ 启动 Pixel_9（`-no-window`）→ 等 `sys.boot_completed=1` → 核验 AVD 名 → 安装 APK → 校验实际 `versionName/versionCode` → 采集 profile → **一次** reset → 停止本次 emulator。

本次实跑的解释器：`C:\Users\Lenovo\AppData\Local\Programs\Python\Python39\python.exe`（3.9.13，含 `uiautomator2 3.7.0`）。  
Schema 校验用 `D:\Anaconda\python.exe`（3.11.7，含 `jsonschema 4.19.2`）：

```powershell
& 'D:\Anaconda\python.exe' -B platform\device\validate_device_profile.py `
  --profile runs\device_smoke_v1\device_profile.json `
  --schema contracts\device-profile-1.schema.json `
  --out runs\device_smoke_v1\device_profile_schema_validation.json
```

## 本次实跑结果（2026-12-17）

- 启动：`Pixel_9`，`-avd Pixel_9 -port 5554 -no-window -no-audio -no-snapshot -no-boot-anim -gpu swiftshader_indirect`；boot 用时 33.86 s；`adb emu avd name` 返回 `Pixel_9`。
- 安装：`adb -s emulator-5554 install -r -d -t ...\app\org.wikipedia.alpha-2.12.0-vc149.apk`，输出 `Performing Streamed Install` / `Success`；实际 `versionName=2.7.50550-alpha-2025-11-17`、`versionCode=50550`（与裁决基线一致，不使用 manifest 错误元数据）。
- profile：`device_profile.json`，`profile_hash=7d49a68a7ef31c181cb43684d5656b51fa042874cabc7ff829a3cc4ddc2901b5`；Schema 校验 `PASS`、hash 复算一致。
- reset：preset SHA-256 `7c559f66c30906e9208637e2bb797be4088d15dbaed97082e378b456f6140367` 校验通过；退出码 `0`；stdout 含 `RESTART-WIKI-RENAME OK` 与 `verify: 3 lists present: ['alpha', 'beta', 'gamma']`。
- 停止：`adb -s emulator-5554 emu kill` 返回 `OK: killing emulator, bye bye`；进程退出码 0；`still_running=false`。实跑后 `adb devices -l` 为空、5554 无监听。
- 未执行 Replayer，未调用模型；源包、K2R、Replayer、`experiments/`、`agentic_replayer/`、`contracts/`、`web/` 均未修改。

## LT-WO-07B — 冻结 profile 基线与比较逻辑（D4–D5，无设备操作）

### 冻结基线

- 基线文件：`platform/device/profiles/wiki_rename102_v2_device_profile_v1.json`
- 来源：`runs/device_smoke_v1/device_profile.json`（D2–D3 实采，保持**未被修改**：`profile_hash=7d49a68a7ef31c181cb43684d5656b51fa042874cabc7ff829a3cc4ddc2901b5`，文件 SHA-256 `0DD77592BBCA6C54C17E5B027C9476E1FC9898BE5087EEE1979077B622E1907D`）。
- 冻结规则：移除易变字段 `captured_at`、`notes`；移除旧 `profile_hash` 后按 `ensure_ascii=False, sort_keys=True, separators=(",", ":")` 规范化，重新计算 `profile_hash`：
  - **基线 `profile_hash` = `1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402`**
- 基线 schema 校验（Anaconda 3.11.7 + jsonschema 4.19.2）：`schema_valid=true`、`schema_errors=[]`、`profile_hash_stored == profile_hash_recomputed`、`result=PASS`；报告见 `platform/device/profiles/wiki_rename102_v2_device_profile_v1.schema_validation.json`。
- 应用基线仍为 `org.wikipedia.alpha / 2.7.50550-alpha-2025-11-17 / vc50550`；manifest 中 `2.12.0 / 149` 为已知错误元数据，未用于 profile 或比较。

### 比较逻辑（`profile_compare.py`）

- 忽略字段：`captured_at`、`notes`（易变）与 `profile_hash`（不参与字段比较；单独报告）。其余全部稳定字段逐字段比较，包括 `device_serial`、`emulator_flags`、`timezone`、`rotation`、`snapshot_name` 等，共 20 个。
- 一致：`match=true`、`status=MATCH`、`execution_status=null`、`oracle_status=NOT_EVALUABLE`、`target_reproduced=null`。
- 不一致：`match=false`、`status=DEVICE_MISMATCH`、`execution_status=DEVICE_MISMATCH`、`oracle_status=NOT_EVALUABLE`、`target_reproduced=null`；`diff_fields` 列出差异字段，`diffs[]` 逐项给出 `field`、`reason`（`value_mismatch` / `missing_in_live` / `missing_in_baseline`）、期望/实际值及是否存在标记。
- 缺少字段（任一侧）、多余字段、单字段/多字段差异、易变字段变化（不影响 match）、文件路径比较、坏输入报错（不伪装成 mismatch）均由 `tests/test_device_profile_compare.py` 覆盖。
- 不校验 `profile_hash` 本身；坏输入是结构化错误而非 `DEVICE_MISMATCH`。比较结果**不是 verdict**，不产生 `target_reproduced` 判定。

```powershell
# 比较当前 live 采集（只读，不触设备）与冻结基线
py -3.9 -B platform\device\profile_compare.py compare `
  --live runs\device_smoke_v1\device_profile.json `
  --baseline platform\device\profiles\wiki_rename102_v2_device_profile_v1.json

# 本次输出：status=MATCH, diff_count=0, checked_field_count=20,
#           stable_fields_hash_baseline == stable_fields_hash_live == 1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402,
#           profile_hash_live=7d49a68a7ef31c181cb43684d5656b51fa042874cabc7ff829a3cc4ddc2901b5（旧 smoke profile 哈希，未变），
#           ignored_fields=[captured_at, notes, profile_hash]
# 已落盘证据：platform/device/profiles/wiki_rename102_v2_device_profile_v1.live_smoke_comparison.json
```

冻结命令（已执行一次；重跑会重新生成基线文件，通常无需再跑）：

```powershell
py -3.9 -B platform\device\profile_compare.py freeze
```

## 证据位置（`runs/device_smoke_v1/`）

- 总览：`summary.json`、`run.log`
- 启动/停止：`preflight.json`、`launch.json`、`boot_wait.log`、`emulator_stdout.log`、`emulator_stderr.log`、`emulator_stop.json`
- 安装：`install_result.json`、`raw/install_stdout.txt`、`raw/install_stderr.txt`、`raw/dumpsys_package_after_install.txt`
- profile：`device_profile.json`、`device_profile_schema_validation.json`、`device_profile_manual_validation.json`、`raw/getprop.txt`、`raw/wm_size.txt`、`raw/wm_density.txt`、`raw/settings_font_scale.txt`、`raw/settings_user_rotation.txt`、`raw/settings_accelerometer_rotation.txt`、`raw/settings_system_locales.txt`、`raw/settings_auto_time_zone.txt`、`raw/dumpsys_window_displays.txt`、`raw/dumpsys_input.txt`、`raw/dumpsys_package.txt`、`raw/commands.json`、`raw/parsed_fields.json`
- reset：`reset_result.json`、`reset_stdout.log`、`reset_stderr.log`

## 离线单测

```powershell
# LT-WO-07B：冻结基线 + 比较逻辑（与 profile 解析/哈希/schema 测试一起）
py -3.9 -B -m unittest discover -s tests -p "test_device_profile*.py"
# 本次：Ran 37 tests, OK (skipped=2: jsonschema 不在 3.9 解释器中)
& 'D:\Anaconda\python.exe' -B -m unittest discover -s tests -p "test_device_profile*.py"
# 本次：Ran 37 tests, OK（含 jsonschema 测试）

# 全量设备离线测试
py -3.9 -B -m unittest discover -s tests -p "test_device_*.py"
# 本次：Ran 53 tests, OK (skipped=2)
& 'D:\Anaconda\python.exe' -B -m unittest discover -s tests -p "test_device_*.py"
# 本次：Ran 53 tests, OK
```

测试不动设备，只校验启动护栏、profile 解析/哈希/schema（有 jsonschema 时）、版本解析、preset 哈希、reset 包装器加载/覆盖逻辑，以及 **LT-WO-07B 的冻结基线、字段比较与 DEVICE_MISMATCH 结构**。

---

## LT-WO-10 / D6–D7 — Replayer_Mode1 适配器与 Pixel_9 真实回放（2026-12-17）

### 授权与边界

- 只操作一台 AVD：`Pixel_9` / `emulator-5554`；flags 与 LT-WO-07 相同：`-avd Pixel_9 -port 5554 -no-window -no-audio -no-snapshot -no-boot-anim -gpu swiftshader_indirect`；**无 `-wipe-data`**。
- 允许：启动、安装包内 APK（`-r -d -t`）、reset（最多 2 次）、运行 Replayer_Mode1、停止设备；**未调用真实 LLM**。
- 禁止且未做：其他 AVD/serial、`-wipe-data`、修改历史 `RestartWiki_rename.py` / `Replayer_Mode1.py` / `violation_checks.py` / 源包 / `contracts/` / `agentic_replayer/` / `platform/backend/`。
- 独立 Oracle **未实现**（LT-WO-12/D8）。本次是回放执行证据；`replay-result-1` 固定 `oracle_status=NOT_EVALUABLE`、`target_reproduced=null`、`violation_details=[]`、`extra_violations=[]`。

### 冻结组件配对（禁止混搭）

| run | Replayer_Mode1 | violation_checks.py | 说明 |
|---|---|---|---|
| `lt10_replay_v81_v1` | v8.1 `eb226d00…ae39b` | **平台包** `uploads/.../extracted/vc/violation_checks.py` `c03da2cc…3be4`（与 v8.1 SDK 同哈希） | 基线；`allow_empty_vc=False` |
| `lt10_replay_v90_v1` | v9.0 `56dd66b2…a5e36b` | v9.0 `51530fc3…d66f6` | 可选对照；使用 v9.0 一致性配对，未混用 v8.1 组件 |

两对文件均由适配器按 SHA-256 强校验；v8.1 额外断言使用平台包 VC。

### 候选 trace（`mock_candidate=true`）

- 候选来自 `runs/m3_upload_ui_v1/candidate_keep.json`（M3 mock 6 条，行 33–38）；不是真实模型结果。`manifest.json`、`request.json`、`summary.json` 均标 `mock_candidate=true`。
- 直接复制上传包 `steps.log` 第 33–38 行原始字节（保留行尾），得到 1467 字节、SHA-256 `7feb8423…bd9188`；6 events：`script_info start`（33）、`click`（34）、`click`（35）、`setText`（36）、`click`（37）、`script_info fail`（38）；4 actions + 2 PBT 边界。若与冻结哈希/行数不符则直接中止，**不回退到 70 行完整 trace**。
- 候选 trace 经 v8.1 / v9.0 `Mode1Replayer.parse()` 离线探测均为 `6 events (M=0, S=4, SI=2)`；VC 分别加载 10 / 43 个检查函数（均含 `test_rename_list`）。

### 命令与流程

```powershell
# 需显式 --execute；run 目录已存在则拒绝覆盖；单次调用最多一次 reset。
py -3.9 -B platform\device\device_replay.py --version 8.1 --execute
# 仅当 v8.1 execution_status=COMPLETED 后执行 v9.0 对照（独立 run_id；不替换 v8.1）
py -3.9 -B platform\device\device_replay.py --version 9.0 --execute
```

流程：输入/哈希校验 → 生成 `candidate.jsonl` → 启动 Pixel_9 → boot/AVD 名核对 → `adb install -r -d -t` + `versionName/versionCode` 核对 → 采集 live profile 与冻结基线比较（**mismatch 写 `DEVICE_MISMATCH` 并直接停止，不 reset/不 replay**）→ 采集 reset 前状态 → 用上传包内 `restart/RestartWiki_rename.py` + `preset_3lists.db` 执行**一次** reset → 采集 reset 后状态 → `replayer_adapter.py` 子进程显式构造 `Mode1Replayer(...)` 并 `run()` → 采集回放后状态 → 写 `events.jsonl`/`oracle_result.json`/`replay-result-1.json` → 校验 schema+证据 → 停设备并做清理确认。

`replayer_adapter.py` 实际传给 v8.1 的显式参数（完整见 `runs/lt10_replay_v81_v1/replayer_runner.json`）：
`log_path=D:\KEA\LLM-TR\runs\lt10_replay_v81_v1\candidate.jsonl`, `result_path=...\raw\replayer_result_v81.json`, `device_serial="emulator-5554"`, `vc_path=...\extracted\vc\violation_checks.py`, `allow_empty_vc=False`, `xml_dir=...\extracted\xml`, `package_name="org.wikipedia.alpha"`, `exempt_pairs=[]`, `pos_click_steps=[]`, `baseline_skip_steps=null`。v9.0 同参并显式 `strict_identity=false`。

### 实跑结果（2026-12-17，Asia/Shanghai）

| 项目 | v8.1 基线 `runs/lt10_replay_v81_v1` | v9.0 对照 `runs/lt10_replay_v90_v1` |
|---|---|---|
| 起止 | 14:32:35 → 14:34:45（stop/校验至 14:34:45） | 14:38:08 → 14:40:21 |
| boot | 39.95 s，AVD 名核验 `Pixel_9` | 31.45 s，AVD 名核验 `Pixel_9` |
| APK / 版本 | `org.wikipedia.alpha`；`2.7.50550-alpha-2025-11-17 / 50550` 一致 | 同左 |
| profile gate | `MATCH`，20 字段 diff 0；stable live = `1b1411be…8402`；live own `b7edd35b…4919` | `MATCH`，20 字段 diff 0；stable live = `1b1411be…8402`；live own `38f1249f…3590` |
| reset | rc=0；含 `RESTART-WIKI-RENAME OK` 与 `verify: 3 lists present: ['alpha', 'beta', 'gamma']`；35.0 s；reset 前 top=Launcher/lists=[]，后 top=`MainActivity`/lists=alpha,beta,gamma | rc=0；同两 marker；33.4 s；前 Launcher/lists=[]，后 `MainActivity`/lists=alpha,beta,gamma |
| Replayer 子进程 | rc=0；stdout 4973 B / stderr 0 B；19.38 s；Python 3.9.13 | rc=0；stdout 6168 B / stderr 0 B；17.66 s；Python 3.9.13 |
| `execution_status` | `COMPLETED` | `COMPLETED` |
| `oracle_status` / `target_reproduced` | `NOT_EVALUABLE` / `null` | `NOT_EVALUABLE` / `null` |
| `unresolved_events` / `skipped_events` | 0 / 2（仅 33、38 `PBT_BOUNDARY_ONLY`） | 0 / 2（仅 33、38 `PBT_BOUNDARY_ONLY`） |
| 旧结果（raw，旧 schema） | `bug_reproduced=true`, `protocol="strong"`, `total_events=6`, `ok=4`, `fail=0`, `stuck=false`, `c_unresolved_count=0`, `skipped=[]`, `unknown_action_count=0`, `verdict_kind="reproduced"`；SHA `930e8dd2…cfa52` | 同左（另有 v9.0 `bl306_*` 字段）；SHA `60a684b7…9ab6c` |
| `replay-result-1.json` SHA | `3b7a6d2c…dcdc32` | `deebac3f…6b20cd` |
| schema 校验（Anaconda/jsonschema） | **PASS**（schema_valid=true；40 条证据路径/HASH 校验 true） | **PASS**（schema_valid=true；40 条证据路径/HASH 校验 true） |
| 停机 | `adb emu kill` OK；立即快照曾见退出中的 `emulator.exe` PID 45604；随后 `cleanup_verification.json` 复核：adb 无设备、5554 空闲、无 emulator/qemu 进程，`clean=true` | `adb emu kill` OK；等待复核后 `clean=true`；adb 无设备、5554 空闲、无 emulator/qemu 进程 |

**执行状态与旧结果的关系（重要）**

- 两 run 均由 Replayer 报告 4 个 action `exec_log status=OK`、`stuck=false`、`fail=0`、`skipped=[]`、`c_unresolved_count=0`、`unknown_action_count=0`，且 6 个事件全部被解析执行；`COMPLETED` 仅表示“回放动作按序执行完成”，**不是**独立 Oracle 的 target 判定。
- 旧 Replayer 的 `bug_reproduced=true` 与 `verdict_kind="reproduced"` 仅保存在 `raw/replayer_result_v*.json` 和 `manifest.legacy_replayer_result`；**没有**复制到 `oracle_status` / `target_reproduced` / `violation_details`。旧 VC 的 `violation_details` 为 `#wiki-rename: new name 'f}&(<%xW' ABSENT from Saved page (titles=[], step=18)`；其中 `titles=[]` 是旧 VC 当时的观测，未经独立 Oracle 复核，不能当作已确认的缺陷复现；`replay-result-1` 的 `violation_details=[]`。
- **locator parity 注意**：两 run 的 `raw/replay_mismatch.jsonl` 均记录了 Script 坐标动作的中间定位/回退证据（v8.1：`RELOCATED=1`、`STUCK_ABSENT=10`、`PARITY_UNVERIFIED=2`；v9.0：`STUCK_ABSENT=8`、`PARITY_UNVERIFIED=3`）。v8.1/v9.0 对仅有坐标的 Script 动作会按记录坐标回退执行（`PARITY_UNVERIFIED`），这些行是定位器尝试/回退证据，不是 Replayer 的 FAIL/`stuck` 终结状态；`raw/` 与 `manifest.replay_evidence_audit` 已保留并量化，未静默丢弃。结论：动作已按记录顺序执行（Replayer 口径 `COMPLETED`），但 3 个坐标动作的 locator parity 未获验证，独立 Oracle `NOT_EVALUABLE`，不应把本次运行解读为“UI 定位配对验证通过”或“缺陷已由独立 Oracle 复现”。

### 证据位置

- v8.1：`runs/lt10_replay_v81_v1/`；v9.0：`runs/lt10_replay_v90_v1/`。
- 每个 run 均含：`replay-result-1.json`、`replay-result-1.schema_validation.json`、`events.jsonl`、`oracle_result.json`、`manifest.json`、`request.json`、`summary.json`、`run.log`、`candidate.jsonl`、`candidate_keep.json`、`device_profile.json`、`device_profile_baseline.json`、`profile_comparison.json`、`reset_before_state.json`/`reset_after_state.json`/`replay_after_state.json`、`reset/`（stdout/stderr/result/before/after XML+PNG）、`xml/`（记录 XML + `replay_after.xml`）、`screenshots/`（记录截图 + `replay_after.png`）、`raw/`（旧结果原样、`replayer_internal.json`、`replay_mismatch.jsonl`）、`replayer_stdout.log`、`replayer_stderr.log`、`replayer_runner.json`、`replayer_process.json`、`install_result.json`、`launch.json`、`boot_wait.log`、`emulator_stop.json`、`cleanup_verification.json`。
- 旧结果原样保留，未重写；`manifest.replay_result.sha256` 与结果文件一致。`oracle_result.json` 是明确的 `NOT_EVALUABLE` 占位文件，不是独立 Oracle 输出。

### 改动范围与离线测试

- 本次只改/新增：`platform/device/device_reset.py`（可选 `--script-path`/`--preset-path`，默认不变）、`platform/device/replayer_adapter.py`、`platform/device/device_replay.py`、`platform/device/validate_replay_result.py`、`tests/test_device_replayer.py`、`platform/device/README.md`、以及新 run 目录 `runs/lt10_replay_v81_v1/`、`runs/lt10_replay_v90_v1/`。
- 冻结历史文件哈希复核未变：v8.1 Replayer `eb226d00…ae39b`、v8.1 VC / 平台包 VC `c03da2cc…3be4`、v9.0 Replayer `56dd66b2…a5e36b`、v9.0 VC `51530fc3…d66f6`、源 `steps.log` `7bc19caf…6e2a`、reset 脚本 `0c472b32…43eb`、preset `7c559f66…0367`、冻结基线文件 `405773f6…48e3`（`profile_hash=1b1411be…8402`）。
- 离线单测（不动设备）：`py -3.9 -B -m unittest discover -s tests -p "test_device_*.py"` → **78 tests OK（skipped=3，均为 3.9 无 jsonschema）**；`Anaconda` → **78 tests OK**。其中 `tests/test_device_replayer.py` 25 项覆盖：显式参数构造与禁止空 VC/错 serial、v8.1/v9.0 配对哈希与混搭拒绝、旧结果解析、COMPLETED/STUCK/C-class/skip/unknown/INVALID_TRACE/INFRA_ERROR 映射、`bug_reproduced` 不提升、证据路径穿越/缺失/哈希篡改拒绝、profile mismatch 在 reset/replay 前 fail-closed、候选 trace 33–38 原始字节与 reset 包哈希；有 jsonschema 时额外做 schema 校验。

---

## LT-WO-12 / D8 — 独立 Oracle、LT-10 假阳性复评与行位扰动验证（2026-12-17，离线）

> **本轮不启动 AVD、不运行 Replayer、不调用真实模型、不修改既有 `runs/lt10_replay_*`。** 只读取既有 XML/截图/结果与输入契约，在新目录写复评与离线验证产物。

### 1. LT-10 假阳性复评（`runs/lt12_oracle_audit_v81_v1`、`runs/lt12_oracle_audit_v90_v1`）

- **复评结论：`FALSE_POSITIVE_CONFIRMED`**。v8.1 与 v9.0 的 `replay_after.xml` 完全相同（SHA-256 `8b9493cf…f0944`）：只有重命名弹窗窗口（`item_title` 节点数=0，`saved_page_visible=false`；`text_input` 文本=`f}&(<%xW`、`secondary_text_input`=`Description (optional)`、`button1`=`OK`、`button2`=`Cancel` 均在），**弹窗未关闭、OK 未被命中、Saved 页目标标题从未写入**。
- **旧 `bug_reproduced=true` 为假阳性**：旧 VC 在弹窗仍打开时查询 `org.wikipedia.alpha:id/item_title`，得到空集 `titles=[]`，错误地把“新名称不在 Saved 页”当作 violated=true；该空集来自弹窗层级，不是 Saved 页标题缺失的证据。旧 raw 结果（`bug_reproduced=true`、`verdict_kind=reproduced`、`violation_details` 中 `titles=[]`）原样复制到 `raw/legacy_replayer_result_v*.json` 并明确标为 legacy false positive，未进入新结果 oracle 字段。
- **第 37 行未解决（动作目标 != 预期 OK）**：
  - 预期点击目标：`android:id/button1` / `OK`，点击点 `[842,1060]`；
  - 观察到的 `replay_after.xml` 中：OK 按钮 bounds=`[758,1407][926,1533]`，Description bounds=`[133,1182][947,1328]`，点击点位于 `org.wikipedia.alpha:id/text_input`（Name 输入框）bounds=`[133,974][947,1120]` 内，**实际命中 Name 输入框，而非 OK**；截图红色点击标记中心（录制 `screenshot-18-070209973.png` 约 `[842,1060]`，`replay_after.png` 约 `[841.5,1059.5]`）也一致。
  - **对任务初始描述的纠偏**：任务描述说点击落到“描述框”；实际 XML 证据显示落到 **Name 输入框**（`text_input`），不是 Description（`secondary_text_input`）；两者都不是 OK，动作目标不匹配、弹窗未关闭、不能断言 Saved 页的结论不变。
  - 因此复评结果（`runs/lt12_oracle_audit_v81_v1/replay-result-1.json`、`..._v90_v1/...`）：`execution_status=EXECUTION_UNRESOLVED`、`oracle_status=NOT_EVALUABLE`、`target_reproduced=null`、`violation_details=[]`；`unresolved_events` 指向 `wiki_rename102_v2-line-000037`（含 `observed_hit_object`、点击点、OK/Description bounds、`dialog_open=true`）。**不输出 TARGET_VIOLATION**。
  - 目标对象绑定另有次级问题：reset 后、回放前 Saved 页为 `alpha`/`beta`/`gamma`（`reset/after.xml`），row index 1 是 `beta`；录制 pbt-03 目标锚点为 row index 1 的 `gamma`。录制长按坐标 `(112,1283.5)` 在 live 状态落到 `beta`，目标行身份未建立；因此即使 OK 被命中，也不能直接把它当作录制目标 `gamma` 的断言证据。审计报告记录为辅助绑定缺陷。
- **只读与重新哈希**：源 run 未修改；30 个复制文件写入新审计目录并在 `manifest.json` 记录 source path / source SHA-256 / copied SHA-256 / bytes；`events.jsonl` 为审计重写（第 37 行标 `UNRESOLVED`，34–36 行保留 legacy OK 并标审计注记）；结果 evidence 路径全部相对审计目录并重新计算 SHA-256；Anaconda+jsonschema 校验 **PASS**（41 条证据路径/HASH；`replay-result-1.schema_validation.json`）。审计报告：`audit_report.json`、`AUDIT.md`。

### 2. 独立 Oracle 状态语义（`independent_oracle.py`）

- **独立性**：只读 post-action XML（可选记录截图 SHA-256）与冻结输入契约 `oracle_inputs/wiki_rename102_v2.json`；**不 import/调用**历史 `violation_checks.py`、`Replayer_Mode1.py`、`agentic_replayer` 或 property 脚本，**不读取** `bug_reproduced`/`verdict_kind`。旧 Replayer/VC 只在审计报告中作为被审对象引用，不参与判定。
- **输入契约**：expected new name=`f}&(<%xW`；old target name=`gamma`；录制目标行 row index=1、container bounds `[42,1255][804,1312]`、长按点 `(112,1283.5)`；相邻上下文行 `:xXL` / `s];Tv)|[`；第 37 行确认点击 `(842,1060)` 预期命中 `android:id/button1`（OK）；观察步=第 38 行（pbt-03 fail boundary）。
- **`TARGET_VIOLATION`**：重命名弹窗关闭、Saved 页可见；目标行仍在录制 row slot/几何（容差 16 px）、相邻行上下文一致、旧名 `gamma` 不存在、目标行显示 expected 的**严格前缀**（`f}&(`）且前缀唯一；输出 `observed`/`expected`/`step`/`context`/`evidence_path`/`code`/`event_id`/`pbt_id` 明细。
- **`NOT_REPRODUCED`**：同一目标绑定下，目标行显示完整 `f}&(<%xW`；`target_reproduced=false`，`violation_details=[]`。
- **`PRECONDITION_MISSING`**：重命名弹窗仍开、Saved 页不可见、Saved 页空列表、目标行缺失、仍显示旧名 `gamma`、行序/几何/上下文变化、重复前缀、点击未命中 OK 等；**永不判为 TARGET_VIOLATION**，`target_reproduced=null`，并在缺失前置证据中给出 observed/expected。
- **`NOT_EVALUABLE`**：execution 未解决时（如第 37 行动作目标不匹配）不给目标判定，`target_reproduced=null`、`violation_details=[]`；原始观察/绑定仍保留供审计。
- **目标绑定规则（断言前必须通过）**：1) 弹窗必须关闭；2) Saved 页上下文可见；3) 目标行必须在录制 row index 与几何位置（容差内），相邻行顺序/标题一致；4) 旧目标标题 `gamma` 必须消失，目标行显示完整/严格前缀；5) 唯一前缀、无歧义；6) 弹窗可见时，按点击点与观察到的 OK bounds、实际命中 widget 比对（不看旧 Replayer `exec_log=OK`，也不只看坐标）。行顺序变化/弹窗下移/同坐标命中其他控件均 fail-closed。
- **绑定基线说明**：弹窗仍可见时直接校验 OK/输入框/实际命中对象；弹窗已关闭时 OK/输入框已不在层级中，断言绑定通过“目标行仍在录制槽位/几何 + 相邻行上下文 + 旧名消失 + 目标行显示完整/前缀”建立。真实正例回放应额外保存动作后/弹窗关闭前 XML 与命中 widget 证据；缺少这些证据时只能按保守绑定处理，不能冒充完整动作配对验证。
- **Oracle 版本**：`independent-wiki-rename-oracle-1`；输入契约 sha256 记录在 `manifest`/结果 `hashes.vc_sha256`（注意：此处 `vc_sha256` 是独立 Oracle 输入契约哈希，不是旧 VC；旧 VC 哈希仅作审计来源记录）。

### 3. 离线验证结果（`runs/lt12_oracle_selftest_v1/`）

14 个 fixture 全部通过（无设备/Replayer/模型；`execution_status=COMPLETED` 是 fixture 后状态分类假设，不是真实回放声明；`selftest_report.json` 记录每例绑定/证据/schema）：

| 类别 | 用例 | 独立 Oracle 结果 | 绑定/关键证据 |
|---|---|---|---|
| 正例 | `positive_recorded_fail_boundary`（上传包 `18-150218899-00022.xml` 副本） | **TARGET_VIOLATION**（target=`true`） | observed=`f}&(`，expected=`f}&(<%xW`，step=38，`TITLE_TRUNCATED_PREFIX`；目标行 slot/上下文/旧名消失均通过；schema PASS |
| 负例 | `negative_full_title` | **NOT_REPRODUCED**（target=`false`） | 目标行完整 `f}&(<%xW`；`violation_details=[]`；schema PASS |
| 前置缺失 | `precondition_old_name`（录制 `18-150152542-00021.xml`） | **PRECONDITION_MISSING**（target=`null`） | 仍显示旧名 `gamma`；`TARGET_STILL_OLD_NAME` |
| 前置缺失 | `precondition_target_missing` / `precondition_empty_saved_page` / `precondition_saved_page_not_visible` | **PRECONDITION_MISSING** | 目标行/目标列表缺失或 Saved 页不可见；非目标违例 |
| 前置缺失 | `precondition_dialog_open_replay_after`（LT-10 `replay_after.xml` 副本） | **PRECONDITION_MISSING** | `RENAME_DIALOG_OPEN` + `ACTION_TARGET_MISMATCH` + `CLICK_HIT_NAME_INPUT`；实际命中 `text_input`；D8 允许的 `COMPLETED + PRECONDITION_MISSING` 示例，schema PASS |
| 行位扰动 | `perturb_row_order_prefix_moved` | **PRECONDITION_MISSING** | 前缀移到 row0、目标槽位为 `:xXL`；`CONTEXT_ROWS_MISMATCH` + `PREFIX_OUTSIDE_TARGET_SLOT`；fail-closed |
| 行位扰动 | `perturb_context_rows_swapped` | **PRECONDITION_MISSING** | 目标槽位仍有前缀但相邻行交换；`CONTEXT_ROWS_MISMATCH` |
| 行位扰动 | `perturb_target_row_shifted` | **PRECONDITION_MISSING** | 目标行整体下移 200 px；`TARGET_ROW_GEOMETRY_MISMATCH` + `LONG_PRESS_POINT_NOT_IN_TARGET_ROW` |
| 行位扰动 | `perturb_duplicate_prefix` | **PRECONDITION_MISSING** | 两行前缀；`AMBIGUOUS_PREFIX` + context mismatch |
| 弹窗扰动 | `perturb_dialog_shifted_click_hits_description`、`perturb_dialog_click_hits_description_below_name` | **PRECONDITION_MISSING** | 弹窗下移后同坐标命中 `secondary_text_input`（Description）；`ACTION_TARGET_MISMATCH` + `CLICK_HIT_DESCRIPTION_INPUT`；非目标违例 |
| 同坐标其他控件 | `perturb_same_coord_hits_other_widget` | **PRECONDITION_MISSING** | 命中无关 overlay widget；`ACTION_TARGET_MISMATCH`；非目标违例 |

- 合计：**TARGET_VIOLATION=1**、**NOT_REPRODUCED=1**、**PRECONDITION_MISSING=12**；7 个扰动用例全部 fail-closed 为 PRECONDITION_MISSING，未出现 TARGET_VIOLATION。14 个 case 的 `replay-result-1.json` 均通过 Anaconda+jsonschema 校验（`cases/<case>/schema_validation.json`）。
- **重要限制**：正例 TARGET_VIOLATION 使用的是**录制原始失败边界 XML**，不是 LT-10 回放状态。LT-10 真实回放未产生 Saved 页截断状态；当前**无法在不启动设备的情况下得到 LT-10 真实正例的 TARGET_VIOLATION**。需要新设备授权后按第 5 节修复回放，才可能得到真实正例。

### 4. D8 结果组装与不变量（`oracle_result.py`）

- 实现平台层 `assemble_replay_result_1` / `result_from_oracle` / `validate_invariants` / `derive_display_conclusion`；**不修改 `contracts/`，不 import/call P0 `validated_target_reproduced`**。
- 支持并明确测试 **`COMPLETED + oracle_status=PRECONDITION_MISSING`**（D8 扩展）：`target_reproduced=null`，`violation_details` 可携带缺失前置 observed/expected 证据，`precondition_missing_events` 记录事件；五态展示为 PRECONDITION_MISSING。测试 `tests/test_device_oracle.py` 的 `test_completed_precondition_missing_d8_extension_is_supported` 等覆盖。
- 其他不变量：非 COMPLETED → `oracle_status=NOT_EVALUABLE` + target null + 空 violation_details；COMPLETED → `unresolved_events` 必须为空；TARGET_VIOLATION ↔ COMPLETED + target true + 非空 violation_details；NOT_REPRODUCED ↔ COMPLETED + target false + 空 violation_details；NOT_EVALUABLE → target null + 空 violation_details；`target_reproduced` 与 oracle_status 双向一致；`oracle_status=PRECONDITION_MISSING` 必须 COMPLETED（schema 约束；停止执行的 PRECONDITION_MISSING 用 execution=PRECONDITION_MISSING + oracle=NOT_EVALUABLE）。
- 证据路径/越界/缺失/坏哈希、unknown 字段、重复 unresolved/skipped、violation 字段完整性、版本/哈希格式等均在平台校验；证据树存在时逐文件复算 SHA-256 与 bytes（`tests/test_device_oracle.py` 覆盖，含 `../`、绝对路径、反斜杠、CR/LF、坏哈希、缺失文件）。

### 5. 备份整改记录（LT-WO-10 缺少 `.bak`）

- LT-WO-10 曾修改已有 `platform/device/device_reset.py`（14:25:41）与 `platform/device/README.md`（14:43:39）而未先建 `.bak`/记录 MD5。已检索工作区与临时目录：无可靠 LT-WO-10 前源码副本（仅有旧 `.pyc` 缓存，未反编译/未伪造历史备份）；遵守“禁止伪造历史备份”，未回填假 `.bak`。
- LT-WO-12 **修改 README 前**已创建真实备份：`platform/device/README.md.bak_lt12_pre_20261217`，MD5 `1e40981b000d6333482630e6f7efb813`（SHA-256 `4fa71caa…57b`，21932 B），与修改前 README 完全一致。
- `device_reset.py` LT-WO-12 未修改；当前 MD5 `52dc0092574c51d46d1565124e5a2527` / SHA-256 `95d66b38…e30`。后续改已有文件必须 `.bak_lt12_pre_<date>` + MD5 记录；详见 `LT-WO-10_REMEDIATION.md`。

### 6. 测试与改动范围

- 离线测试（不动设备）：`py -3.9 -B -m unittest discover -s tests -p "test_device_*.py"` → **98 tests OK（skipped=4：3 个旧 jsonschema + 1 个新 jsonschema）**；`Anaconda` → **98 tests OK**。其中 `tests/test_device_oracle.py` 20 项覆盖：Oracle 独立性（AST 检查禁止 import/调用旧 VC/Replayer/P0 校验）、正/负/前置缺失分类、实际 LT-10 `replay_after` 模态/空列表拒绝、行序/几何/弹窗/同坐标扰动 fail-closed、D8 不变量、证据路径/坏哈希/缺失、schema 校验、审计/selftest 产物一致性。
- 新增：`platform/device/independent_oracle.py`、`oracle_result.py`、`run_oracle.py`、`oracle_inputs/wiki_rename102_v2.json`、`oracle_fixtures/`（含生成脚本/README）、`LT-WO-10_REMEDIATION.md`、`README.md.bak_lt12_pre_20261217`、`tests/test_device_oracle.py`；新 run：`runs/lt12_oracle_audit_v81_v1/`、`runs/lt12_oracle_audit_v90_v1/`、`runs/lt12_oracle_selftest_v1/`。旧 runs 未修改。
- 未改：历史 Replayer/VC、源包、`contracts/`、`experiments/`、`agentic_replayer/`、`platform/backend/`、`web/`、既有 `runs/`。

### 7. 未决项与真实正例回放下一步（待新设备授权）

- 未决：真实 LT-10 回放尚未产生 TARGET_VIOLATION；独立 Oracle 只能在录制原始 fail-boundary 上判正例。LT-10 的第 37 行动作目标不匹配 + 第 34 行目标行错位，须修复后重新授权回放。
- 最小修复建议：
  1. **软键盘/弹窗几何**：录制第 37 行 OK 坐标以 IME 弹出、弹窗上移为前提；LT-10 回放中未见 IME，弹窗下移约 350 px，同一坐标落入 Name 输入框。回放应等待 IME 出现并校验弹窗布局，或直接按 `android:id/button1`/text=`OK` 定位并确认命中（不要使用裸坐标）。
  2. **目标行身份**：第 34 行长按前先验证目标行旧标题/槽位；reset 后 live 行是 `alpha`/`beta`/`gamma`，录制锚点 `gamma` 在 row2 而 row1 是 `beta`；应使用身份/上下文或重新录制目标行坐标，行序/布局变化时 fail-closed。
  3. **动作后证据与断言**：第 37 行后等待弹窗真正关闭并记录动作后 XML/截图；校验 OK 命中、弹窗关闭、Saved 页目标槽位显示完整/截断标题；保存动作前后 XML 与命中 widget，不依赖旧 Replayer `exec_log=OK`。
  4. **候选 trace 修复**：更新第 34/37 行坐标/定位（软键盘感知）或使用选择器；修复后重新走 LT-10 流程并再次评估；在获得新设备授权前不再启动 AVD/Replayer。

---

## LT-WO-12B / D8 收尾 — 干净 reset 重绑定 + IME 修复 + 真实 v8.1 正例回放（2026-12-17）

> **授权边界**：仅 Pixel_9 / emulator-5554，flags 同 LT-WO-07/10（无 `-wipe-data`）；最多 2 次 v8.1 尝试，每次最多 1 次 reset；候选固定 M3 mock 6 events（源行 33–38）；冻结 Replayer/VC、原始 `wiki_rename102_v2.json`、源包、contracts、既有 `runs/lt10_*` 与 `runs/lt12_*` 审计目录均未修改。真实正例指在设备上真实执行该 **mock 候选** 并得到独立 Oracle `TARGET_VIOLATION`，**不是**真实模型输出。

### 1. 尝试与结论总览

| 尝试/预检 | run_id | 结果 |
|---|---|---|
| IME 预检（非 v8.1 尝试，无 reset/无 Replayer） | 临时 boot（3 次，含 1 次脚本错误中止） | 确认原 AVD `show_ime_with_hard_keyboard=0`、默认/当前 IME=`com.github.uiautomator/.AdbKeyboard`（uiautomator2 的不可见输入法）；验证切换 Gboard LatinIME + `show_ime=1` 后 `mCurId=LatinIME`，恢复 `show_ime=0`/AdbKeyboard 成功；每次均停 emulator/清端口，无残留进程。 |
| 尝试 1 | `lt12b_replay_v81_positive_v1` | boot 33.6 s；安装/版本/ profile MATCH；Gboard+`show_ime=1` 就绪；reset rc=0（26.9 s，rows=`alpha/beta/gamma`），clean-reset binding `valid=true`；**在 Replayer 启动前**因 `_ime_ready` 把 `mSettingsObserver{...mShowImeWithHardKeyboard=2}` 误当有效设置值而安全中止（实际 `settings get show_ime=1`、default/cur 均为 LatinIME）；**未点击、未运行 Replayer**；`execution_status=PRECONDITION_MISSING`、`oracle_status=NOT_EVALUABLE`、target null，schema PASS；IME 已恢复；cleanup clean；用掉 1 次 reset。 |
| 尝试 2（最终） | `lt12b_replay_v81_positive_v2` | boot 33.5 s；安装/版本/ profile MATCH；Gboard+`show_ime=1` 就绪；reset rc=0（27.4 s，rows=`alpha/beta/gamma`），binding `valid=true`；pre-replay gate PASS；Replayer v8.1 rc=0（18.4 s，4 actions OK，stuck=false）；`replay_after` 为 Saved 页：`alpha` / `f}&(` / `gamma`，弹窗关闭、旧名 `beta` 消失、row1 槽位/几何匹配；独立 Oracle **`TARGET_VIOLATION`**；`execution_status=COMPLETED`、`target_reproduced=true`、`unresolved_events=[]`；schema PASS（54 条证据路径/HASH）；IME 已恢复；cleanup clean；用掉 1 次 reset。 |

- **总尝试次数=2（上限 2）**，总 reset=2（每尝试 1 次，无额外 reset）；**无第 3 次尝试**。尝试 1 未执行 Replayer，属于 pre-Replayer 安全中止；尝试 2 为唯一一次实际 v8.1 回放尝试且成功。
- 尝试 1 是已确认的“就绪检查解析误报”修正点（`mSettingsObserver` 整型不是 effective setting）；未修改候选、Replayer、VC、坐标或任何判定口径。

### 2. clean-reset 目标重绑定（先离线验证，再实际 reset XML 复验）

- 原契约 `oracle_inputs/wiki_rename102_v2.json`（old target `gamma`，row1，`:xXL`/`s];Tv)|[`）**保持不变**，SHA-256 `102b6842…a620`；原 14/14 selftest 保持可用。
- 新 run-specific 契约 `oracle_inputs/wiki_rename102_v2_clean_reset.json`（SHA-256 `220f1980…5f0`）：
  - old target=`beta`；row_index=1；regression row count=3；旧标题 bounds `[42,1255][125,1312]`、container bounds `[42,1255][804,1312]`、长按点 `(112,1283.5)`；
  - context rows：before=`alpha`、after=`gamma`；expected new name=`f}&(<%xW`；确认点击目标仍为 `android:id/button1`（OK）`[842,1060]`；
  - binding 仍为严格 fail-closed：弹窗关闭、Saved 页可见、目标槽位/几何、上下文、旧名消失、唯一前缀、缺一不可；行序/几何/弹窗/同坐标其他控件变化一律不判 TARGET_VIOLATION。
- 离线验证：`clean_reset_binding.py` 对 LT-10 `reset/after.xml` 参考与 LT-10/12B clean-reset fixtures 验证；正例/负例/旧名/缺失/空列表/弹窗/行序/几何/重复前缀/弹窗下移/同坐标其他控件共 **13 项 clean-reset 测试**覆盖。
- 实际 reset-after XML 验证（两次尝试均通过，`clean_reset_binding_validation.json`）：rows=`['alpha','beta','gamma']`，row1=`beta`（title bounds `[42,1255][125,1312]`，container `[42,1255][804,1312]`），长按点落入 row1，context `alpha`/`gamma`，expected/prefix 未提前出现；`valid=true`，`failure_codes=[]`。
- 预检/实际验证文件：`clean_reset_contract_precheck.json`、`clean_reset_binding_validation.json`、`reference/lt10_v81_reset_after_reference.xml`、`oracle/input_contract_clean_reset.json`。

### 3. 第 37 行 OK 未命中的 IME/布局修复

- **根因确认（IME 预检）**：AVD 默认 IME 是 `com.github.uiautomator/.AdbKeyboard`（uiautomator2 的不可见输入法），且 `show_ime_with_hard_keyboard=0`。LT-10/12 回放没有可见软键盘，弹窗保持下移；录制坐标 `(842,1060)` 在录制键盘弹出布局命中 OK，在无键盘布局命中 Name 输入框，导致动作未解决。
- **本次环境设置**（记录在 `request.json`、`summary.json`、`manifest.json`、`ime/ime_environment.json`；属 run-specific sanitation，**不是 device_profile 稳定字段**；profile gate 在设置前采集并 MATCH）：
  1. `ime enable com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME`
  2. `ime set com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME`
  3. `settings put secure default_input_method com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME`
  4. `settings put secure show_ime_with_hard_keyboard 1`
  5. 验证：`show_ime=1`、`default_input_method=LatinIME`、`mCurId=LatinIME`、LatinIME 在已启用列表；reset 后再次验证仍为 `show_ime=1 / default/cur=LatinIME`。
- **恢复**（回放后、停 emulator 前）：`ime set` + `default_input_method` 恢复为 `com.github.uiautomator/.AdbKeyboard`，`show_ime_with_hard_keyboard` 恢复为 `0`；验证 `show_ime=0`、`default/cur=AdbKeyboard`、`restored=true`。证据：`ime/before_apply.json`、`ime/after_apply.json`、`ime/after_reset.json`、`ime/after_restore.json`、`ime/ime_environment.json`。
- **预点击保护**：`pre_replay_gate.json` 要求 clean-reset binding 与 IME 就绪；OK 按钮仅在 frozen Replayer 打开弹窗后存在于层级中，回放前无法在不增加非候选 UI 动作（禁止）的前提下观察其 bounds，故门禁记录 `ok_bounds_precheck.available=false` 并采用“目标行 beta + alpha/gamma + IME ready”门禁；若回放后仍弹窗/未命中 OK，结果会是 `EXECUTION_UNRESOLVED`/`NOT_EVALUABLE` 而非盲点重试。本次尝试 2 的 Replayer 结果与 `replay_after` 证明 line37 命中 OK（弹窗关闭、Saved 页行更新）。

### 4. 真实正例回放与独立 Oracle 最终 verdict（尝试 2）

- `replay_after.xml`（SHA-256 见 manifest）与 [replay_after.png](runs/lt12b_replay_v81_positive_v2/screenshots/replay_after.png)：Saved 页，`item_title` 三行为 `alpha` / `f}&(` / `gamma`；`item_title_count=3`，无弹窗控件；row1 title bounds `[42,1255][115,1312]`、container `[42,1255][804,1312]`；旧名 `beta` 消失；context `alpha`/`gamma` 保持；top activity=`org.wikipedia.alpha/org.wikipedia.main.MainActivity`。
- **独立 Oracle（clean-reset 契约 + 实际 replay_after XML）**：`TARGET_VIOLATION`，`target_reproduced=true`，`binding_ok=true`，binding=`TARGET_ROW_BOUND_TRUNCATED_PREFIX`；旧 `beta` 不存在，row1 槽位/几何/上下文/唯一前缀全部通过。
- **`replay-result-1.json`**（`runs/lt12b_replay_v81_positive_v2/replay-result-1.json`，SHA-256 `d844a2cb…7554`）：
  - `execution_status=COMPLETED`、`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`、`unresolved_events=[]`、`extra_violations=[]`；`skipped_events` 仅 33/38 `PBT_BOUNDARY_ONLY`；
  - `violation_details[0]`：`observed="f}&("`、`expected="f}&(<%xW"`、`step=38`、`event_id=wiki_rename102_v2-line-000038`、`pbt_id=pbt-03`、`code=TITLE_TRUNCATED_PREFIX`、`evidence_path="xml/replay_after.xml"`、context 说明 Saved 页 row1 截断与旧 beta 消失；evidence 路径存在且哈希匹配；
  - `hashes.candidate_trace_sha256=7feb8423…bd9188`、`device_profile_hash=1b1411be…8402`、`source_trace_sha256=7bc19caf…6e2a`、`app_apk_sha256=fa74af46…d9e1`、`reset_preset_sha256=7c559f66…0367`、`vc_sha256=220f1980…5f0`（独立 Oracle 规则文件；Replayer 旧 VC `c03da2cc…3be4` 仅记录在 request/manifest，未用于 Oracle）；
  - schema 校验（Anaconda+jsonschema）：**PASS**，schema_valid=true，evidence_paths_valid=true，54 条证据路径/HASH。
- **旧 Replayer raw**：`raw/replayer_result_v81.json` 原样保留，`bug_reproduced=true`、`verdict_kind="reproduced"`、`ok=4`、`fail=0`、`stuck=false`；旧 VC detail 为 `TRUNCATED on Saved page -> observed 'f}&(' (titles=['alpha','f}&(', 'gamma'], step=18)`。该结果仅作 legacy raw 记录（`manifest.legacy_replayer_result.legacy_only=true`、`oracle_authority=false`），**不是** oracle 来源；Oracle 仅用 clean-reset 契约 + `replay_after.xml`。
- 运行参数/证据：Replayer v8.1 `eb226d00…ae39b` + 平台包 VC `c03da2cc…3be4`（`allow_empty_vc=false`、`package_name=org.wikipedia.alpha`、`device_serial=emulator-5554`）；stdout/stderr、runner/process、internal、mismatch log、candidate（1467 B/6 events）、reset 证据、profile 比对、安装/版本、IME 证据均在 run 目录。
- 尝试 2 清理：`adb -s emulator-5554 emu kill` OK；立即快照短暂 `emulator.exe` PID 48768 退出中；等待复核后 adb 无在线设备、5554 无监听、无 emulator/qemu 进程、`clean=true`、`ime_restored=true`；`cleanup_verification.json`/`emulator_stop.json` 已存。

### 5. 失败尝试（attempt 1）如实记录

- `runs/lt12b_replay_v81_positive_v1`：boot/install/profile MATCH；IME 设置/恢复成功；reset rc=0、rows=`alpha/beta/gamma`、binding `valid=true`；`pre_replay_gate` 仅因 `_ime_ready` 误读 `mSettingsObserver{...mShowImeWithHardKeyboard=2}` 而 `gate_passed=false`，在启动 Replayer 前中止（未盲点、未运行 Replayer、无旧 raw 结果）；`replay-result-1.json` 为 `execution_status=PRECONDITION_MISSING`、`oracle_status=NOT_EVALUABLE`、`target_reproduced=null`、`violation_details=[]`，schema PASS；IME 已恢复 0/AdbKeyboard；cleanup clean。
- 修正：attempt 2 的 `_ime_ready` 仅以 `settings secure show_ime_with_hard_keyboard` 读回、default IME、enabled IME、`mCurId` 为判据；`mSettingsObserver` 整型仅记录、不作 effective setting 判定。attempt 2 使用相同候选/契约/IME/绑定，未改 Replayer/VC/候选。
- 2 次尝试共 2 次 reset；无第 3 次尝试。attempt 1 的尝试结果/证据保留在 `runs/lt12b_replay_v81_positive_v1/`。

### 6. 备份、测试与范围

- **备份**：修改已有 `README.md` 前创建 `platform/device/README.md.bak_lt12b_pre_20261217`（MD5 `17380c77a323a64fbecd549efbb3b73b`，即 LT-12 结束时 README）；修改已有 `tests/test_device_oracle_clean_reset.py` 前创建 `tests/test_device_oracle_clean_reset.py.bak_lt12b_pre_20261217`（MD5 `fe7e40d93afaec5f63c3d32bc91a65df`）。`LT-WO-10_REMEDIATION.md` 中 README MD5 为 LT-12 阶段历史值；LT-12B 之后当前 README 哈希以本次 LT-12B 交付哈希清单为准。旧 `runs/lt12_oracle_*` 哈希清单为 LT-12 历史快照，未回溯修改。
- **测试**：`py -3.9 -B -m unittest discover -s tests -p "test_device_*.py"` → **111 tests OK（skipped=4，均为 3.9 无 jsonschema）**；`Anaconda` → **111 tests OK**。其中新增 `tests/test_device_oracle_clean_reset.py` **13 项**（clean-reset 契约/绑定、正/负/前置缺失/行序/弹窗扰动、证据越界/坏哈希、attempt 1 安全失败、attempt 2 真实正例与 Oracle 复算）；原 LT-WO-12 的 20 项 Oracle 测试与 98 项设备测试保持通过；原 14/14 selftest 未受影响。
- **新增**：`oracle_inputs/wiki_rename102_v2_clean_reset.json`、`clean_reset_binding.py`、`lt12b_replay.py`、`oracle_fixtures/clean_reset/` + `build_clean_reset_fixtures.py`、`tests/test_device_oracle_clean_reset.py`、备份文件、`runs/lt12b_replay_v81_positive_v1/`、`runs/lt12b_replay_v81_positive_v2/`；未修改原始契约、历史 Replayer/VC、候选 trace、`contracts/`、`experiments/`、`agentic_replayer/`、`platform/backend/`、`web/`、既有 `runs/lt10_*`/`runs/lt12_oracle_*`。
- 当前设备状态：adb 无在线设备；5554 无监听；无 emulator/qemu 进程；AVD IME 已恢复为 `AdbKeyboard` + `show_ime_with_hard_keyboard=0`。

### 7. 未决项与后续建议

- 本 run 仍使用 **mock 候选**（`mock_candidate=true`，M3 6 events）；真实正例证明该 mock 候选在干净 reset + IME 修复下可由独立 Oracle 判 `TARGET_VIOLATION`，**不代表真实模型候选或所有 reset 布局**。
- OK 按钮的命中仍依赖**录制坐标 + IME 布局**；本次 pre-replay 无法在不增加 UI 动作的情况下直接观测 OK bounds。建议后续（需新授权/结构改动）：1) 在 Replayer/测试夹具中记录动作前/点击时 XML 与命中 widget，显式断言 line37 命中 `android:id/button1`；2) 采用 `android:id/button1`+text=`OK` 语义定位替代裸坐标；3) 将 IME 环境设置/恢复作为回放编排标准步骤并在 manifest 记录（本轮已实现）；4) 对更多 reset/行序布局构造 run-specific 契约（保留旧契约作历史）。
- 原 LT-10 假阳性复评与 LT-12 离线审计结果不变；本次仅新增 LT-12B 真实正例，不回写既有 LT-10/LT-12 结果。

---

## LT-WO-12C — 正式平台回放入口（LocalReplayAdapter CLI 兼容 + 通用候选 + IME/clean-reset/Oracle 收口）

> **授权/范围**：仅 Pixel_9 / emulator-5554；无 `-wipe-data`；**1 次 v8.1 尝试、1 次 reset**；新 run `runs/lt12c_device_replay_v81_v1/`；候选为 M3 mock 6 events；未改冻结 Replayer/VC、源包、原始契约、`platform/backend/`、`web/`、`contracts/`、`experiments/`、`agentic_replayer/`、`lt12b_replay.py` 及既有 LT-10/12/12B runs。

### 1. 正式入口与 CLI 兼容

- `device_replay.py` 现为正式 v8.1 回放入口，已移除“占位 Oracle（固定 NOT_EVALUABLE）”主路径；独立 Oracle 在真实 `replay_after.xml` 上产出 `oracle_status`/`target_reproduced`/`violation_details`。
- **原 `LocalReplayAdapter` 参数原样保留并实测**：`--version 8.1 --execute --run-id ... --package-cache-dir ... --candidate-keep ... --baseline-profile ... --run-dir ...`；真实冒烟即只用这些既有参数（未加新参数）。
- 新增参数均可选：`--oracle-contract`（默认 clean-reset 契约）、`--reference-reset-xml`（默认 LT-10 `reset/after.xml`）、`--ime-mode {gboard-show-ime,none}`、`--desired-ime`、`--attempt-note`；原 `--replayer-path`/`--vc-path` 保留。
- 实际使用的契约 SHA/ID、参考 XML SHA、IME 模式与原始/应用/恢复状态、候选实际哈希/行数/事件与动作数、baseline 稳定哈希与文件 SHA、Replayer/VC 哈希均写入 `request.json`、`manifest.json`、`summary.json`、`preflight.json`。
- baseline 以 **LT-WO-07B 稳定字段哈希**校验（上传包的 `extracted/device_profile.json` 可用；不再要求其文件 SHA 等于某个固定文件哈希）；APK/Replayer/VC/Reset 冻结哈希校验保持。

### 2. 通用候选支持（不再硬编码 6 事件/33–38/`MonkeyStepsCount==18`）

- 从 `--candidate-keep` + 上传包事件动态生成 `candidate.jsonl`（`candidate_preparation.py`）：
  - 规则：keep 非空、事件存在（上传包元数据或源行后缀且该行不属于其他事件）、**保持源行顺序**、事件/源行均无重复、源行来自上传 `steps.log` 且非空/合法 JSON/支持的事件类型；原始行按源顺序逐字节复制。
  - 不再强制事件数/动作数、33–38 行号、冻结 trace 哈希或 `MonkeyStepsCount==18`；实际 `sha256/bytes/line_count/action_count/source_lines` 写入 request/manifest。旧 `CANDIDATE_TRACE_*` 常量仅为旧测试兼容保留，代码不据此校验。
- 已验证：M3 6-event 仍得到完全相同的 `1467 B / SHA 7feb8423…bd9188`；**负向 5-event（33、34、35、36、38，删除 line37 OK 点击）通过候选准备**（5 events / 3 actions / 1256 B / SHA `05ac8e26…d4be8`）；行 1–2（Monkey）与 `MonkeyStepsCount=99` 的合成包也可准备；空 keep、重复事件、乱序、未知事件、越界行、同源行重复等被明确拒绝（`CANDIDATE_*` 错误码，非零退出，不触碰设备）。
- 5-event 等缺 OK 动作的候选不会产生目标结论：回放后弹窗仍开时，独立 Oracle 走 `COMPLETED + PRECONDITION_MISSING`（target null），缺失前置事件映射到候选内 observation 事件；若候选包含并执行了目标动作但命中对象非 OK，则 `EXECUTION_UNRESOLVED + NOT_EVALUABLE`（目标动作在 events 中覆盖为 `UNRESOLVED`，附 audit 证据）。

### 3. IME、clean-reset gate 与 fail-closed

- **IME**（`ime_environment.py`）：profile gate 在 IME 设置前采集；随后记录/设置 Gboard LatinIME + `show_ime_with_hard_keyboard=1`，就绪判定依据 `show_ime` 读回、default IME、enabled IME、`mCurId`；`mSettingsObserver=...{mShowImeWithHardKeyboard=2}` 仅记录、**不再误判**。回放后、停 emulator 前恢复原 default IME 与 `show_ime` 并验证（`ime/after_restore.json`、`ime/ime_environment.json`、request/summary/manifest）。
- **clean-reset**：reference XML 离线预检 → 实际 reset 后 `reset/after.xml` 绑定校验（`alpha/beta/gamma`、row1 `beta`、上下文、几何、长按点、旧名/前缀）→ 再次检查 IME → `pre_replay_gate.json`。任一 gate 失败在 Replayer 启动前中止，仍保证 IME 恢复、emulator 停止与清理；结果 `PRECONDITION_MISSING + NOT_EVALUABLE`（profile 不符为 `DEVICE_MISMATCH + NOT_EVALUABLE`），不产生目标违规。
- **退出/摄入约定**：只要产出 schema 合法且证据可校验的 `replay-result-1.json`，并且 IME 已恢复、设备清理 clean，入口退出 0（含 fail-closed 结果，便于 `LocalReplayAdapter` 摄入；`execution_status/oracle_status` 如实表达失败）。无效候选、缺失输入/冻结哈希不符、reference/contract 预检失败等**设备前**错误退回 2，不产出伪造结果。
- **后端摄入验证**：离线测试模拟 `LocalReplayAdapter` 的 `replay/` 拷贝、`manifest.json→device_manifest.json` / `replayer_stdout.log→replay_stdout.log` 改名、`run_id/evidence` 路径重写与证据哈希复算，再用后端 `replay_validation.validate_replay_result(..., allow_oracle_verdict=True, require_device_profile=True)` 验证——真实冒烟产物与离线正例均 **valid/PASS**；`evidence.device_profile` 指向 baseline、`evidence.request` 指向子请求、`evidence.files` 真实哈希与路径解析全部通过。

### 4. 真机冒烟（唯一一次，2026-12-17）

命令（仅既有 `LocalReplayAdapter` 参数；`run-id` 为授权的 `lt12c_device_replay_v81_v1`）：

```powershell
py -3.9 -B platform\device\device_replay.py --version 8.1 --execute `
  --run-id lt12c_device_replay_v81_v1 `
  --package-cache-dir uploads\pkg_cfde57d5823e9a96 `
  --candidate-keep runs\m3_upload_ui_v1\candidate_keep.json `
  --baseline-profile uploads\pkg_cfde57d5823e9a96\extracted\device_profile.json `
  --run-dir runs\lt12c_device_replay_v81_v1
```

| 阶段 | 结果 |
|---|---|
| 起止 | 19:13:23 → 19:15:55（Asia/Shanghai） |
| 候选 | 6 events / 4 actions / lines 33–38；`sha256=7feb8423…bd9188`；1467 B；`mock_candidate=true` |
| boot / 安装 / profile | boot 40.2 s；AVD=`Pixel_9`；APK/版本 `2.7.50550-alpha-2025-11-17 / 50550` 一致；profile gate `MATCH`（stable live `1b1411be…8402`）；baseline 文件 SHA `405773f6…48e3` |
| IME | before `show_ime=0 / default=AdbKeyboard`；after `show_ime=1 / default/cur=LatinIME`；reset 后 `show_ime=1 / default/cur=LatinIME`（observer 2 仅记录）；restore 后 `show_ime=0 / default/cur=AdbKeyboard`，`restored=true` |
| reset + binding | 1 次 reset rc=0（30.5 s）；rows=`['alpha','beta','gamma']`；binding `valid=true`（target row `beta`，`[42,1255][125,1312]` / container `[42,1255][804,1312]`，context alpha/gamma，long-press `[112,1283.5]`） |
| pre-replay gate | `gate_passed=true`（binding valid + IME ready）；OK bounds 仍只能在弹窗打开后观测（`ok_bounds_precheck.available=false`，无额外 UI 动作） |
| Replayer | v8.1 rc=0，19.31 s，stdout 5049 B / stderr 0 B；4 actions OK、stuck=false |
| `replay_after` | Saved 页 rows `alpha` / `f}&(` / `gamma`；弹窗关闭（无 text_input/secondary_text_input/button1）；旧 `beta` 消失；row1 container `[42,1255][804,1312]`，title `[42,1255][115,1312]`；top=`MainActivity`；截图见 [replay_after.png](runs/lt12c_device_replay_v81_v1/screenshots/replay_after.png) |
| 独立 Oracle | **`TARGET_VIOLATION`**、`target_reproduced=true`、`unresolved_events=[]`；`violation_details[0]`：observed `f}&(`、expected `f}&(<%xW`、step 38、event line-38、pbt-03、code `TITLE_TRUNCATED_PREFIX`、evidence_path `xml/replay_after.xml`；`input 6/actions 4/actual 4`，skipped 仅 33/38 |
| 结果 / schema | [replay-result-1.json](runs/lt12c_device_replay_v81_v1/replay-result-1.json) SHA-256 `61adcb2a…5fae8`（11918 B）；Anaconda+jsonschema **PASS**（53 条证据路径/HASH）；`evidence.device_profile=device_profile_baseline.json`、`evidence.request=request.json`、`evidence.candidate_trace=candidate.jsonl` |
| 旧 Replayer raw | `raw/replayer_result_v81.json`：`bug_reproduced=true`、`verdict_kind="reproduced"`、`ok=4`、旧 VC detail 为 `TRUNCATED on Saved page -> observed 'f}&(' ...`；仅在 manifest 标 `legacy_only=true/oracle_authority=false`，**未用于 Oracle**；result 无 `bug_reproduced` |
| 停机/清理 | `adb emu kill` OK；短暂 `emulator.exe` PID 50460 退出中；复核 adb 无设备、5554 无监听、无 emulator/qemu 进程；`clean=true`、`ime_restored=true` |
| 重试 | **无**；1 次尝试/1 次 reset 成功即停止 |

- 主要证据：[manifest.json](runs/lt12c_device_replay_v81_v1/manifest.json)、[request.json](runs/lt12c_device_replay_v81_v1/request.json)、[summary.json](runs/lt12c_device_replay_v81_v1/summary.json)、[replay_after.xml](runs/lt12c_device_replay_v81_v1/xml/replay_after.xml)、[clean_reset_binding_validation.json](runs/lt12c_device_replay_v81_v1/clean_reset_binding_validation.json)、[pre_replay_gate.json](runs/lt12c_device_replay_v81_v1/pre_replay_gate.json)、[ime_environment.json](runs/lt12c_device_replay_v81_v1/ime/ime_environment.json)、[oracle_result.json](runs/lt12c_device_replay_v81_v1/oracle_result.json)、[cleanup_verification.json](runs/lt12c_device_replay_v81_v1/cleanup_verification.json)。

### 5. 测试与离线验证

- `py -3.9 -B -m unittest discover -s tests -p "test_device_*.py"` → **130 tests OK（skipped=4，均为 3.9 无 jsonschema）**；`Anaconda` → **130 tests OK**。
- 新增 `tests/test_device_replay_lt12c.py` **14 项**：6-event 正例、5-event 负例、通用行号/MonkeyStepsCount 不被硬编码、非法候选（空/重复/乱序/未知/越界/重复行/缺失/坏 JSON）、CLI 兼容、IME 就绪（含 observer=2）/应用/恢复/无变更模式、clean-reset gate 正/负/no-IME、reference 绑定、Oracle 正例/动作不匹配/5-event 缺 OK 动作。
- 新增 `tests/test_device_replay_lt12c_flow.py` **5 项**：离线成功全流程 + 后端摄入校验、clean-reset gate 失败（零 Replayer、清理/IME 恢复、schema PASS）、IME 未就绪（零 reset/零 Replayer、恢复、schema PASS）、无效候选设备前拒绝、**真实 LT-12C 冒烟产物**与后端摄入校验。
- 原 111 项设备测试、LT-12B 13 项 clean-reset 测试、LT-12 20 项 Oracle 测试与 14/14 selftest 均保持通过；原 `contracts/` schema 校验器与后端 `replay_validation` 均 PASS。

### 6. 修改/新增、备份与遗留

- **修改既有文件**：`platform/device/device_replay.py`（LT-10 入口 → LT-12C 正式入口）、`platform/device/README.md`（本节）。备份均在修改前创建：`device_replay.py.bak_lt12c_pre_20261217`（MD5 `b36b81d9376d19d7f2b2067f66556383` / SHA `97f0c640…9892`，84402 B；并保留 `.bak_lt12c_pre_20261217_device_replay` 同内容副本）；`README.md.bak_lt12c_pre_20261217`（MD5 `449ecf7bf909b8ffad0e3661e599dcea` / SHA `d35f1b3e…ab8b`，53449 B；并保留 `.bak_lt12c_pre_20261217_readme` 同内容副本）。
- **新增**：`candidate_preparation.py`、`ime_environment.py`、`replay_gates.py`、`tests/test_device_replay_lt12c.py`、`tests/test_device_replay_lt12c_flow.py`、`runs/lt12c_device_replay_v81_v1/`；未修改既有测试文件、`lt12b_replay.py`、原始契约、冻结 Replayer/VC、候选 trace、`contracts/`、`experiments/`、`agentic_replayer/`、`platform/backend/`、`web/`、既有 LT-10/12/12B runs及 LT-12B 交付哈希清单。
- 当前 README 与 LT-12C 变更文件哈希见 LT-12C 交付哈希清单：`runs/lt12c_device_replay_v81_v1/DELIVERABLE_FILE_HASHES.json`（生成于 README 定稿后；旧 LT-12B 哈希清单保持历史快照）。
- **未决/建议**：1) OK 命中仍依赖录制坐标 + IME 布局，pre-replay 无法无副作用观测 OK bounds；建议后续（需新授权/结构改动）在动作时记录 XML/命中 widget 并用 `android:id/button1`+`OK` 语义定位替代裸坐标；2) 通用候选已支持，但 clean-reset 绑定/Oracle 仍针对 clean reset 布局；不同 reset 布局需 run-specific 契约；3) 5-event 缺 OK 动作会 fail-closed 为 `COMPLETED+PRECONDITION_MISSING`，不会判目标违规；4) 真实冒烟仍是 M3 mock 候选，非真实模型结果；5) 后端服务需启用 `allow_oracle_verdict=True` 才会把 Oracle verdict 作为最终判定（本单未改后端）。

---

## LT-WO-13 — 真机负对照（5-event 候选，删除第 37 行 OK 点击）

> **授权/范围**：仅 Pixel_9 / emulator-5554；无 `-wipe-data`；**最多 1 次尝试 / 1 次 reset**；不调用真实 LLM；沿用同一 package cache、上传包 baseline、clean-reset 契约、v8.1 Replayer/VC；新 run `runs/lt13_device_replay_v81_negative_v1/`；旧 run、契约、Replayer、VC 只读。

### 1. 候选与运行

- 新 keep 文件：[lt13_candidate_keep_5event.json](platform/device/oracle_fixtures/lt13_candidate_keep_5event.json)（M3 keep 删去 `wiki_rename102_v2-line-000037`；mock 标记保留；SHA-256 `4375670570e05221b767960561ba90b0566f540829a7361068e8ebc99f97a19d`，1618 B）。
- 候选准备（正式入口动态生成）：**5 events / 3 actions**，源行 `[33,34,35,36,38]`；`candidate.jsonl` 1256 B，SHA-256 `05ac8e26ab5eaccd2973b4ef3f8fd774d88270e6ece0259d90e092b38f7d4be8`；`mock_candidate=true`。
- 命令使用正式入口既有参数（`--candidate-keep` 指向 5-event keep；`--attempt-note` 记录 LT-WO-13）：
  `device_replay.py --version 8.1 --execute --run-id lt13_device_replay_v81_negative_v1 --package-cache-dir uploads\pkg_cfde57d5823e9a96 --candidate-keep platform\device\oracle_fixtures\lt13_candidate_keep_5event.json --baseline-profile uploads\pkg_cfde57d5823e9a96\extracted\device_profile.json --run-dir runs\lt13_device_replay_v81_negative_v1 --attempt-note "LT-WO-13 negative control..."`。
- 实际执行（19:57:32 → 20:00:06，Asia/Shanghai）：boot 42.2 s；安装/版本一致；profile `MATCH`；IME before `0/AdbKeyboard` → after `1/LatinIME`；**1 次 reset** rc=0（31.3 s，rows=`alpha/beta/gamma`）；binding `valid=true`；pre-replay gate `gate_passed=true`（reset 后 observer=2 仅记录）；Replayer v8.1 rc=0（14.6 s；3 actions OK、stuck=false）；**无重试/无第 2 次尝试**。

### 2. 验收结果（全部满足预期）

| 项目 | 结果 |
|---|---|
| `execution_status` | **`COMPLETED`** |
| `oracle_status` | **`PRECONDITION_MISSING`** |
| `target_reproduced` | **`null`** |
| `violation_details` | **`[]`**（空） |
| `unresolved_events` / `skipped_events` | `[]` / 2（仅 33、38 `PBT_BOUNDARY_ONLY`） |
| 计数 | input 5 events / 3 actions；actual 3；`actual_action_count=3` |
| `target_action_present_in_candidate` | **`false`**（manifest、request、summary、raw oracle、precondition reason 均记录） |
| `precondition_missing_events` | 1 项，`event_id=wiki_rename102_v2-line-000038`；`reason.code=TARGET_ACTION_NOT_IN_CANDIDATE`、`missing_target_action_event_id=wiki_rename102_v2-line-000037`、`target_action_present_in_candidate=false`、`dialog_open=true`、`binding_status=RENAME_DIALOG_OPEN`、`evidence_path=xml/replay_after.xml` |
| 回放后弹窗 | **仍打开**：`text_input` 值 `f}&(<%xW`、Description 空、Cancel/OK 均在；`saved_page_visible=false`、`item_title_count=0`；`target_binding.status=RENAME_DIALOG_OPEN` |
| 第 37 行 OK 命中评估 | 记录坐标 `(842,1060)` 在观测 OK bounds `[758,997][926,1123]` 内（`hit_matches_expected_target=true`），但候选**未执行**该点击，弹窗保持打开；不产生动作未解决/目标违规 |
| Saved 页行 | 重置后 `reset/after.xml` 行=`alpha / beta / gamma`；回放后弹窗为模态窗口，`replay_after.xml`（accessibility tree）仅暴露弹窗（rows=[]）；[replay_after.png](runs/lt13_device_replay_v81_negative_v1/screenshots/replay_after.png) 中弹窗背后可见被压暗的 Saved 页 `alpha`/`beta`（`gamma` 被键盘/弹窗遮挡）；因无 OK 确认动作，列表未提交，底层行保持 `alpha/beta/gamma`（manifest/request/summary `saved_page_state.expected_underlying_rows=['alpha','beta','gamma']`） |
| 旧 Replayer raw | `bug_reproduced=false`、`verdict_kind="not_reproduced"`、`ok=3`、`total_events=5`；仅作 legacy raw（`legacy_only=true`、`oracle_authority=false`）；独立 Oracle 判定为 **PRECONDITION_MISSING**，不是旧 NOT_REPRODUCED |
| 硬性失败条件审计 | **未出现** `TARGET_VIOLATION`、`target_reproduced=true`、`NOT_REPRODUCED`、`EXECUTION_UNRESOLVED`、`NOT_EVALUABLE`；未触发暂停条件；按预期通过 |
| `replay-result-1.json` | [结果文件](runs/lt13_device_replay_v81_negative_v1/replay-result-1.json) SHA-256 `3985dcab10fe73c84b6ceab6e2b0ba860f1320799063eba62d33481dd2206c53`（12061 B）；`evidence.device_profile=device_profile_baseline.json`、`evidence.request=request.json`、`evidence.candidate_trace=candidate.jsonl` |
| schema | Anaconda + jsonschema **PASS**：schema_valid=true、evidence_paths_valid=true、53 条证据路径；[schema_validation.json](runs/lt13_device_replay_v81_negative_v1/replay-result-1.schema_validation.json) |
| 退出码 | **0**（schema 合法 + IME 恢复 + 清理 clean；结果语义为 `COMPLETED + PRECONDITION_MISSING`） |
| IME/清理 | 恢复 `show=0 / default/cur=AdbKeyboard`，`restored=true`；`adb emu kill` OK；复核 adb 无设备、5554 无监听、无 emulator/qemu 进程；`clean=true`、`ime_restored=true` |
| 后端摄入 | 模拟 `LocalReplayAdapter` `replay/` 拷贝/路径与哈希重写后，后端 `replay_validation`（`allow_oracle_verdict=True`）校验 **valid/PASS**；真实 run 产物测试通过 |

主要证据：[manifest.json](runs/lt13_device_replay_v81_negative_v1/manifest.json)、[request.json](runs/lt13_device_replay_v81_negative_v1/request.json)、[summary.json](runs/lt13_device_replay_v81_negative_v1/summary.json)、[oracle_result.json](runs/lt13_device_replay_v81_negative_v1/oracle_result.json)、[replay_after.xml](runs/lt13_device_replay_v81_negative_v1/xml/replay_after.xml)、[replay_after.png](runs/lt13_device_replay_v81_negative_v1/screenshots/replay_after.png)、[reset/after.xml](runs/lt13_device_replay_v81_negative_v1/reset/after.xml)、[clean_reset_binding_validation.json](runs/lt13_device_replay_v81_negative_v1/clean_reset_binding_validation.json)、[pre_replay_gate.json](runs/lt13_device_replay_v81_negative_v1/pre_replay_gate.json)、[ime_environment.json](runs/lt13_device_replay_v81_negative_v1/ime/ime_environment.json)、[cleanup_verification.json](runs/lt13_device_replay_v81_negative_v1/cleanup_verification.json)、[replayer_result_v81.json](runs/lt13_device_replay_v81_negative_v1/raw/replayer_result_v81.json)。

### 3. 为负对照做的正式入口收口（改动前已备份）

- 5-event 候选缺目标确认动作时，独立 Oracle 观测到弹窗仍打开并返回 `PRECONDITION_MISSING`；为避免把“候选故意省略 OK 点击”误表达为 UI precondition finding / 目标违规，`replay_gates.resolve_oracle_selection` 对“候选缺目标动作且 Oracle 原始为 PRE”采用 fail-closed 规范化：
  - `oracle_status=PRECONDITION_MISSING`、`target_reproduced=null`、**`violation_details=[]`**；
  - 保留原始 Oracle 的 `post_state_observation`/`target_binding`/证据、记录 `candidate_policy`（`violation_details_suppressed=true`、原 finding 计数等）；
  - 在 `precondition_missing_events` 写入 `TARGET_ACTION_NOT_IN_CANDIDATE` 与 `target_action_present_in_candidate=false`；
  - 该策略只作用于“缺目标动作 + Oracle PRE”；若出现 `TARGET_VIOLATION`/`NOT_REPRODUCED`/`EXECUTION_UNRESOLVED`/`NOT_EVALUABLE` 不会被掩盖（仍按硬性失败条件审计/暂停）。
- `device_replay.py` 增加 `target_action_present_in_candidate`、`saved_page_state`（reset-after rows / replay-after XML rows / dialog_open / screenshot / 说明）、`precondition_missing_events` 写入 request/manifest/summary；manifest/request/summary 均明确记录候选缺目标动作与 Saved 页行证据。
- 修改前备份（`.bak_lt13_pre_20261217`）：
  - `replay_gates.py`：MD5 `098120d8c44f3a8d339bb27bd168f285` / SHA `26d56037…0cf91`
  - `device_replay.py`：MD5 `7a3d86f1ae42949aa9ac437627d98b6e` / SHA `e5951f7a…eee0b`
  - `README.md`：MD5 `8989b497deb58baa9eeee39e08c13f31` / SHA `f7451889…11661`
  - `tests/test_device_replay_lt12c.py`：MD5 `ea2e6e87274c7452edc96680538a6988` / SHA `75f38568…89d1`
  - `tests/test_device_replay_lt12c_flow.py`：MD5 `909f70f76f72eb150ee93235c9ae28ac` / SHA `ee967f0f…33ed`
- **LT-12C 正例 run 与旧 run 均未修改**；LT-12C 交付哈希清单作为历史快照保留（其中记录的 `device_replay.py`/`replay_gates.py`/测试哈希已被 LT-13 改动超越；当前哈希以 LT-13 清单为准）。LT-10/12/12B/12C 结果、原始契约、clean-reset 契约、Replayer、VC 均只读未改。

### 4. 测试与交付清单

- `py -3.9 -B -m unittest discover -s tests -p "test_device_*.py"` → **132 tests OK（skipped=4，均为 3.9 无 jsonschema）**；`Anaconda` → **132 tests OK**。
- `tests/test_device_replay_lt12c.py` 14 项（其中 5-event 负例断言更新为：空 `violation_details`、`TARGET_ACTION_NOT_IN_CANDIDATE`、`target_action_present_in_candidate=false`）；`tests/test_device_replay_lt12c_flow.py` 7 项（新增 5-event 离线负对照流程 + 真实 LT-13 负对照产物与后端摄入）。
- 完整交付哈希清单：[DELIVERABLE_FILE_HASHES.json](runs/lt13_device_replay_v81_negative_v1/DELIVERABLE_FILE_HASHES.json)；当前 README 哈希与 LT-13 变更文件哈希见该清单（LT-12C 哈希清单保持历史快照）。
- **未决/说明**：弹窗打开时 accessibility XML 不包含底层 Saved 页行；`alpha/beta/gamma` 以 reset-after XML + 截图背景 + 未执行 OK 动作证据确认。若需在 replay_after XML 中直接看到行，需关闭弹窗（额外 UI 动作，本单禁止）或后续采用窗口级 dump/动作时语义定位。

## LT-WO-15E — LT-13 设备 B 段：任务标签参数化 + 候选缺目标动作归一化收紧（2026-12-18，离线；不跑真机）

> 完整验证记录/对照/测试见 `web/docs/verify/verification.md` 的 LT-WO-15E 章节；独立哈希清单见 `web/docs/verify/lt15e_file_hashes.json`；改前备份记录见 `web/docs/verify/lt15e_backup_record.json`。

### 1. 任务标签参数化（兼容 `LocalReplayAdapter` 既有 CLI）

- 改动文件：
  - `device_replay.py`：`TASK = "LT-WO-12C"` → `DEFAULT_TASK = "LLM-TR"`（`TASK` 保留为兼容别名）；`FORMAL_ENTRY_VERSION = "llm-tr-formal-device-replay-1"`；新增可选 `--task`（默认 `None` → 中性 `LLM-TR`）；request / manifest / summary / preflight 的 `task` 均取有效 task；authorization、`versions.replayer_version`、日志、无 `--execute` 提示改为中性或动态 task，不再写入 `LT-WO-12C`/`LT-WO-12B`。
  - `clean_reset_binding.py`：`DEFAULT_TASK = "LLM-TR"`；`validate_clean_reset_binding(..., task=None)` / `validate_clean_reset_contract_file(..., task=None)`；报告 `"task"` 取参数/中性默认；CLI 新增可选 `--task`；docstring/note 去除过期工单号。
  - `candidate_preparation.py` / `ime_environment.py` / `replay_gates.py`：清理过期的 `LT-WO-12C`/`LT-WO-12B` 任务字样（不含行为变更；`replay_gates` 行为变更见 §2）。
- 传播一致性：`device_replay` 将有效 task 传给 clean-reset precheck 与 binding validation；新 run 的 `request.json`、`manifest.json`、`summary.json`（含 `clean_reset_binding.task`、`clean_reset_contract_precheck.task`）、`clean_reset_binding_validation.json`、`preflight.json` 四处任务标签一致。默认 `LLM-TR`；显式 `--task LT-WO-15E` 原样传播。
- 兼容性：`LocalReplayAdapter` 既有参数名/顺序/语义未变；`--task` 为可选新增参数；无 `--task` 的旧 CLI 与 `clean_reset_binding.py` 旧 CLI 均通过测试。历史 run 不改写；A/C 历史标签仍是旧 `LT-WO-12C`/`LT-WO-12B`（见 verification 记录）。

### 2. `replay_gates.py` 候选缺目标动作归一化分支收紧

- 旧策略：`not target_action_present` + raw `oracle_status == "PRECONDITION_MISSING"` 即归一化为 `COMPLETED + PRECONDITION_MISSING + target=null + violation_details=[] + TARGET_ACTION_NOT_IN_CANDIDATE`。
- 新策略（LT-WO-15E）：还必须同时满足 **`binding.dialog_open is True`** 且 **`binding.status == "RENAME_DIALOG_OPEN"`**。命中时：
  - `oracle_status=PRECONDITION_MISSING`、`target_reproduced=null`、`violation_details=[]`、`TARGET_ACTION_NOT_IN_CANDIDATE`（真实 LT-13 负对照判定不变）；
  - `candidate_policy` 保留 `original_finding_count_suppressed`，并新增 `suppressed_original_findings`（别名 `original_finding_summaries`）：每条被抑制 finding 的 `code`、`step`、`event_id`、`pbt_id`、`observed`、`expected`、`evidence_path`、`context` 等摘要；同时记录 `dialog_open=true`、`binding_status="RENAME_DIALOG_OPEN"`、`binding_codes`、`reason`。
- 未命中（`dialog_open=False`、`status != "RENAME_DIALOG_OPEN"`、或 raw 非 PRE / 目标动作存在）时：**不归一化**，不合成 `TARGET_ACTION_NOT_IN_CANDIDATE`，不清空/不覆盖原始 `violation_details`；原始 binding、findings 与 precondition 事件保留，并在 notes（含 raw notes）记录“normalization NOT applied”。
- 真实 LT-13 只读输入（`runs/lt13_device_replay_v81_negative_v1/xml/replay_after.xml`；binding `RENAME_DIALOG_OPEN` + `dialog_open=true`）回归结果：`COMPLETED + PRECONDITION_MISSING + target=null + violation_details=[] + TARGET_ACTION_NOT_IN_CANDIDATE`，`candidate_policy.suppressed_original_findings[0]` 为 `RENAME_DIALOG_OPEN`（step 37 / event `…000037` / pbt-03 / observed / expected / evidence_path）。
- 负例回归：
  - LT-10 `ACTION_TARGET_MISMATCH`（dialog_open=true，非 RENAME）+ 缺目标动作 + raw PRE → 不归一化；原始 findings（`ACTION_TARGET_MISMATCH` 等）保留；
  - `dialog_open=false`（即使 status=`RENAME_DIALOG_OPEN`）+ 缺目标动作 + raw PRE → 不归一化；原始 finding 保留；
  - `dialog_open=true` + status≠`RENAME_DIALOG_OPEN` + 缺目标动作 + raw PRE → 不归一化；原始 finding 保留。
- 历史 LT-13 run 产物保持原样（旧 `candidate_policy` 仅计数是历史快照；新摘要字段仅影响以后的新 run）；未重跑设备、未重写历史 run。

### 3. 备份、测试与交付

- 改前备份（`*.bak_lt15e_pre_20261218_*`，全部 pre MD5/SHA-256 见 `web/docs/verify/lt15e_backup_record.json`）：
  - `device_replay.py`（pre `3628bae6…7b62bbd7`）、`clean_reset_binding.py`（pre `27526dae…5cbd6474`）、`replay_gates.py`（pre `926c7b14…b62bbd7`）、`candidate_preparation.py`、`ime_environment.py`、`README.md`、`tests/test_device_replay_lt12c.py`、`tests/test_device_replay_lt12c_flow.py`。
- 测试：
  - `py -3.9 -B -m unittest discover -s tests -p "test_device_*.py"` → **136 tests OK（skipped=4，3.9 无 jsonschema）**；
  - Anaconda 同命令 → **136 tests OK**；
  - 相关后端：回放 5 套件 **103 tests OK**；完整 `test_platform_*.py` **177 tests OK**（3.9）；
  - 新增/更新：`tests/test_device_replay_lt12c.py`（14 → 18 项，含真实 LT-13 正例、2 个非归一负例、2 个任务/CLI 测试）；`tests/test_device_replay_lt12c_flow.py`（7 项，5-event 负对照改用真实 LT-13 XML 并验证 `--task` 传播/无旧标签/摘要字段）。
- 边界：**未启动 AVD / 设备 / Replayer / 真实 LLM**；未修改 `platform/backend/`、`contracts/`、`uploads/` 或任何历史 run；未修改冻结 Replayer/VC；A/C 历史 run 由旧 device hash 生成，本补丁只影响未来 run。
- 当前哈希：`device_replay.py` → `d2de4c1c…c48e62`；`clean_reset_binding.py` → `5adeeb0a…aa19e3`；`replay_gates.py` → `92e2c3e9…7f04f0d`；`tests/test_device_replay_lt12c.py` → `86757ead…abaa7a`；`tests/test_device_replay_lt12c_flow.py` → `b7e4d9bd…079f04`；本 README 与完整清单终值见 `web/docs/verify/lt15e_file_hashes.json` 与 LT-15E 回执。
