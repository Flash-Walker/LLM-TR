# D1 设备侦察报告 v1（LT-WO-03）

- **工单**：LT-WO-03（设备侦察）＋配套 LT-WO-04（H5 脚手架）
- **工兵**：乙
- **工单周期**：D1（2026-12-18）；实际侦察日期：2026-12-17（Asia/Shanghai）
- **侦察边界**：只读检查。**未启动/停止 AVD，未安装 APK，未执行 reset，未清除设备数据，未调用模型，未修改 K2R、`Replayer_Mode1.py`、`experiments/`、`agentic_replayer/`。**
- **对齐契约**：`contracts/device-profile-1.schema.json`、`contracts/replay-result-1.schema.json`、`contracts/README.md`（D1 已冻结）
- **配套文档**：`docs/sample_readiness_v1.md`（甲，LT-WO-02）；`web/README.md`（LT-WO-04 启动说明）

> 口径说明：本报告区分“本机实测”“对源文件/历史证据的只读核对”“待设备实测”。历史 70 事件 Mode1 证据只作历史参考，**不是新回放结果**；D1 没有产生任何新的设备回放或 Oracle 结论。

---

## 0. 结论先行（验收问题逐项回答）

| 验收问题 | 结论 |
|---|---|
| **用哪台 AVD** | **`Pixel_9`**（`E:\Emulator\Pixel_9.avd`，API 36，`google_apis_playstore` x86_64，1080×2424 @420dpi，8192 MB）。名字、分辨率、API/镜像线均与 manifest 和历史 `device_config.json` 对得上；其他 AVD 不因“同样 2424”而可静默替换。 |
| **怎么启动** | 计划用 `emulator -avd Pixel_9 -port 5554 -no-window -no-audio -no-snapshot -no-boot-anim -gpu swiftshader_indirect`。其中 `-port 5554` 对应 manifest 的 `emulator-5554`，`-no-window` 对应历史备注。**D1 未执行**（工单禁止启动设备），参数是否全部可用待 LT-07 实测。 |
| **怎么装 APK** | 包内 APK 是 **testOnly + debuggable**，安装命令需带 `-t`：`adb -s emulator-5554 install -r -d -t "...\app\org.wikipedia.alpha-2.12.0-vc149.apk"`。APK 实际版本是 **2.7.50550-alpha-2025-11-17 / vc50550**，不是 manifest 所写的 2.12.0/149。**D1 未执行安装**（无在线设备，且禁止安装）。 |
| **怎么 reset** | 包内 `restart/RestartWiki_rename.py` 的 `PRESET` 硬编码为包外旧路径（L26）。LT-07 适配器应**不修改历史脚本**，在加载模块后覆盖 `PRESET` 为包内 `restart/preset_3lists.db`、覆盖 `SERIAL`/`ADB` 后调用 `main()`，并先校验 preset SHA-256。**D1 未执行 reset**；历史流水线曾成功 7 次。 |
| **怎么读 profile** | 按已冻结的 `device-profile-1` 采集：`getprop`（manufacturer/model/build_fingerprint/android_release/sdk_int/abi/locale/timezone）＋`wm size`（width/height）＋`wm density`（density）＋`settings get system font_scale`，加上 AVD 元数据（`avd_name`、`image_id`）和 `profile_hash`。D1 **没有**生成 `device_profile.json` 实例（无在线设备可采）。 |
| **哪里阻塞** | ① 当前无在线设备（`adb devices -l` 为空），D1 又禁止启动 → 一切设备实测阻塞；② **manifest 的 app version 与 APK/录制时 device_config 冲突**（2.12.0/149 vs 2.7.50550/50550）；③ 历史 reduction log 的 `[ENV] app=2.12.0/149` 与录制时 device_config 也不一致；④ `device_profile.json` 无实例；⑤ Replayer 主版本（8.1 / 9.0）尚未通过新回放验证；⑥ 系统 `python` 是 Microsoft Store 占位，需显式指定带 `uiautomator2` 的 Python 3.9。 |

### 0.1 两个必须先上报的元数据冲突

1. **APK/manifest 版本冲突（重要）**
   - `manifest.json` L12-L13 写 `app_version_name=2.12.0`、`app_version_code=149`，APK 文件名也是 `org.wikipedia.alpha-2.12.0-vc149.apk`。
   - 但 `aapt`、`aapt2`、`apkanalyzer` 三个工具都读出该 APK 实际为 **`2.7.50550-alpha-2025-11-17` / versionCode `50550`**。
   - 录制当时落盘的 `D:\KEA\v1.0.3\Kea2\output\res_2026100814_5929232512\device_config.json`（2026-10-08T14:59:39）记录的是 `version_name=2.7.50550-alpha-2025-11-17`、`version_code=50550`、`apk_md5=9eaa8295aa2a963770f58213c2930102`、`wm_size=1080x2424`、`wm_density=420`、`model=sdk_gphone64_x86_64`、`api_level=36`。
   - 包内 APK 的 MD5 正是 `9eaa8295aa2a963770f58213c2930102`，因此 **APK 字节与录制时安装包一致，是录制基线；manifest 的 target 版本字段写错了**（与 Markor 的 2.12.0/149 同值，疑似串填，需要指挥/甲确认）。
   - 历史流水线日志 `evidence/reduce_rename102v2.log` L14 的 `[ENV] app=2.12.0/149 sig=1dcabb6a593f00b7` 也与录制时 `device_config.json`（sig raw `1f06db4b`，signature hash `d7ab3241c02b42c6`）不一致；该行不能再被当作本样本的环境事实。
   - **建议以 `device_config.json` + APK 实际值作为本样本 app 基线：`org.wikipedia.alpha` / 2.7.50550-alpha-2025-11-17 / vc50550。** 在裁决前，设备 profile 的 app 版本比对不要直接采用 manifest 的 2.12.0/149，否则会误报 `DEVICE_MISMATCH`。

2. **历史 ENV 行与录制时设备快照冲突**：同上。报告/平台引用历史证据时，必须同时标注这一冲突；不得把 2.12.0/149 写进新 `device_profile` 或新回放结果。

---

## 1. 本机 AVD 与启动参数

### 1.1 本机工具链核查（实测）

| 项 | 实测值 |
|---|---|
| 仿真器 | `D:\AndroidStudio\sdk\emulator\emulator.exe`，Android emulator 36.1.9.0 |
| ADB | `D:\AndroidStudio\sdk\platform-tools\adb.exe`，1.0.41 / 36.0.0 |
| `ANDROID_HOME` | `D:\AndroidStudio\sdk` |
| `emulator -list-avds` | 10 个 AVD，见下表；含 `Pixel_9` |
| `adb devices -l` | **空列表**（当前无在线设备） |
| 运行中的 emulator/qemu 进程 | 未发现 |
| AVD 配置目录 | `C:\Users\Lenovo\.android\avd`；`Pixel_9` 的 `.ini` 指向 `E:\Emulator\Pixel_9.avd` |

`emulator -list-avds` 实测输出（顺序原样）：

```text
Pixel_9
Pixel_9_api33
Pixel_9_api33_ds
Pixel_9_api36
Pixel_9_b
Pixel_9_c
Pixel_9_d
Pixel_9_e
kea2199_api33
kea993-api36-2424
```

### 1.2 全部 AVD 的配置（从各 `config.ini` 读取）

| AVD | 设备模板 | API / 系统镜像 | 分辨率 / density | RAM | 是否目标 |
|---|---|---|---|---|---:|---|
| **`Pixel_9`** | pixel_9 | android-36 / google_apis_playstore x86_64 | **1080×2424 / 420** | 8192 MB | **是** |
| `Pixel_9_b` | pixel_9 | android-36 / google_apis_playstore x86_64 | 1080×2424 / 420 | 4096 MB | 否（名称变体） |
| `Pixel_9_c` | pixel_9 | android-36 / google_apis_playstore x86_64 | 1080×2424 / 420 | 4096 MB | 否（名称变体） |
| `Pixel_9_d` | pixel_9 | android-36 / google_apis_playstore x86_64 | 1080×2424 / 420 | 4096 MB | 否（名称变体） |
| `Pixel_9_e` | pixel_9 | android-36 / google_apis_playstore x86_64 | 1080×2424 / 420 | 4096 MB | 否（名称变体） |
| `Pixel_9_api36` | pixel_9 | android-36 / google_apis_playstore x86_64 | 1080×2424 / 420 | 2048 MB | 否（名称变体） |
| `Pixel_9_api33` | pixel_9 | android-33 / google_apis x86_64 | 1080×2424 / 420 | 2048 MB | 否（API 不符） |
| `Pixel_9_api33_ds` | pixel_9 | android-33 / google_apis x86_64 | 1080×2424 / 420 | 2048 MB | 否（API 不符） |
| `kea993-api36-2424` | pixel_9 | android-36 / google_apis_playstore x86_64 | 1080×2424 / 420 | 2048 MB | 否（名称不符；可作启动参数参考） |
| `kea2199_api33` | pixel_5 | android-33 / google_apis x86_64 | 1080×2340 / 440 | 3072 MB | 否（分辨率/density 不符） |

### 1.3 为什么是 `Pixel_9`，以及如何匹配 manifest

manifest 只记录了三项相关事实：`device_serial=emulator-5554`、`device_note="Pixel_9, no-window (historical report)"`、`screen_size_in_trace="1080x2424"`。匹配逻辑：

| manifest 历史记录 | 匹配方式 | 本机结果 |
|---|---|---|
| `Pixel_9` | AVD 名称精确匹配；`adb emu avd name` 复核 | `Pixel_9` 存在；其他带后缀的变体不自动算命中 |
| `no-window` | 启动参数 `-no-window`；`emulator_flags` 记录；设备内无 getprop 可证明该 flag | 需由适配器在启动命令中强制带上；D1 未启动 |
| `1080x2424` | 启动后读 `wm size` 的 physical size；不只看 `config.ini` | `Pixel_9` 配置为 1080×2424；待运行期复核 |
| `emulator-5554` | `-port 5554`，并检查 `adb devices -l` / `-s emulator-5554` | 待启动后复核 |
| 历史环境（补充证据） | 录制时 `device_config.json` 的 API/model/density/locale/font_scale | API 36、`sdk_gphone64_x86_64`、420、en-US、1.0；与 Pixel_9 的 API 36 镜像线相符 |

补充事实：

- `Pixel_9` 的 `config.ini` 关键项：`hw.device.name=pixel_9`、`hw.lcd.width=1080`、`hw.lcd.height=2424`、`hw.lcd.density=420`、`image.sysdir.1=system-images\android-36\google_apis_playstore\x86_64\`、`hw.ramSize=8192`、`PlayStore.enabled=true`。
- `Pixel_9` 的 AVD 目录下 `emu-launch-params.txt` 记录的上一次启动参数是 `-avd Pixel_9 -no-audio -gpu auto`，**没有** `-no-window`；因此无窗口启动是本次按 manifest 要求补上的约束，而不是照抄上一次启动参数。D1 没有启动，不能确认该 AVD 的无窗口启动效果。
- 10 个 AVD 中只有 `Pixel_9` 同时命中名称、无窗口要求对应的目标、1080×2424 和 API 36/Play Store 镜像线。`kea993-api36-2424` 的 `emu-launch-params.txt` 曾成功记录一组 headless 参数（`-avd kea993-api36-2424 -no-window -no-audio -no-snapshot -no-boot-anim -gpu swiftshader_indirect -port 5582`），可作为参数组合的参考，但它不是 manifest 目标，不能直接当 `Pixel_9` 使用。

### 1.4 建议启动命令（D1 未执行）

```powershell
$emu = 'D:\AndroidStudio\sdk\emulator\emulator.exe'

# 目标：emulator-5554；无窗口；冷启动；不改动 AVD 用户数据
& $emu -avd Pixel_9 -port 5554 -no-window -no-audio -no-snapshot -no-boot-anim -gpu swiftshader_indirect
```

参数说明与边界：

- `-avd Pixel_9`：目标 AVD，不能用 `Pixel_9_b` 等替代。
- `-port 5554`：得到 target serial `emulator-5554`，对齐 manifest；如果 5554 被占用，应先查明占用者，而不是换 AVD/换 serial 后继续声称“同一设备”。
- `-no-window`：对应历史设备备注；同时写入 `device_profile.emulator_flags`。
- `-no-audio`、`-no-boot-anim`：headless 常用降噪/加速参数；来自 `kea993-api36-2424` 的历史启动记录，**不是**从 manifest 推导出的硬事实。
- `-no-snapshot`：冷启动，避免恢复旧 UI/旧会话；对应 profile 中 `snapshot_name` 为空（`null` 或省略，若书写则计入 hash）。
- `-gpu swiftshader_indirect`：headless 下的软件 GPU 方案；若该 AVD 上不可用或过慢，可改用 `-gpu auto`，但必须如实记录实际 flags，并重新计算 profile hash。
- **不要**加 `-wipe-data`，不要删除 AVD 下的锁文件或 `userdata-*.qcow2`；D1 更未执行任何此类动作。AVD 目录里存在上次会话的 `*.lock`，启动前应先确认没有残留 emulator 进程（当前实测没有）。

启动后待执行（D2–D3 LT-07 的原型内容，D1 未执行）：

```powershell
$adb = 'D:\AndroidStudio\sdk\platform-tools\adb.exe'
& $adb -s emulator-5554 wait-for-device
& $adb -s emulator-5554 shell getprop sys.boot_completed   # 轮询到 1
& $adb -s emulator-5554 emu avd name                       # 期望 Pixel_9
& $adb -s emulator-5554 shell wm size                      # 期望 Physical size: 1080x2424
& $adb -s emulator-5554 shell wm density                   # 期望 Physical density: 420
```

**本机阻塞/未验证**：当前无在线设备；D1 禁止启动；因此 `Pixel_9` 是否能在本机无窗口启动、硬件加速是否可用、boot 是否稳定，均未实测。

---

## 2. 包内 APK：事实、冲突与安装命令

### 2.1 文件事实（实测）

| 项 | 值 |
|---|---|
| 路径 | `D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\app\org.wikipedia.alpha-2.12.0-vc149.apk` |
| 大小 | 58,331,310 bytes |
| SHA-256 | `fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1`（与 manifest 记录一致） |
| MD5 | `9eaa8295aa2a963770f58213c2930102`（与录制时 `device_config.json.apk_md5` 一致） |
| 实际 versionName / versionCode | `2.7.50550-alpha-2025-11-17` / `50550`（aapt 36.1.0、aapt2、apkanalyzer 一致） |
| minSdk / targetSdk | 23 / 36 |
| manifest 标记 | `debuggable=true`、`testOnly=true` |
| 签名方案 | APK Signature Scheme v2（无 v1）；证书 DN `CN=Wikimedia Foundation, OU=Mobile, O=Wikimedia Foundation, L=San Francisco, ST=California, C=US`，SHA-256 `3daac6fab8a5de692c066a80d66ccde552a07408880d0ad1d369514015b4348e` |
| 同字节副本 | `D:\KEA\Apps\Wikipedia_T305555\_device_50550.apk`（同为 `9eaa8295...`）；另见 `version_9.0\artifacts\...` 同哈希 |

签名校验的命令陷阱：

```powershell
$apksigner = 'D:\AndroidStudio\sdk\build-tools\36.1.0\apksigner.bat'
$apk = 'D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\app\org.wikipedia.alpha-2.12.0-vc149.apk'

# 默认按 APK 的 minSdk=23 校验，会报 "DOES NOT VERIFY: Missing META-INF/MANIFEST.MF"
& $apksigner verify --verbose $apk

# 该 APK 只带 v2 签名，v2 从 API 24 起生效；按 API 24 校验通过
& $apksigner verify --verbose --min-sdk-version 24 $apk
```

**结论**：它在 API 36 的目标模拟器上可验证/可安装（v2-only 不影响 API≥24）；但 `testOnly=true`，所以安装必须带 `-t`。这不是签名缺失，也不是不可安装。历史流水线在 2026-11-28 正是用 `install -r -d -t` 安装该文件并成功（`D:\KEA\v1.0.3\Kea2\BL006_dispatch\BL292_20261128_接管\BL292_乙_wiki重录_20261128.md`）。

### 2.2 安装路径与命令（计划；D1 未执行）

```powershell
$adb = 'D:\AndroidStudio\sdk\platform-tools\adb.exe'
$apk = 'D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\app\org.wikipedia.alpha-2.12.0-vc149.apk'

# -t 必须（testOnly）；-r 覆盖安装；-d 允许降级（历史做法）
& $adb -s emulator-5554 install -r -d -t $apk

# 安装后核对实际版本（必须看到 2.7.50550-alpha-2025-11-17 / 50550，而不是 2.12.0 / 149）
& $adb -s emulator-5554 shell dumpsys package org.wikipedia.alpha |
  Select-String 'versionCode=|versionName='
& $adb -s emulator-5554 shell pm path org.wikipedia.alpha
```

- 该包依赖 `run-as` 进行 reset（见 §3）；APK 的 `debuggable=true` 是必要条件，已由 `aapt` 读取确认。
- 如果设备上已有其他版本/签名的 `org.wikipedia.alpha`，可能出现 `INSTALL_FAILED_UPDATE_INCOMPATIBLE`；此时**不要**在 D1 或未经授权时自行卸载/清数据。是否需要卸载、重装、换基线由指挥裁决。
- **未解决/待裁决**：manifest 的 `target.app_version_name/code` 应改为实际值还是另找 2.12.0/149 的 APK？
  - 若目标确实是本样本录制包，应改为 `2.7.50550-alpha-2025-11-17` / `50550`，并修正历史证据 ENV 行说明。
  - 若 2.12.0/149 是另一个预期基线，则当前 APK 不满足，需要替换 APK 并重新评估 trace 一致性；不能在同一个 `device_profile` 下混用。
- 当前“怎么装 APK”的命令已给出，但由于设备离线，D1 未能实测 `install` 输出；不把这写成已成功。

---

## 3. reset：`restart/RestartWiki_rename.py` 与 `preset_3lists.db`

### 3.1 包内文件与硬编码点（只读核对）

| 项 | 位置/值 |
|---|---|
| reset 脚本 | `D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\restart\RestartWiki_rename.py` |
| 脚本大小 / 哈希 | 8,650 bytes；SHA-256 `0c472b325e1e4294410c7e8ac4a08d21fec399ca17ebb93c81c80d47568743eb`（与 manifest 一致）；MD5 `4f0991d893a24c7e0393073d9a607e82` |
| **PRESET 硬编码行** | **L26**：`PRESET = r"D:\KEA\v1.0.3\Kea2\BL006_dispatch\logs\db_probe\preset_3lists.db"` |
| 其他硬编码 | L21 `ADB = r"D:\AndroidStudio\sdk\platform-tools\adb.exe"`；L22 `SERIAL = "emulator-5554"`；L23 `PKG = "org.wikipedia.alpha"` |
| 设备内目标 DB | `/data/data/org.wikipedia.alpha/databases/wikipedia.db`（WAL 模式） |
| 预置库（包内） | `restart/preset_3lists.db`，**114,688 bytes**；SHA-256 **`7c559f66c30906e9208637e2bb797be4088d15dbaed97082e378b456f6140367`**；MD5 `7664fedb3dbd7f329148a4735285437d` |
| 预置库（包外旧路径） | `D:\KEA\v1.0.3\Kea2\BL006_dispatch\logs\db_probe\preset_3lists.db`；与包内文件**逐字节相同**（SHA-256 相同） |
| 脚本逻辑摘要 | force-stop → `pm clear` → 启动一次生成 databases 目录 → force-stop → push 预置 db 到 `/data/local/tmp` → chmod → `run-as` 删除 `-wal/-shm` → `run-as cp` 覆盖 `wikipedia.db` → 启动、清 onboarding/弹窗、点 Saved → 断言 `item_title` 同时包含 `alpha`/`beta`/`gamma` 三列表；成功打印 `RESTART-WIKI-RENAME OK`。依赖 `uiautomator2`。 |
| D1 是否执行 | **否**。本次只读；历史上该脚本在 2026-10-08 流水线中成功运行 7 次（`evidence/reduce_rename102v2.log` L42/L343/L378/L858/L1157/L1250/L1319 均 `RESTART-WIKI-RENAME OK`）；历史 7 次不代表 D1 已执行，也不代表新回放已授权。 |

### 3.2 LT-07 推荐的 reset 适配方式（不改历史脚本）

历史脚本的 `PRESET` 仍指向包外路径，直接运行会使用旧路径；虽然当前旧路径存在且哈希相同，**不能依赖它**，也不能把包外文件当成包内证据。建议适配器（D2–D3 实现，不在本工单写代码）这样做：

1. 校验包内 `restart/RestartWiki_rename.py` 与 `restart/preset_3lists.db` 的 SHA-256（上表）防漂移。
2. 用 `importlib.util.spec_from_file_location` 加载脚本模块（不执行 `main`），覆盖模块级变量：
   - `mod.ADB = r"D:\AndroidStudio\sdk\platform-tools\adb.exe"`
   - `mod.SERIAL = "emulator-5554"`（来自任务/设备 profile，不能依赖默认值）
   - `mod.PRESET = r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\restart\preset_3lists.db"`
3. 调用 `mod.main()` 并按退出码判断；退出码 0 才继续，否则 `fail-closed`。
4. 记录 preset 的 SHA-256、reset stdout、时间戳、设备 serial 到运行证据；`replay-result-1.hashes.reset_preset_sha256` 填 preset 哈希。

示意（**仅示意，未创建、未运行**）：

```python
import importlib.util

spec = importlib.util.spec_from_file_location(
    "restart_wiki", r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\restart\RestartWiki_rename.py"
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.ADB = r"D:\AndroidStudio\sdk\platform-tools\adb.exe"
mod.SERIAL = "emulator-5554"
mod.PRESET = r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\restart\preset_3lists.db"
raise SystemExit(mod.main())
```

注意：

- 脚本内部会执行 `pm clear`（清空应用数据）。这属于设备写操作，只能在 LT-07/LT-10 获得明确设备授权后执行；**不能在 D1 跑**，也不能在 reset 授权之外顺便调用。
- `uiautomator2` 必须在运行该脚本的 Python 环境中；见 §4.4。
- 该脚本不负责安装 APK；顺序应为 **安装 APK → reset → Replayer**。
- 负对照“无目标列表”的 reset 需要另行构造（见 `contracts/README.md` / 计划），不能复用当前三列表 reset 的结果冒充 `PRECONDITION_MISSING`。
- `restart/RestartWiki_rename.py` 的源码不在本工单修改范围内，保持原样。

---

## 4. `Replayer_Mode1.py` 的调用参数、依赖与版本选择

### 4.1 先区分版本：存在多份同名文件

| 版本路径 | 角色 | Replayer SHA-256 | 备注 |
|---|---|---|---|
| `D:\KEA\v1.0.3\Kea2\Reducer_kea\version_8.1\Replayer_Mode1.py` | **历史 wiki_rename102_v2 证据使用的是这一版**（`evidence/reduce_rename102v2.log` L1 的 lock 路径、L7 的 `[... \version_8.1\...]`） | `eb226d009e52246fddbe06ea5362b9dca6b8d62e0362b912c0eac4321e7ae39b` | 163,533 bytes；有 wiki 检查；2026-09-28 基线 |
| `D:\KEA\v1.0.3\Kea2\Reducer_kea\version_9.0\Replayer_Mode1.py` | **当前维护线**（多设备改造后；README_BASELINE 为回归锚点，之后继续改动） | `56dd66b23d51e6fc93d6e00d5287455228d47db6d516ce500bd6f94723a5e36b` | 203,704 bytes；6 个必需参数与 v8.1 相同，另加 `strict_identity`；VC 仍含 `test_rename_list` |
| `version_9.0_1448\Replayer_Mode1.py` | 与 version_9.0 同哈希的副本 | 同 `56dd66b...` | 不单独作为第三个候选 |
| 其他 `version_*`、`.bak_*`、`_bl307`、`_pastefix` 等 | 历史/归档/实验文件 | 不逐一作为候选 | 不能模糊选“最新 mtime”或“目录名最大”的文件 |

**10 天建议**：先以 **version_8.1** 作为复现基线的首选适配对象（与样本历史证据同一版本，最小化行为漂移）；在 D6–D7 用同一 wrapper 对 **version_9.0** 做一次同 trace 对照，只有对照通过才升级主路径。无论选哪一版，都必须固定完整路径与哈希并写入 `replay-result-1.versions`/证据，不能按环境变量或“目录里最新”的规则隐式切换。

> 这是建议，不是已经完成的 A/B。D1 不启动设备，因此 v8.1/v9.0 的本次兼容性都**尚未实测**。

### 4.2 调用方式（重要：不是 CLI 参数）

两版的 `__main__` 都只是 `replayer = Mode1Replayer(); replayer.run()`，**没有 argparse，也没有 `--log_path` 这类命令行参数**。因此不能写 `python Replayer_Mode1.py --log_path ...` 并指望参数生效；LT-10 的 `subprocess` 包装器应是一个 Python runner 脚本，通过构造参数调用：

```python
# 示意：LT-10 包装器内部（未在 D1 创建）
import sys
sys.path.insert(0, r"D:\KEA\v1.0.3\Kea2\Reducer_kea\version_8.1")
from Replayer_Mode1 import Mode1Replayer

replayer = Mode1Replayer(
    log_path=r"<run_dir>\candidate.steps.log",          # 必须显式
    result_path=r"<run_dir>\replay\result_Mode1.json",   # 父目录必须先存在
    device_serial="emulator-5554",
    vc_path=r"D:\KEA\v1.0.3\Kea2\Reducer_kea\version_8.1\violation_checks.py",
    xml_dir=r"<run_dir>\xml",
    package_name="org.wikipedia.alpha",
)
result = replayer.run()   # connect -> parse -> execute -> judge -> save
```

v8.1 与 v9.0 的 `Mode1Replayer.__init__` 实际参数（v9.0 末项为 v9.0 新增）：

| 参数 | 类型/默认 | 样本应传 | 说明 |
|---|---|---|---|
| `log_path` | `None`；默认指向旧的 `...\stepAllMonkey.log` | 运行目录中的候选/全量 `steps.log` | Kea2 JSONL；D1 未复制/替换 |
| `result_path` | `None`；默认指向旧的 `...\result_Mode1.json` | 运行目录中的 `replay/result_Mode1.json` | 写入结果 JSON；父目录需预先存在（`save()` 不建目录） |
| `device_serial` | `"emulator-5554"` | `"emulator-5554"` | 传给 `uiautomator2.connect` 和 adb；不要依赖默认值 |
| `vc_path` | `None` → 用 Replayer 同目录的 `violation_checks.py` | 与 Replayer 版本匹配的 VC 绝对路径 | 必须加载到 `test_rename_list`；`allow_empty_vc=False` 时无检查即失败 |
| `allow_empty_vc` | `False` | `False` | 样本必须带 VC，不能放开空 VC |
| `xml_dir` | `None`；若缺省会从 `log_path` 的父目录推 `xml` | 运行目录中的 `xml/` 绝对路径 | 显式传，避免推导错位 |
| `package_name` | `None` → 默认 **`net.gsantner.markor_test`** | **`org.wikipedia.alpha`** | 不传就会把目标包名判断成 Markor，影响 app-switch guard 等逻辑 |
| `exempt_pairs` | `None` | 默认不传；若使用必须记录 | 对话框成对跳过属额外豁免，平台不得静默加入 |
| `pos_click_steps` | `None` | 默认不传；若使用必须记录 | 录制坐标点击回退，仅静态豁免步骤 |
| `baseline_skip_steps` | `None` | 默认不传 | 跳过记账相关 |
| `strict_identity` | 仅 v9.0；`False` | 先用默认 | v9.0 额外参数；如开启必须记录 |

**与样本匹配的 VC 事实**：

- v8.1 VC：`...\version_8.1\violation_checks.py`，42,828 bytes，SHA-256 `c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4`；含 `PRECONDITIONS["test_rename_list"]` 和 `def test_rename_list`。
- v9.0 VC：`...\version_9.0\violation_checks.py`，154,093 bytes，SHA-256 `51530fc37a7f11ca48d8eb709bab9812bf8ebbde0b5587941ff6843e3a6d66f6`；同样含 `test_rename_list`。
- 两版都支持 `org.wikipedia.alpha` 的 wiki rename；**不要**把一个版本的 Replayer 和另一个版本的 VC 混搭。若使用 v8.1，必须显式把 `vc_path` 指向 v8.1 的 VC（或至少确认版本并记录哈希）。
- **VC 不是独立 Oracle**。历史 `violation_checks.py` 的 `test_rename_list` 与历史 property 断言相同，只能作为 Replayer 的内部校验；LT-12 的独立 Oracle 必须另行从 Saved 页 XML 读取 `item_title` 文本并比对（见 `docs/sample_readiness_v1.md` §7.3）。

**结果解析提示（LT-10 用）**：`result_path` 是 Replayer 自己的结果 JSON，不是新契约的 `result.json`。历史结果字段包括 `bug_reproduced`、`total_events`、`ok`、`fail`、`stuck`、`stuck_detail`、`violation_details`、`skipped`、`missing_fails`、`extra_violations`、`exempted_events` 等；适配器必须把它们翻译/归并为 `replay-result-1`，不能把旧 `bug_reproduced` 布尔值直接当五态最终结论，也不能静默吞掉 `skipped`/`stuck`。

### 4.3 直接依赖与外部依赖

**直接 Python 依赖**（`Replayer_Mode1.py` 顶部 imports 实测）：

- 标准库：`json`、`os`、`re`、`sys`、`time`、`xml.etree.ElementTree`、`importlib.util`。
- 第三方：**`uiautomator2`**（会通过 adb 连接设备并启动 u2 服务）。
- 同目录本地模块（必须可导入，最好把 Replayer 目录放 `sys.path`）：
  - `reducer_config.py`（读取 `KEA_ADB_PATH`/`KEA_DEVICE_SERIAL` 等；v9.0）
  - `replay_kernel.py`
  - `anr_guard.py`
  - `violation_checks.py`（经 `vc_path` 由 `ViolationChecker` 动态加载）
- adb（`uiautomator2` 和 `reducer_config` 都要用）；本机 `adb.exe` 在 PATH 且 `ANDROID_HOME=D:\AndroidStudio\sdk`，`reducer_config` 默认也指向 `D:\AndroidStudio\sdk\platform-tools\adb.exe`。
- 不需要模型 API key，不需要 LLM SDK；D1 未调用模型。

**v9.0 的 support 文件哈希（供 LT-10 pin）**：

| 文件 | SHA-256 |
|---|---|
| `version_9.0\replay_kernel.py` | `00ac96d04567833231141d065a74a03873320ea2dcc7b05e82c87651bfb8a391` |
| `version_9.0\anr_guard.py` | `7326dd6ec4850170c2f517fbe8cadee49cee7792bf3bb25e252add7c9216b215` |
| `version_9.0\reducer_config.py` | `78cebd3148c25f1b12bdfe0c0ee346b3ec4789aee0a5d36fbead3c34b8e3883d` |
| `version_9.0\violation_checks.py` | `51530fc37a7f11ca48d8eb709bab9812bf8ebbde0b5587941ff6843e3a6d66f6` |

**本机 Python 环境（实测）**：

- `Get-Command python` → `C:\Users\Lenovo\AppData\Local\Microsoft\WindowsApps\python.exe`，是 **Microsoft Store 占位**，直接运行报“Python was not found”；不要把它当作可用解释器。
- `py -3.9` → `C:\Users\Lenovo\AppData\Local\Programs\Python\Python39\python.exe`（3.9.13），已安装 **`uiautomator2 3.7.0`、`adbutils 2.12.0`、`fastapi 0.119.0`、`pydantic 2.12.0`**；本次在 `PYTHONDONTWRITEBYTECODE=1` 下用它对 v8.1/v9.0 `Replayer_Mode1.py` 和 `RestartWiki_rename.py` 做了只读 `compile()`，均通过；`import uiautomator2, adbutils` 成功。
- `py -3.11` → `D:\Anaconda\python.exe`（3.11.7），已安装 `pytest/pydantic/requests/psutil`，**没有 `uiautomator2`**；因此 LT-07/LT-10 的 runner 应显式选 3.9 解释器（或先为 3.11 安装依赖并记录版本）。
- 本机没有发现其他可用的 `uiautomator2` 环境；最终适配器应在启动前校验 `uiautomator2` 可导入并把 Python/依赖版本写入证据。

**设备依赖（待 LT-07/10 实测）**：

- 在线设备 serial 必须等于 `emulator-5554`；AVD 启动并完成 boot；系统 `run-as` 可用（APK debuggable）；`org.wikipedia.alpha` 已安装且版本正确；reset 已成功执行；`uiautomator2.connect` 能建立连接。
- Replayer `xml_dir` 必须包含录制期 XML 帧（样本包 `xml/` 复制到 run 目录）；不能拿缺失 XML 的目录跑。
- 运行时 `result_path` 的父目录、日志文件必须可写并可追溯。

---

## 5. `device_profile` 采集规范（对齐已冻结 `device-profile-1`）

本机已生成的 `contracts/device-profile-1.schema.json` 是 D1 冻结契约。**不要把额外字段塞进 profile JSON**（`additionalProperties: false`）；原始输出另存为证据文件，profile 的 `notes` 可写简短说明。

### 5.1 必填字段与采集命令

| 契约字段 | 来源/命令 | 历史期望/备注 |
|---|---|---|
| `schema_version` | 固定 | `"device-profile-1"` |
| `device_type` | 固定 | `"avd"` |
| `avd_name` | `adb -s emulator-5554 emu avd name`（并核对 `emulator -list-avds`） | 目标 `"Pixel_9"` |
| `image_id` | AVD 配置 `config.ini` 的 `image.sysdir.1`/`tag.id`/`abi.type`，或 `avdmanager`；**不是 getprop** | 目标 `system-images;android-36;google_apis_playstore;x86_64` |
| `manufacturer` | `getprop ro.product.manufacturer` | 历史 `device_config.json` 未记录，运行期必采 |
| `model` | `getprop ro.product.model` | 历史记录 `sdk_gphone64_x86_64` |
| `build_fingerprint` | `getprop ro.build.fingerprint` | 历史未记录，运行期必采 |
| `android_release` | `getprop ro.build.version.release` | 历史未记录；sdk 36 对应值以运行期为准 |
| `sdk_int` | `getprop ro.build.version.sdk` → int | 历史记录 `36` |
| `abi` | `getprop ro.product.cpu.abi` | 目标 AVD `abi.type=x86_64`，运行期复核 |
| `width`、`height` | `wm size` 的物理尺寸，解析成两个 int | 历史记录/配置 `1080`×`2424` |
| `density` | `wm density` 的物理 density，解析成 int | 历史记录/配置 `420` |
| `locale` | `getprop persist.sys.locale`（并可用 `settings get system system_locales` 交叉核对） | 历史记录 `en-US` |
| `font_scale` | `settings get system font_scale` → number | 历史记录 `1.0` |
| `profile_hash` | 按下述规范化算法计算，写入 64 位小写 sha256 | 必填；未采完字段前不能伪造 |

### 5.2 可选字段（建议采集并纳入 hash）

| 字段 | 命令/来源 | 样本建议 |
|---|---|---|
| `snapshot_name` | 实际是否加载 snapshot；配合 `-no-snapshot` | 若使用 `-no-snapshot`，写 `null` 或省略；不要无故省略已加载的 snapshot |
| `timezone` | `getprop persist.sys.timezone`（可配合 `date +%z` 核对） | 历史事件时间与 XML 命名时区不同，建议采集 |
| `rotation` | 当前显示旋转 0–3；可用 `settings get system user_rotation` 与窗口/输入 dumpsys 交叉核对 | 历史 XML 记录 rotation 0，建议核实 |
| `emulator_flags` | 适配器实际启动参数数组 | 至少包含 `-no-window`；建议记录完整可复现参数 |
| `device_serial` | `adb devices -l` / `-s` 使用的 serial | `emulator-5554`；历史 `device_config.json.serial` 为空，不能直接照抄 |
| `captured_at` | 采集时刻 ISO-8601（带时区偏移） | 必填于证据、可选于契约；必须记录 |
| `notes` | 简短说明 | 可注明“D1 只读侦察；运行期待采”等，不替代事实字段 |

### 5.3 `wm size` / `wm density` 解析注意

- `wm size` 可能同时打印 `Physical size: 1080x2424` 和 `Override size: ...`。契约要求 `width/height` 是物理像素；若出现 override，**不能默默取 override 冒充物理尺寸**，应记录并在回放一致性判定中 fail-closed（或按指挥裁决重新冻结）。
- `wm density` 可能同时打印 physical 和 override；同理，`density` 取 physical，出现 override 必须显式报告。
- 期望值只是历史对照；正式 `device_profile` 的每个字段都必须来自本次实际设备。`logcat`、截图、启动参数等原始输出建议保存在 `run_dir` 的单独证据目录，不加入 profile JSON。
- 采集时间点：`boot_completed=1` 之后、启动 Replayer 之前；安装 APK 之后还需额外采集 app 版本与 `replay-result-1.hashes.app_apk_sha256`（不在 `device_profile` 契约里）。

### 5.4 `profile_hash` 与匹配规则

冻结算法（摘自 `contracts/README.md` §3.2）：

```python
import hashlib, json
profile = json.load(open("device_profile.json", encoding="utf-8"))
payload = {k: v for k, v in profile.items() if k != "profile_hash"}
profile_hash = hashlib.sha256(
    json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
).hexdigest()
```

- 去掉 `profile_hash` 后的完整 profile（包含已出现的可选字段与显式 `null`）按 key 排序、无空白、UTF-8、保留非 ASCII 后计算小写 SHA-256。
- 任何字段变化（含 `emulator_flags`、`timezone`、`rotation`、`locale`、`font_scale`）都要重算；复算不一致即 profile 无效。
- 回放前把当前采集的 profile 与已冻结基线比较，不一致必须 `DEVICE_MISMATCH` fail-closed（见 `contracts/replay-result-1` §4.1）；不要绕过，也不要用“配置里写过 1080x2424”代替 `wm size` 实测。
- **历史基线已知值**（用于期望核对，不是新 profile 实例）：`device_type=avd`、`avd_name=Pixel_9`（manifest/历史报告）、`image_id=system-images;android-36;google_apis_playstore;x86_64`（AVD 配置）、`model=sdk_gphone64_x86_64`、`sdk_int=36`、`width=1080`、`height=2424`、`density=420`、`locale=en-US`、`font_scale=1.0`、`device_serial=emulator-5554`（manifest；历史 device_config serial 为空）。`manufacturer`/`build_fingerprint`/`android_release`/`abi` 的历史值未在 `device_config.json` 中，需 LT-07 实测冻结。
- **D1 不产出 `device_profile.json`**：没有在线设备，任何这类文件都会是伪造的。LT-07 在首次真实启动并完成 `getprop`/`wm size`/`wm density` 采集后，才写实例并计算 hash。

### 5.5 app 侧的配套哈希（不属于 device_profile，但属于回放证据）

尽管 `device_profile` 只冻结设备身份，回放一致性还依赖以下 app 侧输入；建议按契约放在 `replay-result-1.hashes` 或证据文件：

| 项 | 历史/当前值 | 来源 |
|---|---|---|
| `org.wikipedia.alpha` versionCode / versionName | `50550` / `2.7.50550-alpha-2025-11-17` | 录制 `device_config.json`；APK 实测 |
| `app_apk_sha256` | `fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1` | 包内 APK |
| reset preset sha256 | `7c559f66c30906e9208637e2bb797be4088d15dbaed97082e378b456f6140367` | 包内 `restart/preset_3lists.db` |
| VC sha256 | 随选定 Replayer 版本而定（见 §4.2） | `violation_checks.py` |
| 历史 app signature raw / hash | `1f06db4b` / `d7ab3241c02b42c6` | 录制 `device_config.json`，不是 APK 文件哈希；不要与 manifest 的 `1dcabb6a593f00b7` 混用 |

---

## 6. 10 天内建议适配路径（LT-03/04 之后）

| 时间 | 任务 | 建议动作 | 验收/护栏 |
|---|---|---|---|
| D1（本报告） | 设备侦察、文档、H5 脚手架 | 本报告 + `web/`；把 §0.1 版本冲突提交指挥裁决；确认 profile 契约字段（已冻结） | 不启动/不安装/不 reset；H5 可独立预览 |
| D2–D3 | LT-07 AVD 生命周期原型 | 在 `platform/device/` 写 AVD 生命周期适配器：启动 Pixel_9（headless）、轮询 boot、安装 APK、采集 `device_profile`、计算 `profile_hash`、reset 包装器（覆盖 preset 路径/hash 校验）。先做纯离线单测与 mock adb；**首次真实启动需单独设备授权**。 | 安装必须 `-t`；profile 按契约 D1 冻结字段；reset 使用包内 DB 且不修改历史脚本；不通过就 `INFRA_ERROR`/`DEVICE_MISMATCH`，不静默跳过 |
| D6–D7 | LT-10 Replayer 适配 | 写 runner/subprocess wrapper；首选 v8.1，显式传 6 个参数；先做 v8.1 同 trace 对照，再以 v9.0 做对照决定是否升级；将历史结果字段映射为 `replay-result-1`，保留 `skipped`/`stuck`/`violation_details` 证据路径；记录 replayer/VC/adb/Python 版本与哈希。 | 参数版本不匹配、VC 缺 `test_rename_list`、设备 profile 不符：fail-closed；不能把历史 `bug_reproduced=true` 当新结果 |
| D8 | LT-12 独立 Oracle | 单独读取回放后 Saved 页 XML，实体解码 `item_title` 文本；独立输出五态/证据路径；不复用 `violation_checks.test_rename_list` 作断言来源 | 正例 `TARGET_VIOLATION` 要有 observed/expected/step/context/evidence_path；负对照 `PRECONDITION_MISSING` 不能由正常三列表 reset 冒充；`ScriptInfo fail` 不足为 Oracle |
| D6–D10 横向 | 证据与复现 | 每次运行记录 AVD 启动 flags、profile hash、APK 哈希、preset/VC 哈希、Python 环境、Replayer 版本；在 UI 上按 `replay-result-1` 显示五态/未判定/无效输入，不压缩为单个布尔值。 | 单 AVD、无并行；`DEVICE_MISMATCH` fail-closed；历史「2.12.0/149」证据需加上冲突说明 |

**不属于本 10 天适配范围**：重写 Replayer 内核、云端多设备池、模型 benchmark、把 K2R 当新平台内核。

---

## 7. 当前阻塞点与风险

| # | 级别 | 阻塞/风险 | 证据 | 影响/下一步 |
|---|---|---|---|---|
| 1 | **阻塞（设备）** | 当前无在线设备；D1 禁止启动 | `adb devices -l` 为空；无 emulator/qemu 进程 | LT-07 前无法实测启动/安装/reset/profile；需要 LT-07 的设备启动授权 |
| 2 | **阻塞（元数据）** | manifest 写 2.12.0/149，APK 实际 2.7.50550/50550；历史 ENV 行也写 2.12.0/149 | manifest L12-L13、APK `aapt/apkanalyzer`、录制 `device_config.json`、evidence log L14 | 立即上报指挥/甲裁决；在修正前不能按 manifest 直接做严格版本比较；不要把错误值写进新 profile/结果 |
| 3 | 高 | `device_profile.json` 尚无实例；`manufacturer`/`build_fingerprint`/`android_release`/`abi`/运行期 serial 等未采 | `docs/sample_readiness_v1.md` §7.4；本报告 §5.1 | LT-07 启动后按契约采集并冻结；D1 不造实例 |
| 4 | 高 | reset/Replayer 在本次均未执行，回放兼容性未知 | 本报告边界；无在线设备 | LT-07/LT-10 实测；先做只读/离线检查，再设备授权 |
| 5 | 中 | 主 Replayer 版本未定：v8.1（历史同版）vs v9.0（当前维护线） | §4.1、§4.2 哈希/行为差异 | D6–D7 以 v8.1 为基线、v9.0 做对照；`replay-result-1.versions.replayer_version` 必须记录实际版本 |
| 6 | 中 | 系统 PATH 中 `python` 是 Store 占位，`D:\Anaconda` 3.11 没有 `uiautomator2`；HBuilderX GUI 未运行，CLI 不能直接操作 | §4.3；HBuilderX cli 提示需先打开 HBuilderX | 设备侧固定 `py -3.9`（3.9.13 + uiautomator2 3.7.0）；前端用 Node 24.21.0 的 npm CLI（已验证），不依赖 HBuilderX GUI |
| 7 | 中 | Pixel_9 无窗口启动、swiftshader、boot 稳定性未实测；无窗口 flag 无设备内 getprop 直接证明材料 | 本报告 §1；D1 禁启 | LT-07 实测；失败则上报，不静默换 AVD/serial；flag 记入 profile |
| 8 | 低 | 历史证据口径容易被误用 | `docs/sample_readiness_v1.md` §7.7；历史 70 事件有 5 个 skipped | 新回放必须走新契约/独立 Oracle；历史数字只作参考 |
| 9 | 低 | 本机工作区 ACL 曾阻止沙盒写入，本次侦察通过一次权限诊断修复；恢复备份在 `platform/device/_acl-recovery/` | 本会话工具输出 | 不是设备阻塞；详见回执；未修改目录所有者/文件内容 |

---

## 8. 本次只读复核命令与结果摘要

| 检查 | 命令（摘要） | 结果 |
|---|---|---|
| AVD 列表 | `& 'D:\AndroidStudio\sdk\emulator\emulator.exe' -list-avds` | 10 个，含 `Pixel_9` |
| 在线设备 | `& 'D:\AndroidStudio\sdk\platform-tools\adb.exe' devices -l` | `List of devices attached` 后为空 |
| APK 元数据 | `aapt dump badging` / `aapt2 dump badging` / `apkanalyzer manifest version-name/version-code` | `50550` / `2.7.50550-alpha-2025-11-17`（三工具一致） |
| APK 签名 | `apksigner verify --verbose --min-sdk-version 24 --print-certs` | 通过；v2=true，v1=false；cert DN `CN=Wikimedia Foundation, ...`（默认 minSdk 23 校验会报缺 `META-INF/MANIFEST.MF`，见 §2.1） |
| APK 标志 | `aapt dump xmltree ... AndroidManifest.xml` | `debuggable=true`、`testOnly=true` |
| 关键哈希 | `Get-FileHash -Algorithm SHA256`（APK/DB/脚本/Replayer/头文件） | 见 §2、§3、§4；APK SHA-256 与 manifest 一致 |
| 历史录制设备 | `Get-Content ...\res_2026100814_5929232512\device_config.json` | version 50550、1080x2424、density 420、API 36、model sdk_gphone64_x86_64、apk_md5=9eaa... |
| 历史 reset | 只读检索 `evidence/reduce_rename102v2.log` | 7 处 `RESTART-WIKI-RENAME OK`（行号见 §3.1）；本次未执行 |
| Python 可用性 | `py -3.9` 显式解释器 + `compile()` 只读检查 + `import uiautomator2` | Python 3.9.13 可用；uiautomator2 3.7.0/adbutils 2.12.0 可导入；三个脚本 `compile()` 通过 |
| H5 脚手架 | `npm install`、`npm run build:h5`、`npm run dev:h5`，以及 headless Edge 页面核验 | 通过；详见 `web/README.md` |

> D1 没有执行：启动 AVD、`adb install`、`adb shell pm clear`、`RestartWiki_rename.main()`、任何 Replayer 执行、任何模型/API 调用。上表除 H5 脚手架外全部为只读核对。

---

## 9. LT-WO-04 H5 脚手架（联动交付摘要）

- 位置：`D:\KEA\LLM-TR\web\`（uni-app Vue 3 / Vite，H5-only）。
- 页面：`pages/index/index`（上传占位）、`pages/runs/index`（运行列表占位）、`pages/runs/detail`（运行详情：上传、时间线、状态图、LLM 候选、校验、回放、判定占位）。
- 启动（实测成功）：

```powershell
cd D:\KEA\LLM-TR\web
npm install
npm run dev:h5
# 开发预览：http://127.0.0.1:5173/
```

- 构建（实测成功，输出到 `web/dist`，便于后端后续静态托管）：

```powershell
cd D:\KEA\LLM-TR\web
npm run build:h5
# 产物：D:\KEA\LLM-TR\web\dist\index.html、assets/、static/
```

- 当前边界：不接后端 API、不调用模型、不接设备；不显示伪造的 run 数据/结果。详细的页面说明、依赖版本、HBuilderX 打开方式和已执行验证命令见 `web/README.md`。
- 本机环境：Node `v24.21.0`、npm `11.19.0`；HBuilderX 安装在 `D:\LenovoSoftstore\HBuilderX.3.8.7.20230703\HBuilderX`（GUI 未运行，未用其 CLI 构建）；前端 H5 由 npm/Vite CLI 独立启动，不依赖 HBuilderX 进程。

---

## 10. 待裁决项

1. **app 基线版本**：确认以 `device_config.json` 的 `2.7.50550-alpha-2025-11-17 / 50550` 作为本样本基线，并修正 `manifest.json` 的 `target.app_version_name/code` 与历史 ENV 说明；还是另取 2.12.0/149 的 APK 并重新评估 trace？（建议前者；这是 LT-01/02 文档更新，不在本工单允许写入范围。）
2. **Replayer 主版本**：接受“先 v8.1（历史同版）、v9.0 对照通过后升级”的路线，还是指定其中一个为唯一主版本？两版都能用相同 6 参数调用，但哈希/行为不同，必须记录到结果。
3. **设备启动与写操作授权**：LT-07/LT-10 的首次 `emulator` 启动、`adb install`、`pm clear`/reset 需要明确的设备授权（本工单 D1 未授权、未执行）。首次启动时建议按 §1.4 的 Pixel_9 + `-no-window` + `-port 5554` 方案；若不可用，需要裁决换 AVD/flag，而不是静默替换。
4. **device_profile 可选字段是否强制**：`timezone`/`rotation`/`emulator_flags`/`snapshot_name` 目前是契约可选字段；若要求回放一致性必须冻结这些字段，需在 LT-07 的 profile 采集器中一律采集（不改变 schema 字段名，但需更新接口/校验规则或 v2）。
5. **manifest 纠错责任人/时点**：本工单只允许写 `docs/device_recon_v1.md`、`web/`、`platform/device/`，不修改 `manifest.json` 和 `contracts/`；请指定甲或指挥在何时修订。
