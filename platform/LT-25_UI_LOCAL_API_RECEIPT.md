# LT-25 回执：Local API offline 修复 + Web UI 中文化与字体放大

- 任务：LT-25（紧急优先，先于 LT-24 后续步骤执行）
- 日期：2026-12-23（Asia/Shanghai）
- 状态：**完成（COMPLETE）**
- 范围：仅修复后端启动状态与 Web UI 展示/字体/构建/回归；未改后端语义、枚举原值、设备/回放平台源码，未触碰 emulator-5554，未运行云设备。

## 1. Local API offline 修复与启动状态

- 排查：检查时 `127.0.0.1:8000` 无监听、无 `api.py` python 进程；`.runs.llm-tr-backend.lock` 只是进程退出后 OS 锁已自动释放的遗留元数据，不是阻塞原因。
- 处置：使用项目既有安全配置来源启动本地后端；凭据来源已核实存在且字段完整，但按安全要求不回显 provider 条目名、key、endpoint。
- 实际启动参数（provider 条目名隐去）：

```powershell
python -X utf8 -B platform\backend\api.py --port 8000 \
  --replay-adapter local-device --allow-real-device --allow-oracle-verdict \
  --reduction-adapter real-model --allow-real-reduction \
  --reduction-config-source providers-file \
  --reduction-provider <REDACTED: project-existing DeepSeek entry>
```

- 进程与监听：PID **145132**（python.exe，启动于 2026-12-23 10:43:50），监听 **127.0.0.1:8000**；验收后仍在运行，**任务结束未停服**。
- `/api/health`：`status=ok`、`service=llm-tr-backend`、`service_version=0.4.0`、`mock_only=false`、`real_model_called=false`（空闲态）、`web_dist_mounted=true`、`read_only=false`。
- 当前 reducer 模式：
  - 默认模式：`mock`（默认语义未变）。
  - 可用模式：`mock`、`real-model`；真实模型已显式 opt-in：`reduction_adapter=real-model`、`model=deepseek-chat`、`reduction_real_model_enabled=true`、`reduction_per_run_selectable=true`。
  - 约束：仅 DeepSeek（deepseek-chat），未配置/未调用 Qwen；单次运行仍需显式选择 `real-model`，失败不静默回退 mock。
- 前端状态：浏览器实测页面显示「在线（ONLINE）」、无「API 离线（API OFFLINE）」通知；见 `lt25_e2e_assertions.json` 的 `checks.backend_online_in_ui.ok=true` 与截图 `lt25_upload_1440_full.png` / `lt25_upload_390_full.png`。
- 安全核查：后端临时 stdout/stderr 未检出 `api_key`/密钥/凭据路径标记；仓库、证据、回执均未写入 provider 条目名、key、endpoint。

## 2. Web UI 中文化与字体放大

- 用户可见页面标题、导航、字段名、状态/结论徽标、按钮、表头、校验项、说明文案统一为「中文（English）」格式；技术原值、路径、哈希、ID、文件名保持原样。
- 示例：上传（Upload）、运行列表（Runs）、运行账本（Runs Ledger）、运行详情（Run Details）、状态（Status）、目标复现（Target Reproduced）/目标违规（Target Violation）、回放未执行（Replay Not Executed）、上传 .zip 并创建运行（Upload .zip and Create Run）、本地 API（Local API）、在线（ONLINE）。
- 全局移除可见文案的 `text-transform: uppercase` 强制大写，保留中英混合写法与原技术英文 token。
- 字体整体放大（含正文、表头、状态徽标、辅助说明、移动端）：`font-size` 统一上调并设置最小可读字号；实测 `.lead=18px`、`.card__label=14px`、`.pill=14px`、`.btn=14px`、`.mini-note=15px`，移动端最小实测 **14px**（原多为 8–13px）。
- 响应式修复：通知条长文安全换行、列表头部/汇总在窄屏纵向布局、详情 kv-row 窄屏堆叠、pipeline 徽标移动端换行、mock-banner 提示换行；**1440 / 390 / 360 全页面横向溢出均为 0**。
- 后端语义/字段枚举原值未改；前端无 i18n 映射层，中英对照直接落在展示文案与本地错误提示。
- 修改文件（均已 `.bak_lt25_pre_20261223` + SHA-256/MD5 备份，清单见备份记录）：
  - `web/src/App.vue`、`web/src/components/ConsoleHeader.vue`、`web/src/components/StatePanel.vue`
  - `web/src/pages/index/index.vue`、`web/src/pages/runs/index.vue`、`web/src/pages/runs/detail.vue`
  - `web/src/api/client.js`、`web/src/utils/format.js`、`web/src/utils/replay.js`、`web/src/pages.json`、`web/src/manifest.json`、`web/index.html`
  - `web/tests/replay.test.mjs`、`tests/test_web_lt14.py`、`tests/test_web_lt15e.py`、`tests/test_web_lt17b.py`（更新回归断言与基线引用）
- 备份旧 dist：`web/dist.bak_lt25_pre_20261223_dist/`（16 文件）。

## 3. 构建、测试与截图验收

- 重建：`cd web && npm run build`，退出码 0；`web/dist` 16 文件，指纹 `99536e4eff0496d6e29616302aa47c448ab6387ad7d8aba9cf90ed74bc66e0b3`（见 `lt25_build_record.json`）。
- 前端 Node 单测：`node --test tests/reducer.test.mjs tests/replay.test.mjs` → **16 passed / 0 failed**。
- Web Python 回归：`python -m unittest discover -s tests -p 'test_web*.py'` → **43 tests OK**（0 fail / 0 error）。
- 后端平台回归：`python -m unittest discover -s tests -p 'test_platform_*.py'` → **201 tests OK**（0 fail / 0 error）。
- 浏览器验收：`lt25_capture.mjs`（1440x900、390x844、360x800）→ `passed=true`；上传、运行列表、运行详情三页全视口**横向溢出 0px**；中英标签校验全过；`page_errors=[]`、`console_errors=[]`；后端在线 UI 校验通过。
- 截图（`web/docs/verify/`）：
  - 上传：`lt25_upload_1440_full.png`、`lt25_upload_390_full.png`、`lt25_upload_360_full.png`（另有 `_crop_top.png` 局部验收图）
  - 运行列表：`lt25_runs_1440_full.png`、`lt25_runs_390_full.png`、`lt25_runs_360_full.png`
  - 运行详情：`lt25_run_detail_1440_top.png`/`_full.png`、`lt25_run_detail_390_top.png`/`_full.png`、`lt25_run_detail_360_top.png`/`_full.png`
- 验收断言：`web/docs/verify/lt25_e2e_assertions.json`（含每个场景字号、横向溢出、中英标签与在线状态）；回归摘要：`web/docs/verify/lt25_regression.json`。

## 4. 证据与基线路径

- 启动状态：`web/docs/verify/lt25_startup_status.json`（PID/监听/健康摘要/脱敏启动参数/安全说明）
- 哈希基线：`web/docs/verify/lt25_file_hashes.json`（schema `llm-tr-lt25-file-hashes-1`，revision 5；历史 LT-14/LT-17/LT-15E/LT-WO-17B/LT-22 基线保持只读不变）
- 备份记录：`web/docs/verify/lt25_backup_record.json`；证据清单：`experiments/lt25_ui_work/LT25_EVIDENCE_MANIFEST.json`
- 构建记录/日志：`web/docs/verify/lt25_build_record.json`、`experiments/lt25_ui_work/build_lt25.log`
- 测试日志：`experiments/lt25_ui_work/web_tests_before_baseline.log`（历史对照）、`web_tests_after_baseline.log`、`backend_tests_lt25.log`
- 截图与验收脚本：`web/docs/verify/lt25_capture.mjs`、`web/docs/verify/lt25_e2e_assertions.json`、`web/docs/verify/lt25_*.png`

## 5. 保留项与边界核验

- LT-24 既有工作完整保留：`experiments/omni938_lt24_v1/`、`Kea2\LLM_TR\omni938_lt24_v1\`、`omni938_lt24_recording/` 等未修改；未继续执行 LT-24 平台源码改造或回放。
- 历史 runs、历史报告、旧冻结清单、LT-23 证据只读未改；仅新增 `lt25_*` 文件并更新 LT25 当前基线与经授权的 Web/测试文件。
- emulator-5554 未触碰；未运行云设备；LT-25 未执行 adb/设备/Replay 操作。
- 后端保持在线：`http://127.0.0.1:8000/api/health` 正常，PID 145132 仍在监听；任务结束不主动停服。

---
回执生成时间：2026-12-23（Asia/Shanghai）；所有文件哈希可在 `lt25_file_hashes.json` / `LT25_EVIDENCE_MANIFEST.json` 核验。
