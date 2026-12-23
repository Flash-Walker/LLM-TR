# D10-4 真机 Profile 不匹配负例回执（v1）

- 日期：2026-12-18（Asia/Shanghai）
- 运行 ID：`lt18d_device_profile_mismatch_v1`
- 运行目录：`runs/lt18d_device_profile_mismatch_v1/`
- 目的：补齐 D10-4 的真机 `DEVICE_MISMATCH` 负例落盘证据，不改已锁定代码、契约、历史 run 或 `web/dist/`。
- 设备：`Pixel_9` / `emulator-5554`；未使用 `-wipe-data`；未调用真实模型；Replayer 未执行。

## 1. 结论

**通过（负例命中）：真机 profile 不匹配在 reset 与 Replayer 之前被正式入口拦截。**

| 项目 | 结果 |
|---|---|
| 正式入口 | `platform/device/device_replay.py --version 8.1 --execute` |
| 结果文件 | `replay-result-1.json`（7,141 B，SHA-256 `11781941ee4b97c49f9f1eda96ae5295e64127436c32ec338ce9dd3c72d6f8c5`） |
| `execution_status` | `DEVICE_MISMATCH` |
| `oracle_status` | `NOT_EVALUABLE` |
| `target_reproduced` | `null` |
| `actual_action_count` | `0`（输入 6 事件 / 4 动作，全部未执行；6 条 skipped 原因含 `DEVICE_MISMATCH`） |
| Profile 差异 | 仅 1 个字段：`font_scale` expected `1.0`，actual `1.15`（其余 19 个稳定字段一致） |
| Reset / Replayer | 未执行；`replay/` 目录不存在，`clean_reset_binding_validation.json` 不存在；`replayer_stdout.log` 为 `replayer was not executed in this attempt` |
| 结果契约校验 | `replay-result-1.schema_validation.json`：`schema_valid=true`、`evidence_paths_valid=true`、`evidence_paths_checked=27`、`result=PASS` |
| 自动清理 | `summary.cleanup.clean=true`；`adb_serials=[]`；`port_5554_in_use=false`；残留 qemu 进程 0 |

## 2. 负例构造与执行过程（透明记录）

1. 手动启动 `Pixel_9`（与冻结启动参数一致：`-avd Pixel_9 -port 5554 -no-window -no-audio -no-snapshot -no-boot-anim -gpu swiftshader_indirect`），用 `device_profile.py` 采集修改前 profile，和冻结基线比较为 `MATCH`（0 差异，`font_scale=1.0`）。
2. 在运行中的 Pixel_9 上执行 `settings put system font_scale 1.15`，读回 `1.15`；再次采集确认与基线仅差 `font_scale`；随后 `adb emu kill` 关机并确认 5554 端口释放。
3. 调用正式入口 `device_replay.py --version 8.1 --execute`，参数中的基线 profile 与上传包保持原始冻结文件（`device_profile_baseline.json` 文件 SHA-256 `405773f6eb77f55a7a181c1d018a04d694ec2080098d499b2b82b9344df048e3`），候选使用 `runs/graph_smoke_v1/candidate_keep.json`（6 事件、4 动作；仅用于通过候选校验，未执行）。正式入口自行启动 `Pixel_9`（40.1 s 完成启动），安装上传包内 APK（版本校验 `2.7.50550-alpha-2025-11-17` / VC `50550` 匹配），随后在 `profile` 阶段读入 live profile（`font_scale=1.15`），立即 fail-closed。
4. 附加元信息：`profile_comparison.json`（2,288 B，SHA-256 `1d02d384cfef8b0744d5269324fa2f20072de30e269168984adb9f83479433e3`）记录 `action=DEVICE_MISMATCH_STOP`；live profile `device_profile.json`（1,147 B，SHA-256 `1baa6587ee81374ebb23da461b9ec28e69ce2817247ff7f16541c8b73290b268`）的稳定字段哈希为 `bddf04f29ff5c45224514cae9ac46e7e2f6285992c78097885b709aee1589e5f`，基线稳定字段哈希为 `1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402`。

## 3. 设备恢复复核

- 负例运行结束后重新启动 `Pixel_9`，读回临时设置仍为 `1.15`；执行 `settings put system font_scale 1.0` 并读回 `1.0`，随后关机。
- 再次冷启动 `Pixel_9` 确认持久化为 `font_scale=1.0`；因负例结束后 `pm path org.wikipedia.alpha` 返回 1，按同一上传包重新安装同一 APK（`org.wikipedia.alpha-2.12.0-vc149.apk`，安装成功），用 `device_profile.py` 重新采集 profile，`profile_compare.py compare` 返回 **`MATCH`、`diff_count=0`**；随后正常关机。
- 最终检查：`adb devices` 无设备、5554 端口无监听、无 `emulator`/`qemu` 残留进程。全程未使用 `-wipe-data`。

## 4. 证据文件哈希

| 文件（相对运行目录） | 字节 | SHA-256 |
|---|---:|---|
| `replay-result-1.json` | 7,141 | `11781941ee4b97c49f9f1eda96ae5295e64127436c32ec338ce9dd3c72d6f8c5` |
| `replay-result-1.schema_validation.json` | 589 | `f02dec3c4082f2baa80caf80a9b6bdbcc073bb706a9090b3edffb79fd9c332e7` |
| `profile_comparison.json` | 2,288 | `1d02d384cfef8b0744d5269324fa2f20072de30e269168984adb9f83479433e3` |
| `device_profile.json` | 1,147 | `1baa6587ee81374ebb23da461b9ec28e69ce2817247ff7f16541c8b73290b268` |
| `device_profile_baseline.json` | 872 | `405773f6eb77f55a7a181c1d018a04d694ec2080098d499b2b82b9344df048e3` |
| `summary.json` | 23,989 | `a4d9c6513b0c56532d8c55b299ff9b58e31e6a60f49329ada718af296212f3d3` |
| `manifest.json` | 27,086 | `77ba000a5e16f8ac92d89bd715237f3da1ee3ccfe3bee9d822e5a9345fa36231` |

运行目录共 54 个文件、2,772,366 B；全部文件哈希纳入 `docs/LLM-TR_10日最终冻结清单_v2.json`。

## 5. 对 D10-4 的影响

- D10-4 由“部分满足”更新为 **满足**：不仅单测覆盖 `DEVICE_MISMATCH`，且已有一例真实 `Pixel_9` 设备上的 profile 不匹配负例落盘，且 fail-closed 发生在 reset/Replayer 之前。
- 该负例走 `device_replay.py` 正式设备入口，和 LT-13 一样不由根 API ingest；它不改变 A/C 正例、LT-13 负对照与 LT-16B 模型结果。