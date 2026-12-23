# LT-22 回执：Web UI reducer 模式展示 + 按 run 选择（fail-closed）

- **任务**：LT-22（延续 LT-21 上下文；仍只允许 DeepSeek，不接 Qwen；不改历史 `runs/5554`）
- **结论**：**PASS**。健康/上传/运行详情均清晰展示当前 reducer 模式（mock / real-model / 模型名）；新增按 run 显式选择 reducer 模式，默认 `mock` 不变；后端未 opt-in 时请求 `real-model` 在创建 run 目录前 fail-closed（400 `REAL_REDUCTION_NOT_AUTHORIZED`）；后端 opt-in 时显式选择 `real-model` 且失败不静默回退 mock；provider 条目名/凭据/base_url/Authorization 不进入前端、health、request.json、manifest 与 runs。旧 v2 报告与旧冻结清单未修改；历史 runs 未修改。
- **本轮未做新的真实 run / 设备操作**：只复用 LT-21 v4 证据做只读 UI 展示验收，只读 GET 访问 8000 后端 + headless Edge 渲染；未启动 emulator/5554，未改写 `runs/lt21_real_ds_5556_*`。

## 1. 后端改动（按 run 选择 reducer，默认 mock）

- `platform/backend/run_service.py`
  - `CreateRunInput.reduction_adapter: Optional[str] = None`。
  - 新增 `reduction_view_from_manifest(manifest)`：新 manifest 读 `manifest["reduction"]`；LT-21 历史 manifest 无该块时从 `mock` / `candidate.adapter` 推导（`selection="legacy"`），返回 `{requested, effective, selection, mock, model, label}`；label 形如 `mock` 或 `real-model · deepseek-chat`，不暴露 provider 条目名。
  - `create_run` 在加锁与建 run 目录**之前**解析：
    - 省略 → `requested="mock"`、`selection="default"`；
    - 仅接受 `mock` / `real-model`，否则 `INVALID_REDUCTION_ADAPTER`（400）；
    - `real_available = configured_real and allow_real_reduction`；请求 `real-model` 但不可用 → `REAL_REDUCTION_NOT_AUTHORIZED`（400，details 含 `requested_reduction_adapter` / `real_reduction_available` / `default_reduction_adapter` / `hint`），**不创建 run 目录、不落产物**；
    - mock 选择：若注入的是 mock adapter（`is_mock=True`，如测试 StubAdapter）仍使用它；否则传 `None` 用内置 mock（真实 adapter 永不被用于 mock run）。
  - `request.json` 增顶层 `reduction_adapter` 与 `server_resolved.{reduction_adapter,reduction_selection,reduction_default,reduction_model}`；`manifest["reduction"]={requested,effective,selection,default:"mock",model,real_reduction_available}`；`reducer.run_reducer(adapter=..., adapter_name=..., allow_real_model=bool(real_reduction))`。
  - `describe()` 增 `reduction_mode_default="mock"`、`reduction_real_model_available`、`reduction_modes_available`（`["mock"]` 或 `["mock","real-model"]`）、`reduction_per_run_selectable=True`、`reduction_selection_policy`。
  - `_summary` 与 `get_run` 返回新增 `reduction: reduction_view_from_manifest(manifest)`。
- `platform/backend/api.py`
  - `CreateRunRequest.reduction_adapter: Optional[Literal["mock","real-model"]] = None`（非法值 API 层 422）；handler 透传；API docstring 增 LT-22 说明。
  - 错误体形状：`{"detail":{"code","message","run_id","package_id","details"}}`。
- `platform/backend/README.md`：追加 §13.10 LT-22 说明（默认 mock；显式选择；fail-closed；无静默回退；provider 脱敏）。
- 测试同步：`tests/test_platform_lt16a_llm_adapter.py`、`tests/test_platform_lt21_real_reduction.py` 中真实 create_run 用例改为显式 `reduction_adapter="real-model"`，no-allow 用例期望 `REAL_REDUCTION_NOT_AUTHORIZED`。
- 新增 `tests/test_platform_lt22_per_run_selection.py`（9 例）：默认省略在 opt-in 后端仍 mock 零调用；显式 mock 零调用；显式 real 走 loopback fake 并记录 selection；默认 mock 后端请求 real 400 fail-closed 且无 run 目录；service real adapter allow=False 时显式 real fail-closed 而默认 mock 仍可；HTTP 500 不回退 mock；非法值 API 422 / 服务 400；health 字段与无泄漏；legacy manifest 推导。

### 策略（无静默回退）
- 默认不变：省略 `reduction_adapter` 或传 `mock` 恒为离线 mock。
- fail-closed：后端未 opt-in（未同时给出 `--reduction-adapter real-model --allow-real-reduction` 与外部配置）时，请求 `real-model` 直接 400 `REAL_REDUCTION_NOT_AUTHORIZED`，不建 run、不落盘、不回退 mock。
- 显式 opt-in：允许显式选择 `real-model`；该 run 的真实调用失败时保持失败（如 HTTP 500），不静默回退 mock。
- 脱敏：health 仅显示 `reduction_adapter.provider="external-config"` 与模型名；provider 配置条目名、凭据、base_url、Authorization 不进入 health / request.json / manifest / artifacts / 前端 / 回执。

## 2. Web UI 改动（展示 + 按 run 选择）

- 新增 `web/src/utils/reducer.js`：`healthReducerView`、`runReducerView`、`buildRunReductionPayload`；常量 `MOCK_MODE` / `REAL_MODEL_MODE`。
- 新增 `web/tests/reducer.test.mjs`：7 个 `node:test` 用例。
- `web/src/pages/index/index.vue`
  - 健康卡片新增 `reducer: <label> · default: mock · available: ... · real_available: ... · per_run_selectable: ...`；
  - 表单新增“Reducer 模式（按本次 run 选择）”两块按钮：`mock（默认，离线）` 与 `real-model · <模型名>`（`real_available=false` 时禁用并重置回 mock）；创建 payload 始终显式发送 `reduction_adapter`（`mock` 或 `real-model`）；
  - 创建成功卡片显示 `MOCK` / `REAL-MODEL` pill、`reducer` fact 与本次 reducer 模式说明。
- `web/src/pages/runs/detail.vue`
  - 头部新增 `REDUCER · <label>` pill；
  - 概览 flags 新增 `reducer.mode` / `reducer.requested` / `reducer.selection` / `reducer.model`；
  - 05 健康卡新增 reducer mode / model / `reduction_modes_available` / `reduction_real_model_available` 与 selection policy；
  - 候选区文案按来源动态显示（非 mock 显示 `real-model · <model>` 且说明不回退 mock、见 `reducer_model_call.json`）；候选 raw panel 的 `MOCK` pill 改为按 `candidateView.mock` 动态显示 `MOCK` / `REAL-MODEL`。
- 重建 `web/dist`：`npm run build`（`uni build --outDir dist`）退出码 0；**16 文件 / 393,201 B**，指纹 `ea95785275e27d813ce98596d32bd385acef628a0aaddfb902cfe65b4de062b3`（规则：按路径排序 `path<TAB>sha256<TAB>bytes + LF` 取 SHA-256）；旧 15 文件 dist 完整备份在 `web/dist.bak_lt22_pre_20261222_dist`（指纹 `8d946646d945f839dd3febd9dfc6bbf8737896b6d84c449d2e55dc635d1b12e0`，与旧 v2 冻结一致）。新增共享 chunk `assets/reducer.ZsgFkD5g.js`。

## 3. Web 守卫基线（revision 4）

- 历史基线不可变：`web/docs/verify/lt14_file_hashes.json`、`lt17_file_hashes.json`、`lt15e_file_hashes.json`、`lt17b_file_hashes.json`（SHA-256 `ea845a80e9791430920b732eb28de2af522841bd38f94fc2a65ff10a55857635`）均保持字节不变；旧 dist 备份 `web/dist.bak_lt17b_pre_20261218_dist`、`web/dist.bak_lt22_pre_20261222_dist` 保留。
- 新增当前基线 `web/docs/verify/lt22_file_hashes.json`（schema `llm-tr-lt22-file-hashes-1`，revision 4，supersedes `web/docs/verify/lt17b_file_hashes.json`），逐条直接校验、无白名单/跳过。
- `tests/test_web_lt14.py`、`tests/test_web_lt15e.py`、`tests/test_web_lt17b.py` 升级为 revision 4：保留 LT-14/LT-17/LT-15E/LT-17B 历史不可变校验；`test_web_lt17b.py` 以“LT-17B 备份 vs LT-22 改前备份”保留 LT-17B 仅 CSS 改动的历史校验，并以当前 LT-22 源码/16 文件 dist 为新基线。
- **LT-20 既有改动的基线对齐（非 LT-22 改动）**：`platform/device/device_replay.py`（`4e62eba9…`）、`platform/device/clean_reset_binding.py`（`35920908…`）、`platform/backend/local_replay_adapter.py`（`b9de09e4…`）由更早的 LT-20/LT-20C 5556 适配修改（见 `platform/device/LT-20_5556_ADAPTATION_RECEIPT.md`）；历史 LT-15E 清单保留旧哈希，revision 4 当前基线采用其当前哈希。

## 4. 测试结果

- 后端平台套件（全部 10 个 `tests.test_platform_*` 模块，含新增 LT-22 与旧 LT-16A / LT-21 等）：**Ran 201 tests — OK**。
  - 其中旧 7 套件 150 OK + 新增 `test_platform_lt22_per_run_selection.py` 9 OK（另有本轮一并包含的 LT-21 / 其余 platform 套件）。
- 前端 Node：`node --test tests/reducer.test.mjs tests/replay.test.mjs` → **16 pass / 0 fail**（reducer 7 + replay 9）。
- Web Python 回归（`tests.test_web_lt14`、`test_web_api_contract`、`test_web_m3_package`、`test_web_lt15b`、`test_web_lt15e`、`test_web_lt17b`）：**Ran 43 tests — OK**（见 `web/docs/verify/lt22_regression.json`）。

## 5. 只读 UI 展示验收（复用 LT-21 v4 证据）

- 后端已重启加载 LT-22（PID 133452，`127.0.0.1:8000`，opt-in 命令同 LT-21，仅 DeepSeek，provider 条目名不写入产物）。
- `GET /api/health`：`reduction_mode_default="mock"`、`reduction_real_model_available=true`、`reduction_modes_available=["mock","real-model"]`、`reduction_per_run_selectable=true`、`reduction_adapter={kind:"real-model", provider:"external-config", model:"deepseek-chat", mock:false}`、`launch_options` 仅含 `reduction_adapter="real-model"` 与 `allow_real_reduction=true`。
- `GET /api/runs/lt21_real_ds_5556_v4`：`reduction={requested:"real-model", effective:"real-model", selection:"legacy", mock:false, model:"deepseek-chat", label:"real-model · deepseek-chat"}`，`mock=false`，`real_model_called=true`，`state=VERDICT`；`GET .../replay-result`：`execution_status=COMPLETED`、`oracle_status=TARGET_VIOLATION`、`target_reproduced=true`、`TITLE_TRUNCATED_PREFIX` @ `wiki_rename_tutorial_r1_v1-line-000019`。
- headless Edge 渲染（只读 GET）：
  - 上传页包含“Reducer 模式（按本次 run 选择）”、`mock（默认，离线）`、`real-model · deepseek-chat`、`per_run_selectable` 与 `reducer:` 行；默认高亮 mock；
  - v4 详情页包含 `REDUCER · real-model · deepseek-chat`、`reducer.mode/requested/selection/model`、`legacy`、`TARGET_VIOLATION`、`COMPLETED`；
  - 两个页面 DOM 均不含 `providers-file`、`external-config`、`ds2`、`FAKE-`、`Authorization`。
- v4 历史产物哈希在验收后保持不变：`manifest.json 51179e81…26456f`、`replay-result-1.json 4d59c8b7…1d9671`、`replay/oracle_result.json 2576331d…2a11`、`replay/candidate.jsonl 93f17706…ba4f00`。
- 截图：`web/docs/verify/lt22_upload_desktop.png`（323,819 B）、`web/docs/verify/lt22_run_v4_desktop.png`（244,727 B）。

## 6. LT-21 历史事实与边界（如实记录）

- LT-21 共 4 次真实 DeepSeek 运行（仅 DeepSeek，无 Qwen）：`lt21_real_ds_5556_smoke_v1`（call `llmcall-7231314d780d`，10118/134 tokens，1305 ms）、`v2`（`llmcall-9c44bf11fcf9`，10118/132，1190 ms）、`v3`（`llmcall-80238035b30d`，10118/133，1356 ms）、`v4`（`llmcall-86713afa1ecd`，10118/134，1429 ms）；每次选 keep `wiki_rename_tutorial_r1_v1-line-000014…000019`（pbt-02，6 事件），确定性校验 9/9 PASS。
- 设备：仅 `emulator-5556` 教程包 `wiki_rename_tutorial_r1_v1` / `pkg_12f64c62f6454fc5` 干净重置回放；Oracle `COMPLETED / TARGET_VIOLATION / target_reproduced=true`（`TITLE_TRUNCATED_PREFIX`，line-000019，expected `:xXL<2+-`，observed `:xXL`）；回放结果 7/7 PASS；`clean=true` / `ime_restored=true` / 无残留 adb / 5554 未占；`candidate.jsonl` SHA-256 四次均 `93f177068690a86911018218991f0e985644ca3825fd93f1a12b0e7952ba4f00`；设备 profile hash `4fdfdbd83dcfb8f78e6e8b2b75de8b96ee395f93e58178dac4257dc238b37eb0`。
- LT-21 实跑发现并修复两处缺陷：**LT-21B** replay 回填覆盖根 manifest `real_model_called`（完成/非法/adapter error 三处改为 OR 合并，不再重置 true）；**LT-21C** `GET /api/runs/{id}` notes 仍返回旧 mock 文本（改为按 flags 动态生成，真实模型创建 run 时重写 `manifest.notes`）。v4 是全部修复后的完全一致证据。
- **v1/v2 历史产物边界**：v1/v2 是在 LT-21B 修复前生成，保持不可变、未改写；其根 `manifest.json` 的 `real_model_called` 曾被 replay 回填覆盖，真实调用以 `reducer_model_call.json` 与 `manifest.mock=false` 证明；v3/v4 为修复后版本，v4 为最终验收证据。LT-22 未改写任何历史 runs。
- 本轮未授权 Qwen，未接 Qwen；未触碰 5554；未产生新的真实 run。

## 7. 备份与哈希（改既有源码前 .bak + 哈希核验）

备份记录：`platform/LT-22_BACKUP_RECORD.json`、`web/docs/verify/lt22_backup_record.json`（SHA-256 `edad34514135c1b0221635cb5cc0d7381054b33b885057663bb4c7a76f1f2124`）。

| 文件 | 改前 SHA-256 | 改后 SHA-256 | 备份 |
|---|---|---|---|
| `platform/backend/run_service.py` | `f118452d07921fd1f15b567c1518e021c2fee267a69bfc8d6e07f36ecab330e1` | `7a7b1f8a7ce98bd7ad0cc25d2742c2712a345c4f1f2184c96ecb106ad3da4854` | `.bak_lt22_pre_20261222_run_service` |
| `platform/backend/api.py` | `f41bc3e4ea9ee0d6d6487a0db70113e9586fd4a4db7943420de3574352932f05` | `937ad77cc2f7aa4c2e1cb7f9df8e2ba2ae4f8aebea2e3c3f1cc876b8d8a5b712` | `.bak_lt22_pre_20261222_api` |
| `platform/backend/README.md` | `60db4af4703a7340bb161f149fabe39392ab99bee3434d5c81b0ca85cf59f4ca` | `4c324eff2d03bbedf9be57d61d8c0631be503f5e0fc7adb7ef70c542c49d20ca` | `.bak_lt22_pre_20261222_backend_readme` |
| `tests/test_platform_lt16a_llm_adapter.py` | `edfc3d17ee8bd9148b3aafe0740ea4a2800df85ea5d9b99a56e4c04ac1bef99f` | `ea4bd47209c20e606b71ea25908eaa796cf25b4350a31bea1bf1be7d9015ef96` | `.bak_lt22_pre_20261222_lt16a_tests` |
| `tests/test_platform_lt21_real_reduction.py` | `605a00632c95816fb3cf02202b3f3192a31bfa00a9c20aabf96c908841072d8f` | `d1babc633cf373a68a7e38f4be6df727d8a1dd43021f2cd767665ff4d1fcf354` | `.bak_lt22_pre_20261222_lt21_tests` |
| `web/src/pages/index/index.vue` | `2a2b24e3ad20e64ed45c6e66bc3f3267303348d90227c691c13d2bd3d312da76` | `39db5c29807ac448808eb449d451ef33383d525cfe29532901ca4e416bf524e9` | `.bak_lt22_pre_20261222_index_vue` |
| `web/src/pages/runs/detail.vue` | `022813585f09c1e62cf97c22dbf4b5f901163b7b93719039c8f4f2c6a3c5c806` | `37527baabdf0c5b0d7b691b1ff9802e4acf0cf30444aca86c87141a3a2074c65` | `.bak_lt22_pre_20261222_detail_vue` |
| `tests/test_web_lt14.py` | `56f6bcca68e5cd393da0333b8c107483fbb1403330f1c3136a800474417a3b32` | `4217b951e3393849e2130c57ee0e64b7b1ec62a0eefa25565fbf8cb2e46e1167` | `.bak_lt22_pre_20261222_test_web_lt14` |
| `tests/test_web_lt15e.py` | `d796bcae0e4053f31bf1dcc4175258952acb05afb2736a9742eaef1440305852` | `9ac104f99cd84d020deaf31b4e9b49595be401cb82e54e5071b52ca477dabdfe` | `.bak_lt22_pre_20261222_test_web_lt15e` |
| `tests/test_web_lt17b.py` | `a7e89ac6385d74fc539101d78d3a1bd35b1551950b3f5ca7855286e10bda72e7` | `00aee3d446873575341d473345f56315906729f4d00f3591ae6475c8d210a648` | `.bak_lt22_pre_20261222_test_web_lt17b` |
| `web/README.md` | `f5348eeb35946a404292ea2994890f96bdf1b7b40d2ffba6c2b4e32863e6fbc0` | 未改（同改前） | `.bak_lt22_pre_20261222_web_readme` |

新增文件哈希：
- `tests/test_platform_lt22_per_run_selection.py`：`73f97a585b3690eef9aaa528b75782550cb9c3e1985c58b6145298bc6f85496d`（16,992 B）
- `web/src/utils/reducer.js`：`c990df6e0b894d7892f49f4e16e3ae2b220a895f3d1486d806f1560f5b36a121`（2,631 B）
- `web/tests/reducer.test.mjs`：`90933bbbfc37c4980084f231bb3aa58fd47fc1ba9be86b311ccf8bfffac420e5`（4,197 B）
- `web/docs/verify/lt22_build_record.json`：`77d36f70a39fd448f1b55b78fa9bb3eaac81df9f604251e4ac0c42c32fb0b219`（9,759 B）
- `web/docs/verify/lt22_readonly_api_evidence.json`：`9c1ac8051ca9abcaa4b1e13801c07b9ea97e82d56e49fe0c87a4574a59eea72a`（2,565 B）
- `web/docs/verify/lt22_file_hashes.json`：revision 4 当前 Web 基线（见该文件与最终冻结清单 v3）。
- `web/dist`：`ea95785275e27d813ce98596d32bd385acef628a0aaddfb902cfe65b4de062b3`（16 文件 / 393,201 B）；改前备份 `8d946646d945f839dd3febd9dfc6bbf8737896b6d84c449d2e55dc635d1b12e0`（15 文件 / 387,341 B）。

## 8. 证据路径

- 只读 API 证据：`web/docs/verify/lt22_readonly_api_evidence.json`
- 只读 UI 验收：`web/docs/verify/lt22_ui_acceptance.json`、`web/docs/verify/lt22_upload_desktop.png`、`web/docs/verify/lt22_run_v4_desktop.png`
- 构建记录：`web/docs/verify/lt22_build_record.json`
- 备份记录：`platform/LT-22_BACKUP_RECORD.json`、`web/docs/verify/lt22_backup_record.json`
- 当前 Web 哈希基线：`web/docs/verify/lt22_file_hashes.json`
- 回归记录：`web/docs/verify/lt22_regression.json`
- LT-21 历史证据：`platform/LT-21_REAL_DS_5556_EVIDENCE.json`、`platform/LT-21_REAL_DS_5556_RECEIPT.md`（未改）
- 报告 v3 / 冻结清单 v3：`docs/LLM-TR_10日成果报告_v3.md`、`docs/LLM-TR_10日最终冻结清单_v3.json`（旧 v2 未改）