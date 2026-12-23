# LT-26 回执：运行详情页顶部快速跳转滚动高亮（scroll-spy）根因修复

- 任务：LT-26
- 日期：2026-12-23
- 结论：**通过**。运行详情页顶部快速跳转导航已从「仅点击时赋值、无滚动监听」修复为基于吸顶导航底部 + 18px 阅读线的完整 scroll-spy；01–06 正滚/反滚/点击跳转/快速滚动/窗口缩放/带 hash 进入/刷新均高亮准确，末节 06 也能正确高亮；active 样式可读性、点击后不被 sticky 导航遮挡、移动端 active 按钮自动滚入可视区均已验证。
- 验收：真实浏览器 1440x900 与 390x844，**61/61 checks 通过，4 张截图，0 page/console errors**；Node 16/16、Web Python 43/43、平台后端 201/201 全通过。
- 基线：`web/docs/verify/lt25_file_hashes.json` 已从 LT-25B revision 6 升级为 **LT-26 revision 7**（514 entries，0 mismatch）；旧基线备份 `web/docs/verify/lt25_file_hashes.json.bak_lt26_pre_20261223`（SHA-256 `b59742c99099683cabfd76563ef7e355990ee8732dc96f626fe9e564cd12c4f7`）。
- 后端：保持 `127.0.0.1:8000` 在线（PID 145132），未重启停服，仅 DeepSeek，不触碰 5554，不改历史证据。

## 1. 司令部截图问题与根因

司令部截图 `C:\Users\Lenovo\AppData\Local\Doubao\User Data\ClipboardTemp\e45acbc7-1f77-4517-af12-94d502a40432.png`：页面已经滚到第 4 节「校验」（04 / 校验标题在顶部），但顶部快速跳转仍高亮「03 候选」。

根因定位（`web/src/pages/runs/detail.vue`）：

1. `activeSection` 只在点击按钮 `scrollToSection(id)` 时被赋值，**没有任何 scroll / resize / hash 监听，也没有阅读线计算**。一旦点击过「03 候选」，active 就固定停留在 `candidate`，继续滚动读到 04、05、06 都不会更新。
2. 点击跳转原偏移是硬编码 `-66`，没有与 `.section-nav` 实际吸顶高度联动；移动端 / 缩放后可能遮挡标题。
3. 原 CSS `scroll-margin-top: 64px` 与点击偏移均未按吸顶导航高度动态计算。
4. 移动端 `.section-nav` 是横向滚动容器，切到 05 / 06 时 active 按钮可能不在可视区；原实现不会自动滚入。

## 2. LT-26 修复内容（`web/src/pages/runs/detail.vue`）

### 2.1 阅读线 scroll-spy 逻辑

- 新增 `SECTION_SPY_OFFSET = 18`、`SECTION_SPY_TOLERANCE = 1`、`SECTION_SPY_BOTTOM_EPSILON = 4`。
- 阅读线基准：`getSectionSpyLine() = ceil(.section-nav 实际高度) + 18px`。吸顶导航高度不是写死值，而是读取 `.section-nav` 的 `getBoundingClientRect().height`（实测桌面 50px、移动端 48px，因此阅读线分别为 68px / 66px）。
- `computeActiveSection()`：按 01–06 顺序扫描所有节，取**最后一个 `getBoundingClientRect().top <= 阅读线 + 1px` 的章节**作为当前章节；若页面已滚到底部（`innerHeight + scrollY >= scrollHeight - 4`），强制高亮最后一节 `artifacts`，保证末节也能正确高亮。计算只在 active 变化时更新状态与横向滚动，避免抖动。
- `scheduleSectionSpy()`：`requestAnimationFrame` 节流；`startSectionSpy()` 绑定 `scroll`（passive）、`resize`、`orientationchange`、`hashchange` 监听；`stopSectionSpy()` 在 `resetContent`、`onHide`、`onUnload` 清理监听与 rAF。
- 数据加载完成后在 `loadRun()` 的 `finally` 中 `nextTick` 启动 scroll-spy；`onShow` 在页面恢复可见时重算；加载失败时停止监听。
- 正滚、反滚、快速滚动、点击跳转统一使用同一 `computeActiveSection()`，不再依赖上一次点击状态。

### 2.2 点击跳转与 sticky 导航安全偏移

- `scrollToSection(id, behavior='smooth')`：
  - 立即设置 `activeSection = id`，并调用 `ensureActiveTabVisible(id)`；
  - 计算 `top = round(targetTop + scrollY - (navHeight + 18))`，使目标章节标题落在吸顶导航底部下方 **18px**；
  - 支持 `prefers-reduced-motion` 降级为 `auto`；自动跳转（初始 hash / hashchange）使用 `auto` 避免测试与首屏动画竞争；
  - 滚动后调用 `scheduleSectionSpy()`，普通滚动事件持续同步，最终位置通过同一规则收敛到目标节。
- CSS `.section { scroll-margin-top: 76px; }` 与动态偏移保持一致余量，原生锚点定位也不被遮挡。

### 2.3 刷新 / 带 hash 进入 / 深链

- `resolveRequestedSection(options)` 支持：
  - `onLoad` 的 `options.section`；
  - `location.search` 的 `?section=`；
  - hash 路由查询串（如 `/#/pages/runs/detail?id=<run_id>&section=validation`）；
  - 尾部 hash 片段（如 `#/pages/runs/detail?id=<run_id>#validation` 或 `#validation`）。
- 数据渲染完成后通过 `applyInitialSectionRequest()` 自动滚动到目标章节并立即重算 active；新增 `hashchange` 监听处理同文档 hash 变化（例如从 `&section=validation` 切换到 `&section=artifacts`）。
- 刷新保持 URL 中的 `section`，重新加载后仍定位并高亮目标章节。

### 2.4 active 样式可读性与移动端可见性

- 模板按钮新增 `:data-section-id="section.id"` 与 `:aria-current="activeSection === section.id ? 'location' : null"`；始终只有一个 active。
- `.section-tab` 增加 `cursor: pointer` 与 `:focus-visible` 2px 琥珀色 outline。
- `.section-tab--active`：深墨底 `#18222c`、文字 `#fffaf0`、`font-weight: 700`、底部 2px 轻阴影；编号色 `#ffd28c`。实测主文字对比度 **15.48:1**、编号对比度 **11.39:1**，均远高于 WCAG AA 4.5:1。
- `ensureActiveTabVisible(id)`：当 active tab 超出 `.section-nav` 横向可视区时自动水平滚入居中；390 移动端点击 05 / 06 时 `navScrollLeft=190`，active 按钮完整可见。

## 3. 真实浏览器验收

- 脚本：`web/docs/verify/lt26_scrollspy_capture.mjs`（只读观测；只写 `lt26_*`）。
- 结果：`web/docs/verify/lt26_scrollspy_assertions.json`（schema `llm-tr-lt26-scrollspy-assertions-1`）。
- 结果摘要：**`passed=true`，61/61 checks，0 failed，4 张截图，`page_errors=[]`、`console_errors=[]`**。
- 视口：**1440x900 桌面** 与 **390x844 移动端**；运行对象 `lt23_create_ds_5556_02`。
- 覆盖项目：
  1. **正滚 01→06**：逐节把节标题滚到阅读线，6/6 节 active 与目标一致；1440 每节标题 top=68（navBottom=50，gap=18），390 每节 top=66（navBottom=48，gap=18）。
  2. **反滚 06→01**：逐节反向滚动，6/6 节 active 一致，无滞后。
  3. **模拟点击 01–06**：逐个点击顶部按钮并等待平滑滚动稳定，6/6 目标节与 active 一致，标题 gap=18 不被 sticky 遮挡；390 下 active tab 全部在 `.section-nav` 可视区内（`activeVisibleInNav=true`）。
  4. **快速滚动 / 跳跃**：直接滚到底部 → active `artifacts` 且 `atBottom=true`；直接回顶 → `overview`；跨多节跳转到 `replay` → active `replay` 且对齐。
  5. **窗口缩放**：1440 定位 04 后缩放到 1180x800，active 仍 `validation` 且标题 gap 在 8–32px；恢复 1440 保持；390 定位 04 后缩放到 360x800，active 仍 `validation`，恢复 390 保持。
  6. **刷新 / 带 hash 进入**：打开 `...&section=validation`，首屏自动定位 04 且 active=`validation`；`page.reload()` 后仍为 `validation`；切换到 `...&section=artifacts` 后 active=`artifacts` 且对齐；390 / 1440 均通过。
  7. **active 样式**：主文字对比度 15.48:1、编号 11.39:1、`fontWeight=700`、`aria-current=location`、仅 1 个 active。

### 3.1 目视复核记录

- 已查看 `lt26_detail_1440_validation.png`：顶部导航 `04 校验` 为深色 active 胶囊，`04 / 校验` 标题位于导航下方，与司令部驳回截图同一阅读位置但高亮已正确。
- 已查看 `lt26_detail_390_validation.png`：390 下 `04 校验` active 按钮完整可见，标题与卡片未被 sticky 导航遮挡。
- 已查看 `lt26_detail_390_artifacts.png`：390 下滚动到末节时 `06 产物` active 且自动滚入可视区，标题 `请求与产物` 可见，说明末节高亮与移动端横向导航联动正常。
- 另已生成 `lt26_detail_1440_artifacts.png` 作为桌面末节 active 证据。

## 4. 构建与回归

| 项目 | 命令 | 结果 | 日志/证据 |
|---|---|---|---|
| 构建 | `cd web && npm run build` | 成功，16 文件 dist，指纹 `1334a0d5a3bdb6cde95f6f7c325d222ee9c44f65c2e4f43c355d61a672d3f878` | `experiments/lt26_ui_work/build_lt26.log`、`web/docs/verify/lt26_build_record.json` |
| 浏览器验收 | `node web/docs/verify/lt26_scrollspy_capture.mjs` | 61/61 checks，4 截图，0 error | `web/docs/verify/lt26_scrollspy_assertions.json` |
| Node 单测 | `node --test tests/reducer.test.mjs tests/replay.test.mjs` | 16 pass / 0 fail | `experiments/lt26_ui_work/node_tests_lt26_final.log` |
| Web Python | `python -m unittest discover -s tests -p 'test_web*.py'` | 43 tests OK（0 fail / 0 error） | `experiments/lt26_ui_work/web_tests_after_baseline.log` |
| 平台后端 | `python -m unittest discover -s tests -p 'test_platform_*.py'` | 201 tests OK（0 fail / 0 error） | `experiments/lt26_ui_work/backend_tests_lt26_final.log` |

守卫测试适配：`tests/test_web_lt14.py`、`test_web_lt15e.py`、`test_web_lt17b.py` 的当前基线版本断言由 revision 6 更新为 **revision 7**；历史 `lt14/lt17/lt15e/lt17b` manifest 与 `verification.md` 保持字节不变；`tests/test_web_api_contract.py` 保持字节不变（SHA-256 `f1ce3d93d77bd0d4eddaad894817399bc00af8e9ae0a4ca989885a016376c5c7`）。

## 5. 备份、基线与边界

- 改动前备份（`.bak_lt26_pre_20261223`）：`web/src/pages/runs/detail.vue`、`tests/test_web_lt14.py`、`tests/test_web_lt15e.py`、`tests/test_web_lt17b.py`；记录 `web/docs/verify/lt26_backup_record.json`（含 SHA-256/MD5/bytes）。
- 基线前备份：`web/docs/verify/lt25_file_hashes.json.bak_lt26_pre_20261223`；旧 dist 备份 `web/dist.bak_lt26_pre_20261223_dist/`（16 文件）。
- 当前基线：`web/docs/verify/lt25_file_hashes.json`，schema `llm-tr-lt25-file-hashes-1`，task `LT-26`，revision **7**，**514 entries，0 mismatch**；覆盖新 dist、LT-26 源码/测试备份、4 张新截图与 LT-26 记录，排除运行中的 `.runs.llm-tr-backend.lock`。
- 历史证据只读保留：LT-25/LT-25B 的 manifests/断言/截图/回执原路径未改；LT-26 新证据全部使用 `lt26_*` 前缀（回执 `platform/LT-26_SCROLLSPY_RECEIPT.md`）。
- 证据清单：`web/docs/verify/LT26_EVIDENCE_MANIFEST.json`；回归摘要：`web/docs/verify/lt26_regression.json`；启动状态：`web/docs/verify/lt26_startup_status.json`。
- 后端状态：PID **145132** 监听 **127.0.0.1:8000**，`GET /api/health` 返回 `ok / 0.4.0`；reduction 为 `real-model / deepseek-chat`，默认仍为 `mock`，`real_model_called=false`；provider 条目名/key/endpoint 未写入任何文件或回复。
- 边界：未修改平台后端/回放/设备代码；未启动设备、未触发回放、未触碰 5554；未改写历史 runs/报告/旧证据；浏览器验收仅做只读 GET 观测。

## 6. 完成判定

- [x] 根因修复 scroll-spy：阅读线 = 吸顶导航高度 + 18px，01–06 正滚/反滚/点击/快速滚动/缩放/hash/刷新全场景准确高亮
- [x] 末节 06 正确高亮（含底部兜底与深链）
- [x] active 样式可读性（对比度 15.48:1 / 11.39:1）、focus-visible、aria-current、移动端自动滚入可视区
- [x] 点击定位不被 sticky 导航遮挡（标题 gap=18px）
- [x] 真实浏览器 1440 + 390 验收 61/61，通过并目视复核
- [x] dist 重建、备份、回归、证据清单、revision 7 基线与回执更新
- [x] 后端 `127.0.0.1:8000` 在线、仅 DeepSeek、5554 未触碰、历史证据只读

LT-26 **完成**。