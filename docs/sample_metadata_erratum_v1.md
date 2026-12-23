# 样本元数据勘误 v1（`wiki_rename102_v2`）

- **工单**：LT-WO-05 / LT-WO-06A 追加文档勘误项（【工兵】甲）
- **日期**：2026-12-17
- **适用文档**：`docs/sample_readiness_v1.md`（D1 审计）、后续 device profile / replay 结果 / 平台展示中对本样本 app 基线的引用
- **依据**：`docs/device_recon_v1.md`（LT-WO-03，§0.1、§2.1、§5.5）+ 本次独立复核（`aapt`、SHA-256/MD5、`device_config.json` 原文）
- **原则**：**不修改源包、`canonical.json` 或任何原始证据**；错误元数据只在本勘误与 `sample_readiness_v1.md` 顶部说明中更正，保留原始审计轨迹。

## 0. 结论（以何为准）

| 项 | 权威值（以此为准） |
|---|---|
| app package | `org.wikipedia.alpha` |
| **实际 versionName** | **`2.7.50550-alpha-2025-11-17`** |
| **实际 versionCode** | **`50550`** |
| APK 文件 | `D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\app\org.wikipedia.alpha-2.12.0-vc149.apk`（文件名保留历史命名，**不是**实际版本） |
| APK SHA-256 | `fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1` |
| APK MD5 | `9eaa8295aa2a963770f58213c2930102` |
| 录制时 `device_config.json` | `D:\KEA\v1.0.3\Kea2\output\res_2026100814_5929232512\device_config.json`（`captured_at=2026-10-08T14:59:39`） |
| `device_config.json.apk_md5` | `9eaa8295aa2a963770f58213c2930102`（与包内 APK 的 MD5 一致，证明 APK 字节即录制安装包） |

**`manifest.json` 的 `app_version_name=2.12.0` / `app_version_code=149` 与历史日志 `[ENV] app=2.12.0/149` 是已知错误元数据，不得再作为本样本 app 基线。** `canonical.json` L24–L25 的 `target.app_version_name/code` 也转引了这组错误值；本工单按“不改 `canonical.json`”保留原样，引用时以本勘误为准。

## 1. 已知错误元数据清单

| 位置 | 值 | 判定 |
|---|---|---|
| `manifest.json` L12 `target.app_version_name` | `"2.12.0"` | **错误**（疑似与 Markor 的 2.12.0/149 串填） |
| `manifest.json` L13 `target.app_version_code` | `149` | **错误** |
| `experiments/wiki_rename102_v2/canonical.json` L24–L25 `target.app_version_name/code` | `"2.12.0"` / `"149"` | **转引上述错误元数据**；本工单不修改 canonical，引用时以本勘误为准 |
| APK 文件名 `org.wikipedia.alpha-2.12.0-vc149.apk` | 含 `2.12.0-vc149` | 历史命名，**非实际版本**；不重命名源包文件 |
| `evidence/reduce_rename102v2.log` L14 | `[ENV] env_hash=8757b2aec7da8349 device_config=absent(absent) align=True app=2.12.0/149 sig=1dcabb6a593f00b7` | **错误**；该行不能作为本样本环境事实（`device_config=absent` 也表明历史流水线没读到录制快照） |
| `manifest.json` L25 `recorded_environment.app_signature_hash_in_reduction_log` | `"1dcabb6a593f00b7"` | 来自上述错误 ENV 行；**不是 APK 哈希**，也**不是**录制时签名哈希（录制 `device_config.json` 为 `signature_raw=1f06db4b`、`signature_hash=d7ab3241c02b42c6`） |
| `docs/sample_readiness_v1.md` §2 "应用/APK" 行、§7.4 的 `app_signature_hash_in_reduction_log` 引用 | 转引 manifest 值 | 以本勘误为准；正文未改写，顶部已加勘误指引 |

## 2. 权威事实与复核证据

### 2.1 APK 实际版本（独立复核）

`docs/device_recon_v1.md` 记录 `aapt`、`aapt2`、`apkanalyzer` 三工具一致读数为 `2.7.50550-alpha-2025-11-17` / `50550`。本次工兵甲用 `aapt 36.1.0` 直接复核：

```powershell
& 'D:\AndroidStudio\sdk\build-tools\36.1.0\aapt.exe' dump badging `
  'D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2\app\org.wikipedia.alpha-2.12.0-vc149.apk' |
  Select-String -Pattern '^package:|^application-label:'
```

实际输出：

```text
package: name='org.wikipedia.alpha' versionCode='50550' versionName='2.7.50550-alpha-2025-11-17' platformBuildVersionName='16' platformBuildVersionCode='36' compileSdkVersion='36' compileSdkVersionCodename='16'
application-label:'Wikipedia Alpha'
```

### 2.2 文件哈希（独立复核）

```text
APK:
  size   58331310 bytes
  MD5    9eaa8295aa2a963770f58213c2930102
  SHA256 fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1
```

APK 的 SHA-256 与 `manifest.json.key_files` 及 `experiments/wiki_rename102_v2/package_verification.json.key_files` 的记录一致（`canonical.json.package` 未记录 APK 哈希，只记录 source zip 与 `steps.log` 等哈希）；APK 的 MD5 与录制 `device_config.json.apk_md5` 一致。

### 2.3 录制时 `device_config.json` 原文（读取，不修改）

文件为 **452 bytes 的 CRLF pretty-printed JSON、无末尾换行**（`captured_at=2026-10-08T14:59:39`）。以下代码块按 LF 展示，字段值、字段顺序与缩进与磁盘文件一致（换行符/末尾换行差异不改变 JSON 语义；文件哈希以磁盘字节为准，见 §2.4）：

```json
{
  "captured_at": "2026-10-08T14:59:39",
  "serial": "",
  "package": "org.wikipedia.alpha",
  "wm_size": "1080x2424",
  "wm_density": "420",
  "locale": "en-US",
  "font_scale": "1.0",
  "model": "sdk_gphone64_x86_64",
  "api_level": "36",
  "version_code": "50550",
  "version_name": "2.7.50550-alpha-2025-11-17",
  "signature_raw": "1f06db4b",
  "apk_md5": "9eaa8295aa2a963770f58213c2930102",
  "signature_hash": "d7ab3241c02b42c6"
}
```

### 2.4 关于“`device_config.json` 的 MD5”的口径说明（重要）

- **`9eaa8295aa2a963770f58213c2930102` 是 APK 的 MD5，也是 `device_config.json` 内 `apk_md5` 字段的值**；它**不是** `device_config.json` 文件自身的 MD5。
- 本次独立计算 **`device_config.json` 文件自身**的哈希为：MD5 `33f2b9a9ca523fb999569d1b10c9a0e0`、SHA-256 `7c321bcc030ada51b3aca1cd3f1b7fb9aa89b3aff0d5ba433450f5e702635d1f`（文件大小 452 bytes）。
- 本勘误按“追加指令”的实质意图执行：以录制时 `device_config.json` 所记录的 `apk_md5=9eaa8295...`（即包内 APK 的 MD5）作为录制包身份依据；同时保留文件自身 MD5 以便审计核验。若指挥要求把“文件自身 MD5”作为基线字段，请裁决；APK 身份的权威值仍为 `9eaa8295...`（MD5）与 `fa74af46...`（SHA-256）。

## 3. 对下游的约束

1. **新 `device_profile.json` / 新 `replay-result-1`**：
   - 不得把 `2.12.0` / `149` 写成 app 版本或放入“期望 app 版本”；
   - app 基线应记为 `org.wikipedia.alpha` / `2.7.50550-alpha-2025-11-17` / `50550`；
   - `replay-result-1.hashes.app_apk_sha256` 应使用 `fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1`；
   - 如需引用录制时 app 签名，使用 `device_config.json` 的 `signature_raw=1f06db4b` / `signature_hash=d7ab3241c02b42c6`，**不要**使用 `1dcabb6a593f00b7`。
2. **历史证据引用**：凡引用 `evidence/reduce_rename102v2.log` L14 或 manifest target 版本字段之处，必须同时标注“已知错误元数据，见 `docs/sample_metadata_erratum_v1.md`”；不得再把 `app=2.12.0/149` 当作 2026-10-08 的录制环境。
3. **回放/设备比对**：在指挥正式裁决前，不应按 manifest 的 2.12.0/149 做严格版本比对，否则会误报 `DEVICE_MISMATCH`；若目标确实是另一个 2.12.0/149 的 APK，需由指挥裁决替换 APK 并重新评估 trace 一致性，不能在同一 profile 下混用。
4. **不改源包**：`manifest.json`、APK 文件名、历史日志、`canonical.json` 均保持原样；修正通过本勘误文档与后续 canonical/审计版本完成。

## 4. 未修改声明与备份

- 源包、`experiments/`、`agentic_replayer/`、`contracts/`、原始证据：**未修改**（本勘误只新增 `docs/sample_metadata_erratum_v1.md`，并在 `docs/sample_readiness_v1.md` 顶部追加指向本勘误的说明）。
- 修改 `docs/sample_readiness_v1.md` 前已备份：
  - 备份：`docs/sample_readiness_v1.md.bak_20261217_meta`
  - 原文件与备份 MD5 均为：`ea8a33e4e89861b65218a6866300a434`；SHA-256 均为 `6a9ff644008e1c9461e8f82c827cca131d09989f98f282c151a926f582f4c437`；原文件大小 40,385 bytes
  - 修改后当前文件：大小 41,216 bytes；MD5 `35630827160e2bd4b57b20de0fb57eb6`；SHA-256 `d293925a906e98c47b0170c128d11cac62cde65fff33df8ec8999354504ab6a4`
  - 当前文件与备份的差异**仅为顶部新增的 2 行勘误指引**（标题后空行 + blockquote），正文其余内容逐行未改。
- 另有并发工单产物（`platform/`、`web/` 等）与本勘误无关。

## 5. 待裁决

1. **是否修正 `manifest.json` / `canonical.json` 的版本字段**：本工单按“不改源包/原始证据”执行；建议由指挥决定是否发布 `canonical v2` 或勘误登记，而不是直接改源包。
2. **正式 app 基线**：证据支持 `2.7.50550-alpha-2025-11-17 / 50550`；若业务目标其实是 `2.12.0 / 149`，需另找对应 APK 并评估重录，不能沿用当前包。
3. **`device_config.json` MD5 口径**：`9eaa...` 是 APK MD5 与 `apk_md5` 字段；文件自身 MD5 是 `33f2b9a9...`。请确认后续基线引用使用前者（本勘误按此执行）。
4. **`sample_readiness_v1.md` 正文**：本工单仅在顶部加勘误指引、保留原审计轨迹；如指挥要求同步改写 §2/§7.4 正文，需另行授权（将再次备份并记录 MD5）。
