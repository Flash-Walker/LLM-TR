# LT-25B 回执：Web UI 桌面布局根因修复与选择性双语重做

- 任务：LT-25B（LT-25 桌面布局驳回后的返工）
- 日期：2026-12-23
- 结论：**通过**。1440 / 1920 桌面端根因布局已修复，390 / 360 移动端保持零横向溢出；选择性双语按「中文为主、技术字段与状态徽标选择性双语」重做；真实浏览器四视口验收 58/58 通过，Web Python 43/43、Node 16/16、平台后端 201/201 回归通过；本地后端保持 `127.0.0.1:8000` 在线，仅配置 DeepSeek，未触碰 5554 与云设备。
- 基线：`web/docs/verify/lt25_file_hashes.json` 已从 LT-25 revision 5 升级为 **LT-25B revision 6**（481 entries，0 mismatch）；旧基线备份 `web/docs/verify/lt25_file_hashes.json.bak_lt25b_pre_20261223`（SHA-256 `10b4937de3fec04449d70665e881b950c9cb05a99b0a9a9c7d72b39884181e92`）。

## 1. 驳回问题与根因定位

LT-25 截图（1440）显示：主内容被压成左侧约 400px 窄列、右侧大片空白、本地 API 健康卡掉到右下、主标题中英括号逐行拆开、导航 `01 上传 (Upload)` 换行压到品牌副标题附近、说明文字与健康卡内容短行堆叠。

真实渲染诊断确认的根因：

1. `.hero` 为 flex 行布局，`.api-card { flex: 0 0 366px }`，但 flex 子项默认 `min-width: auto`。健康卡内的超长 `launch_options` 文本产生约 750px 的 min-content 宽度，强行撑大 `.api-card` 并把 `.hero__copy` 挤压到约 332px；这是「窄列 + 健康卡掉落」的根因。
2. uni-app H5 的 `uni-text` 默认 `white-space: pre-line` 覆盖了导航继承的 `nowrap`，导致 `nav__label` 实际折成两行（高约 42px），挤压品牌副标题区域。
3. LT-25 把大量「中文（English）」括号硬套到标题、正文说明和导航，旧标题 58/42px 与双语标题行在桌面和移动端都造成过度断行与视觉噪音。

## 2. LT-25B 修复内容

### 2.1 全局（`web/src/App.vue`）

- 增加 `uni-text { white-space: normal; }`，修复 uni-app H5 默认 `pre-line` 对导航与卡片内文本的干扰。
- `.shell` 与顶栏宽度统一 `max-width: 1280px`、padding 32px；桌面 1440/1920 下 `shell` 宽 1280px。
- 正文 `.lead` 18px、max-width 780px、`line-height: 1.75`、`overflow-wrap: break-word`、`word-break: normal`、`line-break: strict`；避免把中文标点甩到下一行行首，也避免英文长词被逐字拆碎。
- `.lead .mono` 16px，错误码整体等宽排版。
- `.display-title` 降至 42/34px（移动 28/30px 区间），新增小号次级英文 `.title-en`（15px，移动 14px）；`.card__title` 26/23px。

### 2.2 顶部导航（`web/src/components/ConsoleHeader.vue`）

- 品牌副标题改为 `轨迹验证台`；导航使用自然中文 `01 上传`、`02 运行列表`。
- `.nav__item` / `.nav__label` 强制 `nowrap` 且不收缩；品牌区与导航间距固定（`margin-left: auto`、`gap: 24px`），消除导航换行与品牌区挤压。
- 右侧标签为 `本地 API · 回放与 Oracle` 加小号次级 `REPLAY & ORACLE`（保留兼容标记）；≤1080 隐藏右侧 tag，≤720 隐藏品牌副标题。

### 2.3 上传页（`web/src/pages/index/index.vue`）

- `.hero` 改为 CSS Grid `minmax(0, 1fr) 380px`，`gap: 44px`，`align-items: start`，≤1020 单列；实测 1440/1920 下 `.hero__copy` 宽 **792px**、`.api-card` 宽 **380px**，健康卡与主内容顶部并排（y 均为 131），不再掉到右下。
- 主标题改为自然中文 `上传 Trace 包，创建离线运行。`（单行高 48px，360 下自然断为两行），下方仅保留小号英文副标题 `Upload Trace Package · Create Offline Run`；不再在主标题里堆括号英文。
- 说明文案、上传按钮、流程提示全部改为自然中文；技术错误码、状态与字段名保留必要英文。
- 健康卡重构为紧凑 `.api-card__grid` / `.api-card__row` 两列键值栅格，字段名选择性双语：`服务（service）`、`适配器（adapter）`、`Reducer（reducer）`、`回放与 Oracle（replay / oracle）`、`启动选项（launch_options）`；不再直接倾倒超长 JSON。卡片显示 `模型调用（real_model_called）`、上传上限、轨迹数量；`launch_options` 字符串仍保留在数据层供契约测试。卡片高度由约 814px 压缩到约 484px（验收阈值 ≤560px），移动端 360 高 544px，label/value 上下堆叠。
- 调试卡保留 `调试 / 次要入口` 标题，English `DEBUG / SECONDARY` 仅作 13px 小号次级文字，兼顾历史契约测试与界面层级。

### 2.4 运行列表（`web/src/pages/runs/index.vue`）

- `.runs-head` 改为 Grid `minmax(0, 1fr) 460px`，≤1020 单列；标题 `运行账本` + 小号 `Runs Ledger`。
- 汇总、按钮、通知、数据来源改为自然中文；状态/结论徽标与键名选择性保留双语（例如 `已上传包（UPLOADED PACKAGE）`、`回放未执行`、`模拟候选`、`校验通过/失败`、`Oracle 判定`、`目标复现（target）`）。1440/1920 与 390/360 列表行宽正常。

### 2.5 运行详情（`web/src/pages/runs/detail.vue`）

- `.detail-head` 改为 Grid `minmax(0, 1fr) auto`，≤1020 单列；标题 `运行详情` + 小号 `Run Details`。
- 模板和脚本中约 104 行叙述性括号英文被清理为自然中文；保护并保留技术字段、键名与徽标（`fact__k`、`kv-row__k`、`flag__k`、`meta-strip__k`、`violation-*`、pill 等），例如 `状态（status）`、`目标复现（target_reproduced）`、`已上传包（UPLOADED PACKAGE）`、`模拟运行（MOCK RUN）`。
- 详情 section 导航改为自然中文 `概览 / 图与覆盖 / 候选 / 校验 / 回放判定 / 产物`。
- `.crumb` 与 `.crumb .text-btn` 固定不收缩、`white-space: nowrap`，修复 360 下「← 运行列表」折行；`.crumb__id` 单行省略。
- 顶部 package 元信息拆成可换行的独立 `detail-meta` 片段（package_id / sha256 / source 各自不被逐字拆碎）；≤620px 收紧 eyebrow 字号与字距、头部 pills 保持整枚不折行，改善 360 阅读。
- 回放操作区文案保留并自然说明 202 入队轮询、503 `REPLAY_ADAPTER_NOT_CONFIGURED`、409 `REPLAY_ALREADY_FINISHED`、`REPLAY_RESULT_UNAVAILABLE` / `REPLAY_RESULT_INVALID` 等真实错误语义。

### 2.6 其它前端文件

- `web/src/utils/replay.js`：去除预设提示/错误/按钮中的括号英文，按钮为自然中文（如 `开始回放`）；保留 verdict/status 关键映射（`目标复现（Target Reproduced）`、`未复现（Not Reproduced）`、`未评估（Not Evaluated）` 等）；恢复 `409 REPLAY_ALREADY_FINISHED` 提示以兼容历史契约。
- `web/src/utils/format.js`：布尔值改为 `是/否`，截断提示去掉英文括号。
- `web/src/api/client.js`：错误文案去双语括号化，保留错误码。
- `web/index.html`：标题改为 `LLM-TR · 轨迹验证台`。
- `web/src/pages.json` / `web/src/manifest.json`：导航标题改为 `上传` / `运行列表` / `运行详情`（保留 `LT-22` 与 `LT-WO-17B` 标记以满足守卫测试）。
- `web/tests/replay.test.mjs`：action label 断言更新为 `开始回放`。
- `tests/test_web_api_contract.py`：最终保持**字节不变**（SHA-256 `f1ce3d93d77bd0d4eddaad894817399bc00af8e9ae0a4ca989885a016376c5c7`，与 LT-14 / LT-25 基线一致）；通过在上传页 / 运行列表恢复 `DEBUG / SECONDARY`、`UPLOADED PACKAGE` 兼容标记，避免修改历史契约测试。

## 3. 构建与 dist

- 构建命令：`cd web && npm run build`；最近一次退出码 0，`DONE Build complete.`，日志 `experiments/lt25b_ui_work/build_lt25b.log`。
- 当前 `web/dist`：16 个文件；LT-25B dist 指纹 `358e3ad810fc168ac895765577dcd87e89139587bb1844852fcf588b6e313794`；构建记录 `web/docs/verify/lt25b_build_record.json`（含 `web/index.html` 及所有当前 Web 源码/配置哈希）。
- 备份：`web/dist.bak_lt25b_pre_20261223_dist/`（16 个旧 dist 文件）；`web/docs/verify/lt25b_backup_record.json` 记录 16 个源码/测试备份（`.bak_lt25b_pre_20261223`）及旧 dist 哈希；`StatePanel.vue` 本轮未改但已备份。

## 4. 四视口真实浏览器验收

- 脚本：`web/docs/verify/lt25b_capture.mjs`（只读观测，不触发上传/回放/设备）。
- 结果文件：`web/docs/verify/lt25b_e2e_assertions.json`（schema `llm-tr-lt25b-e2e-assertions-1`）。
- 结果：**`passed=true`，58/58 checks，0 failed，18 张截图，`page_errors=[]`，`console_errors=[]`，所有场景 `horizontal_overflow_px=0`**。
- 视口：1440x900、1920x1080、390x844、360x800；场景：`upload`、`runs`、`run_detail`（`run_id=lt23_create_ds_5556_02`）。
- 关键实测：
  - 1440：`shell` x=80 w=1280；`hero` x=112 w=1216；`hero__copy` w=792；`.api-card` x=948 w=380 h=484（与 copy 顶部 y=131 对齐）；标题 h=48（单行，字号 38px）；`lead` w=780 字号 18px。
  - 1920：`shell` x=320 w=1280；`hero` x=352 w=1216；`hero__copy` w=792；`.api-card` x=1188 w=380 h=484；标题 h=48。
  - 360：`hero` x=16 w=328；标题 h=74（自然两行，字号 28px）；`.api-card` w=328 h=544（label/value 上下堆叠）；导航标签 `navLabelMaxHeight=21` 不换行；详情 crumb 单行。
  - 全部 12 个场景横向溢出 0，最小移动端字号 ≥14px，`.lead` 18px、`.pill`/`.card__label` 14px。
- 偶发说明：一次重跑中出现 `ERR_NO_BUFFER_SPACE` 控制台错误，判为环境瞬时资源问题；随后干净重跑 58/58、0 error，并最终再次重建 + 重跑保持全绿。
- 四视口 `upload` 桌面全屏截图已按尺寸对比并人工目视；`lt25b_upload_1440_full.png` 与 `lt25b_upload_1920_full.png` 均为宽屏正常栅格，无左侧窄列与右侧大片空白。

### 4.1 目视复核记录（已查看的最终截图）

- 已查看司令部提供的旧版驳回截图（ClipboardTemp）与最终 `lt25b_upload_1440_top/full.png`、`lt25b_upload_1920_top/full.png`：主内容与健康卡左右并排，标题中文主行 + 小号英文副标题，无括号英文标题折行。
- 已查看 `lt25b_upload_390_full.png`、`lt25b_upload_360_full.png`、最终裁剪 `lt25b_upload_360_top.png`：360 标题自然断为「上传 Trace 包，/ 创建离线运行。」；说明正文行宽正常；错误码 `REPLAY_ADAPTER_NOT_CONFIGURED，` 与逗号保持同段，不再出现行首孤立逗号；API 健康卡标签与 pill 分两行且各自不折行，键值清晰。
- 已查看 `lt25b_runs_1440_full.png`、`lt25b_runs_1920_full.png`、`lt25b_runs_360_full.png` / `lt25b_runs_360_top.png`、`lt25b_runs_390_top.png`：运行账本标题、汇总、真实 API 数据说明、筛选与列表行宽正常；360 顶部汇总与说明无溢出。
- 已查看 `lt25b_run_detail_1440_top.png`、`lt25b_run_detail_360_top.png` 及 390 版本：1440 头部左右栅格清晰、右侧状态徽标成列；360 crumb `← 运行列表 RUN / lt23_…` 单行不折行，package_id / sha256 / source 分片段换行且不被逐字拆碎，pills 完整不折行，标题 `运行详情` + 小号 `Run Details`。
- 所有 18 张正式截图 + 3 张顶部裁剪证据均位于 `web/docs/verify/lt25b_*.png`，哈希已纳入 revision 6 基线并在 `web/docs/verify/LT25B_EVIDENCE_MANIFEST.json` 中列明。

## 5. 回归测试

| 测试套件 | 命令 | 结果 | 日志 |
|---|---|---|---|
| Node 前端单测 | `node --test tests/reducer.test.mjs tests/replay.test.mjs` | 16 pass / 0 fail | `experiments/lt25b_ui_work/node_tests_lt25b_final.log` |
| Web Python 回归 | `python -m unittest discover -s tests -p 'test_web*.py'` | 43 tests OK（0 fail / 0 error） | `experiments/lt25b_ui_work/web_tests_after_baseline.log` |
| 平台后端回归 | `python -m unittest discover -s tests -p 'test_platform_*.py'` | 201 tests OK（0 fail / 0 error） | `experiments/lt25b_ui_work/backend_tests_lt25b_final.log` |
| 浏览器验收 | `node web/docs/verify/lt25b_capture.mjs` | 58/58 checks，18 截图，0 error | `web/docs/verify/lt25b_e2e_assertions.json` |

守卫测试适配说明：

- `tests/test_web_lt14.py`、`test_web_lt15e.py`、`test_web_lt17b.py` 的当前基线版本断言由 revision 5 更新为 **revision 6**。
- `test_web_lt17b.py` 的旧 `.api-card__meta` / `white-space: pre-line` 标记检查已适配为 LT-25B 的 `.api-card__grid` / `.api-card__row` 结构；构建输入检查指向 `lt25b_build_record.json`。
- 历史 `lt14_file_hashes.json`、`lt17_file_hashes.json`、`lt15e_file_hashes.json`、`lt17b_file_hashes.json`、`verification.md` 保持字节不变；`tests/test_web_api_contract.py` 保持字节不变。
- 回归摘要：`web/docs/verify/lt25b_regression.json`。

## 6. 后端在线与边界

- 本地后端继续运行：PID **145132**，监听 **127.0.0.1:8000**（`Get-NetTCPConnection` 确认），`GET /api/health` 返回 `status=ok`、`service=llm-tr-backend`、`service_version=0.4.0`。LT-25B 整个过程未重启、未停服。
- Reduction 配置：`reduction_adapter.kind=real-model`、`model=deepseek-chat`、`mock=false`，仅 DeepSeek opt-in；默认模式仍为 `mock`；无 Qwen；健康快照 `real_model_called=false`。provider 条目名、key、endpoint 从未写入本回执或任何记录/回复（启动命令中以 `<REDACTED>` 表示）。
- 回放适配器：`device-subprocess`（v8.1）已配置但本任务**未触发回放、未启动设备、未触碰 5554**；`oracle_verdict_enabled=true`、`mock_accepts_oracle_verdict=false`。
- 历史 runs / 报告 / 冻结清单只读未改；LT-25 的旧回执与旧截图原路径保留（`platform/LT-25_UI_LOCAL_API_RECEIPT.md`、`web/docs/verify/lt25_*`）。
- 截图与验收只通过浏览器做只读 GET 观测；未新增 run、未改写 run 产物。
- 启动状态记录：`web/docs/verify/lt25b_startup_status.json`。

## 7. 基线与证据

- 当前基线：`web/docs/verify/lt25_file_hashes.json`，schema `llm-tr-lt25-file-hashes-1`，task `LT-25B`，revision **6**，共 **481** entries，0 mismatch；覆盖历史路径、LT-25B 源码/测试/16 文件新 dist/新备份/新证据，排除运行中的 `.runs.llm-tr-backend.lock`。
- 备份：`web/docs/verify/lt25_file_hashes.json.bak_lt25b_pre_20261223`；`web/dist.bak_lt25b_pre_20261223_dist/`（16 文件）；16 个源码/测试 `.bak_lt25b_pre_20261223`。
- 证据清单：`web/docs/verify/LT25B_EVIDENCE_MANIFEST.json`（列明 build/backup/startup/regression/assertions/capture/receipt 与 21 张截图的 SHA-256）。
- 工作目录：`D:\KEA\LLM-TR\experiments\lt25b_ui_work\`（构建、测试日志与脚本）。

## 8. 交付判定

- [x] 1440/1920 桌面根因布局修复：主内容 792px + 健康卡 380px 并排，零横向溢出
- [x] 390/360 移动端零横向溢出、标题/正文/健康卡/详情可读，crumb 无折行与标点孤行修复
- [x] 选择性双语：普通标题/正文/导航/按钮/提示语自然中文；英文仅品牌/小号次级与技术字段/状态徽标
- [x] 四视口真实浏览器截图与人工目视复核
- [x] 构建记录、备份记录、回归摘要、启动状态、证据清单、回执、revision 6 基线全部更新
- [x] 后端 `127.0.0.1:8000` 在线，仅 DeepSeek，5554 未触碰，历史只读保留

LT-25B **完成**。