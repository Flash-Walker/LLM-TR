# LT-20 5556 适配与真机冒烟回执

日期：2026-12-22
目标：仅使用本地 `Pixel_9_b / emulator-5556`；不触碰 `Pixel_9 / emulator-5554`，不启动云设备；未改源包、历史 runs、冻结 Replayer/VC、旧 5554 Oracle 契约。

## 1. 适配内容

- 新增 `platform/device/device_targets.py`：注册 `pixel9`（旧 5554 默认）与 `pixel9_b`（5556），支持 `LLM_TR_DEVICE_TARGET` 和按 `--baseline-profile` 自动识别目标。
- 新增 `platform/device/profiles/wiki_rename_tutorial_r1_v1_device_profile_v1.json`：5556 稳定字段基线，SHA-256 `4fdfdbd83dcfb8f78e6e8b2b75de8b96ee395f93e58178dac4257dc238b37eb0`。
- 新增 `platform/device/oracle_inputs/wiki_rename_tutorial_r1_v1_clean_reset.json` 与 `wiki_rename_tutorial_r1_v1_reset_after_reference.xml`：教程包 clean-reset Oracle 契约（clean reset 后绑定 row0=alpha，expected `:xXL<2+-`；契约 notes 已记录该映射不是原录制 beta 目标）。
- 修改设备层：`device_common.py`、`device_lifecycle.py`、`device_replay.py`、`clean_reset_binding.py`、`independent_oracle.py`，实现 5556 串口/端口/进程隔离、目标 profile/契约/复位脚本发现、context_rows offset 与 pbt 标签动态化。
- 修复后端跨目标 profile 哈希兼容：`platform/backend/local_replay_adapter.py`、`platform/backend/replay_validation.py`。上传包冻结的全量 `profile_hash`（含 `captured_at/notes`，教程包为 `6b691b9b…`）仅在“baseline 存储值==冻结值且全量重算==冻结值”时作为该 baseline 稳定字段哈希 `4fdfdbd8…` 的别名接受；稳定字段任何变化仍 fail-closed。修复 `device_replay.py` 的 `evaluate_profile_gate`，兼容同一 baseline 的全量 profile_hash，同时保持稳定字段和哈希完整性校验。
- 新增测试/观察相关备份清单：`platform/device/_backups/lt20_5556_backup_manifest.json`、`lt20b_backend_profile_alias_backup_manifest.json`、`lt20c_profile_gate_backup_manifest.json`。

## 2. 回归测试

- `test_device_lifecycle + test_device_reset + test_device_profile_compare + test_device_oracle_clean_reset + test_device_replayer + test_device_replay_lt12c_flow`：77 tests OK（2 skipped，均为按设计跳过）。
- `test_platform_local_replay_adapter + test_platform_replay_jobs + test_platform_lt11c`：55 tests OK。
- 旧版 `lt19_real_fullflow_v1` 结果用修改后的校验器只读复核：`valid=true`、`errors=[]`、`warnings=[]`。

## 3. 5556 真机冒烟

- 失败诊断运行 `runs/lt20_real_5556_v1`（保留）：进入 launch/boot/install 后，在 profile gate 报 `DEVICE_MISMATCH`；根因是 baseline 全量 `profile_hash=6b691b9b…` 与稳定字段哈希 `4fdfdbd8…` 的别名比较遗漏。设备已清理，未执行 reset/replay。
- 成功运行：`lt20_real_5556_v2`（教程包 `pkg_12f64c62f6454fc5`，trace `wiki_rename_tutorial_r1_v1`，child `lt20_real_5556_v2__device`）。
  - 终态：`COMPLETED + TARGET_VIOLATION`，`target_reproduced=true`
  - 校验：7/7 checks PASS（schema / identity / execution_oracle_target / evidence / request_binding / hashes / counts），`valid=true`，`errors=[]`
  - 证据：`replay/` 下 52 个 evidence 文件通过检查；根 `replay-result-1.json` SHA-256 `79322bd40a3298045cf7dd633693b2f9098ccbd09bab976ab761758452345810`
  - Oracle：pbt-02 step 19，expected `:xXL<2+-`，observed `:xXL`，`TITLE_TRUNCATED_PREFIX`，证据 `replay/xml/replay_after.xml`
  - 清理：`clean=true`、`ime_restored=true`、`adb_serials=[]`、`target_port_in_use=false`、`port_5554_in_use=false`；5556 模拟器进程已退出；ADB 为空、5554/5556 均无监听
  - 平台记录警告：`REPLAY_DEVICE_PROFILE_FROZEN_RAW_HASH_ALIASED`、`REPLAY_DEVICE_PROFILE_OWN_HASH_IGNORED`（均为全量哈希/活动元数据说明，不阻塞验证）
- 连续重复性复核：`lt20_real_5556_v3`（紧接 v2 在同一 `Pixel_9_b / emulator-5556` 再跑一次，未清 AVD 数据、未改包）同样达到 `COMPLETED + TARGET_VIOLATION`、`target_reproduced=true`、7/7 checks PASS；Oracle 同样报 pbt-02 step 19、expected `:xXL<2+-`、observed `:xXL`；`clean=true`、`ime_restored=true`、ADB 空、5556 已释放、5554 未占用。证明同一设备可串行反复试验。

## 4. 已知边界

- 本次真机冒烟只覆盖 `wiki_rename_tutorial_r1_v1` 包；`wiki_rename_alt_b_seed102_v1` 尚无 5556 专用 clean-reset Oracle 契约，未做真机回放。
- 教程包 clean-reset 重放绑定的是 reset 后的 row0=alpha（见契约 notes）；不是声称原录制中被重命名的是 alpha。
- `lt20_real_5556_v1` 为失败诊断保留目录，不是成功验收结果；验收以 `lt20_real_5556_v2` 为准。
- 后端进程 PID `136676` 运行于 `http://127.0.0.1:8000/`，使用 `--replay-adapter local-device --allow-real-device --allow-oracle-verdict`。