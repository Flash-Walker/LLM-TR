# LT-WO-11C 阶段 A 整改记录（离线加固与真实 LT-12B v2 产物摄入）

> 范围：`platform/backend/`、`tests/test_platform_*.py`、`README.md`、本整改记录。
> **本阶段不启动真实设备 / AVD / Replayer / LLM**；真实联调与 LT-WO-13 负对照等乙 LT-WO-12C 回执后单独授权。测试全部用 fake runner/只读复制乙真实产物。
> 本文件记录：11C 修改既有文件前的备份与哈希、当前交付哈希、变更内容、验证结果、范围合规与未决项。11A/11B 历史整改见 [LT-WO-11A_REMEDIATION.md](<LLM-TR/platform/backend/LT-WO-11A_REMEDIATION.md>)。

## 1. 备份记录（修改既有文件前创建；新增文件无需备份）

创建时间（文件系统 CreationTime）：**2026-12-17 19:00:47**（均早于本轮对应文件编辑）。备份与原件逐字节一致（MD5/SHA-256 相同）。

| 备份文件（`.bak_lt11c_pre_20261217_*`） | 原文件 | 大小 | MD5 | SHA-256 |
|---|---|---|---|---|
| `platform/backend/replay_validation.py.bak_lt11c_pre_20261217_validation` | `platform/backend/replay_validation.py` | 38,017 B | `a9ff8383cbea141188a9954d31699d18` | `5b463d4c9c63f819325ccbbb6c63daca8491f11c52898804f848106f1241faeb` |
| `platform/backend/run_service.py.bak_lt11c_pre_20261217_run_service` | `platform/backend/run_service.py` | 116,080 B | `9d4b896a09147c7b5207ad47a59b2c74` | `881f79ab4172c1659da2843c4c4956f59ca2c20e5a6d7d1eae1b580450513319` |
| `platform/backend/api.py.bak_lt11c_pre_20261217_api` | `platform/backend/api.py` | 15,119 B | `d5ccbaa275cad890a5f45fae511009de` | `e71fe018743c11ab3cda8d7dd41af8d16da063fe568eb478400721d3e36d1ceb` |
| `platform/backend/README.md.bak_lt11c_pre_20261217_readme` | `platform/backend/README.md` | 100,864 B | `ab161d1cc4836b3ec4d00b58ce7063a8` | `a52ccb488312127330f1fcba69649df97a633d2c47f4eceab7c81174ca02c2e8` |
| `tests/test_platform_replay_jobs.py.bak_lt11c_pre_20261217_replay_tests` | `tests/test_platform_replay_jobs.py` | 103,503 B | `345335ddbac26943ba085e4c7d0d715f` | `18e8cf0aab34ceac1a243f0d5688b2ceb709ca200c51448a7022bfc614f37d01` |

- 新增文件（无备份）：`tests/test_platform_lt11c.py`、`platform/backend/LT-WO-11C_STAGE_A_REMEDIATION.md`（本文件）。
- 未修改既有 11B/11A 文件：`local_replay_adapter.py`、`replay_adapter.py`、`tests/test_platform_local_replay_adapter.py`、`tests/test_platform_api.py`、`tests/test_platform_reducer.py`、`tests/test_platform_graph.py`、`contracts/`、`web/`、`platform/device/`、`experiments/`、`agentic_replayer/`、既有 `runs/`（含乙 `lt10_*`/`lt12_*`/`lt12b_*`/`lt12c_*`）与 `uploads/`。
- 未触碰乙 LT-12C 文件（`platform/device/lt12c*`、`tests/test_device_replay_lt12c*.py`、`runs/lt12c_*` 等）；未伪造任何历史备份。

## 2. 当前交付文件哈希（2026-12-17 19:21 快照）

| 文件 | 状态 | 大小 | MD5 | SHA-256 |
|---|---|---|---|---|
| `platform/backend/replay_validation.py` | 改 | 46,195 B | `553b58da149812d84ab8f343d2386104` | `87e57478119ce41b4b715288c02b022c5e33a596faeb35f5febdb3e1db487fbc` |
| `platform/backend/run_service.py` | 改 | 132,973 B | `e9ff040c0ec60f370778da5a2ccd13b1` | `2617bf1a361afdd31e6de0b5457cb8c727befc3b8255399aa482e3c498ff87cc` |
| `platform/backend/api.py` | 改 | 22,402 B | `e22a6791e35330ae95540ee433a440cf` | `474e8345ef1b17f9fb0d1fb7ba296a01ce4ba626be1aed3c4af333b068b96d8f` |
| `platform/backend/README.md` | 改 | 130,645 B | `c0e1e4f78dfd3e874f7e67ea029e3bad` | `a61960c6e4e12a32e2edf0aadd15d011a91ff1f98ffd67e96fc42e70a1d39b5e` |
| `tests/test_platform_replay_jobs.py` | 改（20 项不变） | 104,071 B | `d32b0605d66c8c19615375e4f4a8d428` | `0e06f24bb4a642aa7c2f7082fdf428504cfdbc73303524da00ed54f18165641b` |
| `tests/test_platform_lt11c.py` | 新 | 62,206 B | `f3da000ee18430e016e31b7ce72352b8` | `8518106c48f3a8773b619db69c9a2229c4d73ea3579eadabd603a3a5c5fba3b6` |
| `platform/backend/LT-WO-11C_STAGE_A_REMEDIATION.md`（本文件） | 新 | — | — | 自身哈希在交付回执中列出（避免自引用） |

未改文件（只读复核）：

| 文件 | 大小 | SHA-256 |
|---|---|---|
| `platform/backend/local_replay_adapter.py` | 56,358 B | `108a7e7c70d2f824da747acf0aabca6e9212a415bbf05753c8cf3bad45e0f0d4`（11B 终态） |
| `platform/backend/replay_adapter.py` | 5,426 B | `0528ba2b6bb85263…` |
| `platform/backend/LT-WO-11A_REMEDIATION.md` | 15,662 B | `ec83ea5ab4058184cf315defa8728d45634e1b17a2a6e823ec20856c5c54142d` |
| `tests/test_platform_local_replay_adapter.py` | 91,052 B | `33f38e02346ad9e17f46c00b91e18e1edb3bf3612f5c897381197211f2db1337` |
| `tests/test_platform_api.py` | 104,370 B | `bf426d6ae6f158818057e2e92fc45be0ca4521fbeb7b0d08a26817078fb29a99` |
| `tests/test_platform_reducer.py` | 33,195 B | `dd1e69ce4b607df92326aa462fcbdf0c03fe70a6d19fb6776f60b4fb3d2ffe2c` |
| `contracts/replay-result-1.schema.json` | 22,601 B | `67522927873068e06059aeead13d71a6019d325875690d5a25c4e4090ea2b24d` |

被摄入的真实产物（只读；测试整树快照前后一致，90 文件 / 15,752,413 B）：

| 文件 | 大小 | SHA-256 |
|---|---|---|
| `runs/lt12b_replay_v81_positive_v2/replay-result-1.json` | 12,171 B | `d844a2cbaab8eaf62d8351c648f8c7b486d3d06a4ddf19a1ad8bd1ec75f67554` |
| `runs/lt12b_replay_v81_positive_v2/request.json` | 2,791,774 B | `cd93798549ed76b3e18e86f5f197f730937ce9ec037b110095a67b4e8b2ca223` |
| `runs/lt12b_replay_v81_positive_v2/manifest.json` | 1,070,980 B | `c613fb90a4212d6b836e6aab021cd3b874b14cad74495d1eed10c97c823d9c39` |
| `runs/lt12b_replay_v81_positive_v2/candidate.jsonl` | 1,467 B | `7feb842305af8ea7b82190a40e15236c1ea10d8f10151f60660cea39f4bd9188` |
| `runs/lt12b_replay_v81_positive_v2/device_profile_baseline.json` | 872 B | `405773f6eb77f55a7a181c1d018a04d694ec2080098d499b2b82b9344df048e3` |
| `uploads/pkg_6e452bb662ae4264/package.json` | 6,216 B | `87eb7951b16bce695a9fd047d88b679d5808a64ac36ab35a6faf3c23ada0daea` |
| `uploads/pkg_6e452bb662ae4264/source.zip` | 64,984,254 B | `6e452bb662ae4264be49efd9ec8aa36d9435686b954095229a147369c59e62dd` |

## 3. 变更内容

### 3.1 根 `request.json` 与设备子请求分开绑定（关闭 11B accepted-risk）

- **根请求**：`manifest.request.sha256`（run 创建时已有）在 replay 入队时由 `RunService._require_root_request_for_enqueue` 重新校验实际 `request.json`，不一致/缺失/非法/symlink → 409 `REPLAY_ROOT_REQUEST_HASH_MISMATCH` / `REPLAY_ROOT_REQUEST_HASH_MISSING`（不改变状态、不调用 adapter、不写 manifest）；入队成功写 `replay.root_request_sha256` + 初始 `request_binding`。
- **校验器**（`replay_validation.validate_replay_result`）：新增 `request_binding` check（总 checks 6→7）：比较 `manifest.request.sha256`、`manifest.replay.root_request_sha256` 与真实 `run_dir/request.json`；两份记录不一致、记录非法、实际缺失/被改/symlink → `REPLAY_ROOT_REQUEST_HASH_MISMATCH`；adapter-backed 且无任何根记录 → `REPLAY_ROOT_REQUEST_HASH_MISSING`。错误同时使 `hashes` check FAIL。
- **子请求**：adapter-backed（device-subprocess / `require_device_profile=true` / `replay/` 前缀 evidence）要求 `evidence.request == "replay/request.json"`，否则 `REPLAY_EVIDENCE_REQUEST_PATH_INVALID`；`hashes.request_sha256` 继续绑定 `evidence.request` 指向文件（子请求）；根请求不再被 `hashes.request_sha256` 顶替。
- **记录**：成功/失败/错误/中断终态写 `manifest.replay.request_binding`（root 实际/记录哈希、child 哈希、`evidence_request_path`（校验失败时也记录 raw_result 的 evidence.request，如被拒的 `replay/oracle_result.json`）、`bindings_separate`、`root_request_matches_record`）；读侧 `_replay_view` 增 `request_binding_current`。
- **兼容**：旧 11A stub（mock、root-relative）`evidence.request` 仅 `request.json` 或省略，根请求仍绑定；raw 乙 child run（无后端 request 记录）跳过根绑定（`request_binding` 记录 “not applicable”），仍按原规则校验 evidence 哈希；11A 20 项 replay 测试与既有 `runs/replay_stub_*` 保持不变（`test_platform_replay_jobs.py` 更新 mock Oracle capability 断言与 checks 7 断言）。
- **读侧 fail-closed**：成功后篡改根/子请求 → `INVALID_RESULT`、`result_errors` 含 `REPLAY_ROOT_REQUEST_HASH_MISMATCH` 或 `REPLAY_INPUT_HASH_MISMATCH`、`GET replay-result` 409 `REPLAY_RESULT_INVALID`；恢复原文件后读侧重新通过（不重写 manifest）。

### 3.2 staging 启动清理

- `run_service.py` 新增 `REPLAY_STAGING_RE = ^\.replay_staging_(?P<run_id>[A-Za-z0-9][A-Za-z0-9._-]{0,127})_(?P<token>[0-9a-f]{12})\.tmp$`、`is_replay_staging_name`、`_cleanup_orphan_replay_staging`；`RunService.__init__` 在恢复前执行并记录 `staging_cleanup_result`；`describe()`/`/api/health` 暴露 `replay_staging_cleanup`。
- 安全：仅 runs_root 直接子项、精确命名、真实目录；条目/树内任何 symlink 拒绝（不跟随）；解析父路径必须为 runs_root；删除前复查；foreign/malformed/普通 run/失败子 run 不动；错误逐条记录。
- 结果 schema：`llm-tr-replay-staging-cleanup-1`（`scanned_matching`/`cleaned`/`refused`/`errors`/counts/`at`）；仅内存+health，不写 runs/ 日志。

### 3.3 CLI 显式 opt-in + health 真相（默认 503/关闭）

- `api.py`：`--replay-adapter {none,local-device}`（默认 `none`）、`--allow-real-device`、`--allow-oracle-verdict`；`_validate_launch_options` + `build_app_from_args` + `run_server`/`main` 接线；非法组合 `build_app_from_args` 抛 `ValueError`、`run_server` 返回 2 + `LAUNCH_OPTIONS_INVALID`、`main` parser.error exit 2；仍只绑定 `127.0.0.1`、无 `--host`。
- health：新增 `launch_options`、`replay_adapter_is_mock`、`replay_device_adapter_configured`、`replay_real_device_enabled`/`_policy`、`replay_root_request_binding`/`_policy`、`replay_staging_cleanup`、`oracle_verdict_enabled`、`mock_accepts_oracle_verdict`；`oracle_verdict_capability` 语义改为真实可接受能力 = `allow_oracle_verdict and 非 mock adapter`（mock/stub+allow → false）；`adapter`/`mock_only`/`offline_only`/`device_adapter` 按配置动态；默认无 adapter 时保持旧值（`adapter="mock"`、`mock_only=true`、`offline_only=true`、`device_adapter=false`）。
- 默认 app/CLI 仍 503；`local-device` 构造不启动进程；`allow-real-device` 仅开能力、真实执行仍需显式 replay 入队（本阶段不执行）；`allow-oracle-verdict` 还需 allow-real。

### 3.4 真实 LT-12B v2 产物离线摄入与测试

- 新增 `tests/test_platform_lt11c.py`（18 项 = 11 pure + 7 HTTP）：root binding、staging cleanup、CLI/health、真实 LT-12B v2 fake-runner E2E、evidence.request 路径拒绝、入队根篡改。
- fake runner `LT12BFakeRunner` 只读复制 `runs/lt12b_replay_v81_positive_v2` 到临时 `runs/<backend>__device`；仅更新 child `run_id`/`evidence.run_dir` 与 child manifest `run_id`/`replay_result{sha256,bytes}`；不执行真实设备命令。
- 读侧/原目录/`uploads/` 整树快照校验；`platform/device/`、`web/`、`contracts/`、`experiments/`、`agentic_replayer/`、源包未触碰；乙 LT-12C 文件未触碰。

## 4. 验证结果（实际输出摘要）

- 新测试：`py -3.9 -m unittest tests.test_platform_lt11c` → **Ran 18 tests ... OK**（约 14 s）；3.12：11 pure 运行、7 HTTP skip。
- 回归：`test_platform_replay_jobs` **20 OK**；`test_platform_local_replay_adapter` **17 OK**；`test_platform_api` **37 OK**；`tests.test_p0 tests.test_kea2_adapter` **23 OK**；`graph+reducer+api+replay+local-adapter+lt11c` **149 OK**。
- 全量（19:21，含乙 LT-12C 并发测试 19 项）：py3.9 **Ran 318 tests ... OK (skipped=4)**；py3.12 **Ran 318 tests ... OK (skipped=60 = 28 API + 13 replay + 8 local-adapter + 7 lt11c + 4 条件)**。测试数随乙继续新增变化，重跑为准。
- LT-12B v2 默认拒绝：`status=replay_invalid_result`、`replay.status=INVALID_RESULT`、`oracle_status=NOT_EVALUABLE`、`target=null`、`is_replay_result=false`、无根结果、`GET replay-result` 409 `REPLAY_RESULT_UNAVAILABLE`；errors `REPLAY_ORACLE_FORBIDDEN_FOR_STUB` + `REPLAY_STUB_TARGET_MUST_BE_NULL`；`replay/` 证据保留（request/device_manifest/44 files）。
- LT-12B v2 显式允许：`status=ok`、`COMPLETED + TARGET_VIOLATION`、`target=true`、`oracle_verdict`；violation `observed="f}&("`、`expected="f}&(<%xW"`、`step=38`、`context` 原文、`code=TITLE_TRUNCATED_PREFIX`、`event_id=wiki_rename102_v2-line-000038`、`pbt_id=pbt-03`、`evidence_path=replay/xml/replay_after.xml`；44 个 `evidence.files[]` 全部 `replay/` 且 sha256/bytes 吻合；`evidence.request=replay/request.json`、child sha `cd937985…`；root sha 不同且 `bindings_separate=true`；`device_started=false`、`fixture=true`、`runner=fake-callable`；`replay/replay-result-1.json` 不存在；原目录按字节未变。
- 根/子请求篡改读侧：`result_errors` 分别含 `REPLAY_ROOT_REQUEST_HASH_MISMATCH` / `REPLAY_INPUT_HASH_MISMATCH`（后者并含 `REPLAY_EVIDENCE_FILE_HASH_MISMATCH`），409 `REPLAY_RESULT_INVALID`；恢复后 200；入队前根篡改 409 且 adapter 调用 0；`evidence.request` 指向 `oracle_result.json`（哈希匹配）→ 仅 `REPLAY_EVIDENCE_REQUEST_PATH_INVALID`。
- staging：精确匹配孤儿清理/结果记录/幂等/后建清理；foreign/malformed/同名文件保留；symlink 条目与内部 symlink 拒绝（本机无 symlink 权限时该子步骤跳过，其余断言仍执行）；启动清理 + QUEUED 恢复组合；health 暴露清理结果。
- CLI/health：默认 503 + `replay_adapter_configured=false`；`local-device`（configured/device_adapter/real=false/oracle=false/offline_only=true）；`+allow-real`（real=true/offline_only=false，无 `__device`/无 staging/无进程）；`+allow-oracle`（capability=true）；非法组合 exit 2 / `LAUNCH_OPTIONS_INVALID`；`--host` 拒绝；loopback 固定。

## 5. 范围与禁止项确认

- 修改仅：`platform/backend/`（`replay_validation.py`、`run_service.py`、`api.py`、`README.md`、新本文件）、`tests/test_platform_replay_jobs.py`、新 `tests/test_platform_lt11c.py`；备份 5 份。
- 未改：`platform/device/`（含乙 LT-12B/12C 文件与 `device_replay.py`）、`web/`、`contracts/`、`experiments/`、`agentic_replayer/`、源包、既有 `runs/`（含乙 LT-10/LT-12/LT-12B/LT-12C 运行）、`uploads/`。
- 未启动真实 AVD/设备/Replayer/LLM；未调用真实 `device_replay.py`；`runs/` 未新增 `*__device`（测试全部临时 runs root）；未运行 LT-WO-13 负对照（等乙 LT-12C 回执）。

## 6. 未决项 / 后续

1. **真实设备联调**：本阶段仅完成离线加固与真实 LT-12B v2 产物摄入；真实 `device_replay.py`/AVD/Replayer 需等乙 LT-12C 回执后另行授权，生产入口 `--replay-adapter local-device --allow-real-device [--allow-oracle-verdict]`。
2. **根记录信任边界**：根绑定依赖服务端 manifest 记录；若 manifest 与根请求被同时改写且一致，单一本地文件无法自证（manifest 属服务端状态）；读侧 `request_binding_current` 提供当前对比；生产可加不可变审计/外部日志。
3. **staging 清理范围**：仅启动/恢复时执行、仅清理自身命名 staging；失败子 run/`*__device` 保留审计；结果仅内存/health；硬杀后由下次启动清理；本机 symlink 分支未端到端执行（WinError 1314），代码路径已审查。
4. **兼容路径**：旧 11A stub / raw 乙 child run 为显式兼容（`require_device_profile=False`、无后端记录时跳过根绑定）；不用于真实 device 结果；adapter-backed `evidence.request` 路径规则已强制。**raw `runs/lt12b_replay_v81_positive_v2` 说明**：其 manifest 无冻结 `device_profile_hash`/`source_hashes`，默认直接校验报 `REPLAY_DEVICE_PROFILE_HASH_MISSING`；显式 `expected_device_profile_hash=1b1411be…` 可通过且 `request_binding` 为 “not applicable”；真实摄入走 backend run（§3.4，冻结 profile 来自上传包 run manifest）。
5. **health 语义**：11C 起 `oracle_verdict_capability` 为真实可接受能力（mock/stub+allow → false）；测试注入 fake runner + allow-oracle 时 capability 可为 true 而 `replay_real_device_enabled=false`；生产 CLI 要求 allow-oracle 同时 allow-real。
6. **测试计数动态**：乙 LT-12C 并发新增测试计入全量（19:21 为 318）；后续可能变化；真实设备/AVD 仍未运行。

## 7. 后续规范

1. 修改既有文件前先建 `*.bak_lt11c_pre_<日期>_<tag>`（后续轮次沿用对应前缀）并记录原件/备份 MD5/SHA-256；新文件无需备份。
2. 不伪造/倒填历史备份；11A 无备份事实保留在 11A 整改记录。
3. 文档/README 使用 edit 工具或 Python 显式 UTF-8 写入，避免 PowerShell 编码链路；README 当前 639 行、无替换符/BOM/CRLF。
4. 备份不纳入测试/运行扫描（扩展名非 `.py`）。
