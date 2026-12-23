# LT-WO-11A 备份整改记录（LT-WO-11B 补记）

- 记录时间：2026-12-17 16:20 +08
- 任务：LT-WO-11B 任务 4.1（如实记录 LT-WO-11A 修改既有文件未建 `.bak`；不得伪造历史备份；列出当前 MD5/SHA-256）
- 相关：`LT-WO-11A` 交付回执与独立验证（`task-16`/`task-17`/`task-18`/`task-19`）；本轮 LT-WO-11B 备份整改（§3/§5）

## 1. 事实：LT-WO-11A 未建历史备份

LT-WO-11A 在修改以下**既有文件**时**没有**先创建 `.bak` 备份：

| 既有文件 | LT-WO-11A 改动性质 |
|---|---|
| `platform/backend/run_service.py` | 状态机、入队、worker、恢复、replay 视图/flags、校验读侧 |
| `platform/backend/api.py` | `/replay`、`/replay-result` 端点、adapter/Oracle 注入、health/OpenAPI 描述 |
| `platform/backend/README.md` | §9、计数/端点/状态机/flags/未决项 |
| `tests/test_platform_api.py` | 仅 OpenAPI 期望路径新增 `/replay`、`/replay-result` |

- **未发现**上述四个文件在 LT-WO-11A 期间生成的任何 `.bak` 文件；本记录**不创建**任何伪装成 LT-WO-11A 历史备份的文件，也不倒填时间戳。
- LT-WO-11A **新增**文件（无需历史备份）：`platform/backend/replay_adapter.py`、`platform/backend/replay_validation.py`、`tests/test_platform_replay_jobs.py`、`runs/replay_stub_smoke_v1/`、`runs/replay_stub_invalid_trace_v1/`、`runs/replay_stub_invalid_result_v1/`。
- LT-WO-11A 独立验证记录（`task-17`/`task-18`/`task-19`）中保存了 11A 最终哈希；下面 §2 的 SHA-256 与之逐项一致。`task-19` 确认 README 68,645 B `559a1cd3…`；`task-18` 确认 `run_service.py` `a9a2c318…`、`api.py` `e71fe018…`、`replay_validation.py` `6922b27a…`、`replay_adapter.py` `0528ba2b…`、`test_platform_replay_jobs.py` `3c73966c…`、`test_platform_api.py` `bf426d6a…`。

## 2. LT-WO-11A 最终状态哈希（LT-WO-11B 开工前；即 11B-pre 基线）

| 文件 | 大小 | MD5 | SHA-256 | 11B 处置 |
|---|---|---|---|---|
| `platform/backend/run_service.py` | 114,287 B | `70b740266f1082e41f9dc1e4a0435c6c` | `a9a2c318af5737c1f101c299de4f416c1d9b8d3ea54d7b9be258b00d543ca559` | 修改；备份 `run_service.py.bak_lt11b_pre_20261217_run_service`（同哈希） |
| `platform/backend/api.py` | 15,119 B | `d5ccbaa275cad890a5f45fae511009de` | `e71fe018743c11ab3cda8d7dd41af8d16da063fe568eb478400721d3e36d1ceb` | **未改**（当前同哈希） |
| `platform/backend/README.md` | 68,645 B | `cb964e008d3b0b1600102e8c74389312` | `559a1cd375a3b5215ea54b2627316d6ceda36688e5015d6fd98ebf1fe765fda8` | 修改；备份 `README.md.bak_lt11b_pre_20261217_readme`（同哈希） |
| `tests/test_platform_api.py` | 104,370 B | `7a11233d80cb801d21352730ffbd2879` | `bf426d6ae6f158818057e2e92fc45be0ca4521fbeb7b0d08a26817078fb29a99` | **未改**（当前同哈希） |
| `platform/backend/replay_adapter.py`（11A 新增） | 5,426 B | `736eb852ff3dc070b4ad34038069253a` | `0528ba2b6bb85263a17f98667dfd068c73909f095b4c7ac6658213c6042d743f` | **未改** |
| `platform/backend/replay_validation.py`（11A 新增） | 28,983 B | `ad7352414040ff14eafcc7f69500064d` | `6922b27a6cd8b2a6ee4bf997129bd88f46e4013f58d74e39501f8703cd83f6a8` | 修改；备份 `replay_validation.py.bak_lt11b_pre_20261217_validation`（同哈希） |
| `tests/test_platform_replay_jobs.py`（11A 新增） | 103,117 B | `1a4b83c5416e136f28684c153f2f807f` | `3c73966c16afbae68ea4fa61858a831aba2599f500662ce42a147379131cce14` | 11B 修改：仅给 11A 纯 stub 校验调用加显式 `require_device_profile=False` 兼容参数（20 项不变）；备份 `tests/test_platform_replay_jobs.py.bak_lt11b_pre_20261217_replay_tests`（同哈希） |
| `tests/test_platform_reducer.py` | 32,433 B | `5d45c905da02bb23fb5c7d57e9ee5d6a` | `32dc0fdff9ffcc3491a13196e8ce6bf349a93cb569ec1f3391ed6f17ab978954` | 11B 修改（守卫放行 `local_replay_adapter.py` 的 subprocess/os.environ）；备份 `tests/test_platform_reducer.py.bak_lt11b_pre_20261217_reducer_test`（同哈希） |

> 说明：上表 `run_service.py`/`README.md`/`replay_validation.py` 的 11A 最终内容已由 11B-pre 备份完整保存；这些备份创建于 **2026-12-17 16:0x（11B 首次修改前）**，是“11B 开工前快照”，不是 11A 的追溯备份。`tests/test_platform_reducer.py` 属于 11A 之前既有测试，11B 为适配真实子进程边界而修改（见 §5.3）。

## 3. LT-WO-11B 建备份清单（修改前创建；MD5 与原件一致）

| 备份文件 | 对应原件 | 大小 | MD5 | SHA-256 | 创建时机 |
|---|---|---|---|---|---|
| `platform/backend/replay_validation.py.bak_lt11b_pre_20261217_validation` | `platform/backend/replay_validation.py` | 28,983 B | `ad7352414040ff14eafcc7f69500064d` | `6922b27a6cd8b2a6ee4bf997129bd88f46e4013f58d74e39501f8703cd83f6a8` | 11B 首次修改前 |
| `platform/backend/run_service.py.bak_lt11b_pre_20261217_run_service` | `platform/backend/run_service.py` | 114,287 B | `70b740266f1082e41f9dc1e4a0435c6c` | `a9a2c318af5737c1f101c299de4f416c1d9b8d3ea54d7b9be258b00d543ca559` | 11B 首次修改前 |
| `platform/backend/README.md.bak_lt11b_pre_20261217_readme` | `platform/backend/README.md` | 68,645 B | `cb964e008d3b0b1600102e8c74389312` | `559a1cd375a3b5215ea54b2627316d6ceda36688e5015d6fd98ebf1fe765fda8` | 11B 首次修改前 |
| `tests/test_platform_reducer.py.bak_lt11b_pre_20261217_reducer_test` | `tests/test_platform_reducer.py` | 32,433 B | `5d45c905da02bb23fb5c7d57e9ee5d6a` | `32dc0fdff9ffcc3491a13196e8ce6bf349a93cb569ec1f3391ed6f17ab978954` | 11B 首次修改前 |
| `tests/test_platform_replay_jobs.py.bak_lt11b_pre_20261217_replay_tests` | `tests/test_platform_replay_jobs.py` | 103,117 B | `1a4b83c5416e136f28684c153f2f807f` | `3c73966c16afbae68ea4fa61858a831aba2599f500662ce42a147379131cce14` | 11B task-21 复审修复前（16:40:13；为显式 legacy opt-out 改测试前） |

- 新建文件不建备份（按工单）：`platform/backend/local_replay_adapter.py`、`tests/test_platform_local_replay_adapter.py`、`platform/backend/LT-WO-11A_REMEDIATION.md`。
- 备份创建时间（文件系统 CreationTime）：`replay_validation.py`/`run_service.py`/`README.md` 三份备份 **16:02:27**；`tests/test_platform_reducer.py` 备份 **16:14:50**；`tests/test_platform_replay_jobs.py` 备份 **16:40:13**；均在对应文件本轮修改之前创建。
- 其余既有文件（`api.py`、`replay_adapter.py`、`tests/test_platform_api.py`、`tests/test_platform_replay_jobs.py`、contracts、既有 runs/uploads、`platform/device/` 等）本轮未修改，无需备份。

## 4. 事件披露：LT-WO-11A README 编码事故与恢复

- 11A 收尾阶段（修复 task-18 后的计数快照）执行 PowerShell `Get-Content -Raw ... | Set-Content -Encoding UTF8` 时，因默认 CP936 读入/UTF-8 写出导致 `README.md` 乱码。
- 随后从本会话 transcript 重放全部 97 次 README `write`/`edit` 记录（0 错误）恢复为可读 UTF-8（68,396 B、429 行、无 BOM/CRLF/乱码/PUA），再仅应用 `15:35→15:15` 时间修正（4 处）；共应用 98 次等价操作。
- 恢复后哈希 `53edbb62…`，由 `task-18` 复核 PASS；`task-19` 更新计数（251）后为 `559a1cd3…`（68,645 B，`task-19` 复核 PASS）。11B 开工前再次备份为 `README.md.bak_lt11b_pre_20261217_readme`（MD5 `cb964e00…`）。
- 教训：本轮及后续编辑 README/文档一律用 Python（显式 `encoding="utf-8"`、`newline="\n"`）或 edit 工具，禁止 PowerShell `Get-Content`/`Set-Content` 链路；11B 的 README 更新按此执行。

## 5. LT-WO-11B 当前状态（本记录写入时）

### 5.1 修改的既有文件（当前哈希）

| 文件 | 大小 | MD5 | SHA-256 | 改动摘要 |
|---|---|---|---|---|
| `platform/backend/replay_validation.py` | 38,017 B | `a9ff8383cbea141188a9954d31699d18` | `5b463d4c9c63f819325ccbbb6c63daca8491f11c52898804f848106f1241faeb` | LT-WO-07B 稳定字段 profile hash（忽略 `captured_at`/`notes`/`profile_hash`）；忽略自存 hash warning；`evidence.request` 优先用于 `request_sha256`；`source_hashes.*` 期望回退；**`require_device_profile=None` 自动规则（device/最小 fixture/直接调用/replay/ 强制；仅旧 11A stub manifest 豁免）**；`evidence.files[].bytes` 校验 |
| `platform/backend/run_service.py` | 116,080 B | `9d4b896a09147c7b5207ad47a59b2c74` | `881f79ab4172c1659da2843c4c4956f59ca2c20e5a6d7d1eae1b580450513319` | adapter 错误传播 `cause_code`/`cause_details`/`device_started`/`adapter_metadata`；入队记录/worker/读侧传递 `require_device_profile`（其余 11A 行为不变） |
| `platform/backend/README.md` | 100,864 B | `ab161d1cc4836b3ec4d00b58ce7063a8` | `a52ccb488312127330f1fcba69649df97a633d2c47f4eceab7c81174ca02c2e8` | 新增 §10（LocalReplayAdapter/子 run/证据复制与改写/稳定 profile 口径/Oracle 门禁/测试/未决项）；§5/§9/计数/备份文档链接更新；task-21 复审修复（自动强制 profile/旧 stub 豁免、bytes、staging、symlink、request 口径）与构造参数/子进程安全/路径环境说明；task-22 修正 §6.4 一处 `130`→`131` |
| `tests/test_platform_reducer.py` | 33,195 B | `f3f94b493346a021790f1d0ebf04ab5a` | `dd1e69ce4b607df92326aa462fcbdf0c03fe70a6d19fb6776f60b4fb3d2ffe2c` | 后端“不触网/provider key”守卫：仅对 `platform/backend/local_replay_adapter.py` 放行 `subprocess` 与 `os.environ`；网络/provider 模块与 token 仍对全部文件禁止 |
| `tests/test_platform_replay_jobs.py` | 103,503 B | `345335ddbac26943ba085e4c7d0d715f` | `18e8cf0aab34ceac1a243f0d5688b2ceb709ca200c51448a7022bfc614f37d01` | 仅给 11A 纯 stub 校验调用加显式 `require_device_profile=False` 兼容参数（20 项不变；备份见 §3） |

### 5.2 新增文件

| 文件 | 大小 | MD5 | SHA-256 | 说明 |
|---|---|---|---|---|
| `platform/backend/local_replay_adapter.py` | 56,358 B | `105be128654e0dd288869041f5d219d2` | `108a7e7c70d2f824da747acf0aabca6e9212a415bbf05753c8cf3bad45e0f0d4` | `LocalReplayAdapter`（`is_mock=False`；真实子进程命令；fake runner/script；子 run；证据 staging+原子复制/改写；`allow_real_device=False` 默认门禁；结构化错误；`requires_device_profile_evidence=True`；symlink 拒绝） |
| `tests/test_platform_local_replay_adapter.py` | 91,052 B | `b854a7a43bed234613ccb8def7c34ed7` | `33f38e02346ad9e17f46c00b91e18e1edb3bf3612f5c897381197211f2db1337` | 17 用例（9 pure + 8 HTTP）：稳定 profile hash/篡改/乙产物只读校验/省略 profile 拒绝（默认自动/显式强制的旧 stub 豁免/记录 flag）；fake-runner E2E（LT-10、LT-12 audit、Oracle 门禁、10 类非法结果含 bytes 与省略 profile、复制碰撞/symlink、失败/超时/缺结果、串行、合成包推导） |
| `platform/backend/LT-WO-11A_REMEDIATION.md`（本文件） | — | — | — | 自身哈希在交付回执中列出（避免自引用） |

### 5.3 验证快照（2026-12-17 16:40 +08，task-21 复审修复后终态）

- py3.9 全量：`Ran 281 tests ... OK (skipped=4)`；py3.12 全量：`Ran 281 tests ... OK (skipped=53)`（28 API HTTP + 13 replay HTTP + 8 local-adapter HTTP + 4 条件 skip）。
- 子集：`platform_local_replay_adapter` 17 OK（3.12：9 pure/8 skip）；`platform_replay_jobs` 20 OK；`platform_api` 37 OK；`graph+reducer+api+replay+local-adapter` 131 OK；`p0+kea2` 23 OK。
- 测试数含乙 LT-12/12B 并发新增测试；继续变化时重跑为准。

### 5.4 task-21 复审后修复（LT-WO-11B 终态）

- **Medium（省略 `evidence.device_profile` 绕过稳定字段校验）**：`validate_replay_result(require_device_profile=None)` 默认自动规则——device 运行/最小 fixture/直接调用/`replay/` 前缀证据一律要求 profile；仅旧 11A stub manifest（`replay.adapter.is_mock=true` 且未记录 `require_device_profile`）豁免；显式 True 强制、显式 False 仅旧 stub 兼容；`LocalReplayAdapter.requires_device_profile_evidence=True`，入队写 `manifest.replay.require_device_profile=true`，worker/读侧显式传递；缺失 → `REPLAY_DEVICE_PROFILE_REQUIRED`（`INVALID_RESULT`、无根结果）。旧/11A stub 兼容：`run_service` 按 manifest 传值（旧/stub false，device true）；11A 纯测试显式 `require_device_profile=False`（`tests/test_platform_replay_jobs.py` 仅 2 处兼容参数，20 项仍过，备份见 §3）；既有 `runs/replay_stub_*` 默认校验仍 valid。新增 pure 默认自动/显式/旧 stub 豁免/记录 flag/推断测试 + E2E `omit_device_profile` 用例。
- **Low（`evidence.files[].bytes` 仅字节数不符被接受）**：校验器在 bytes 给出时核对实际大小 → `REPLAY_EVIDENCE_FILE_SIZE_MISMATCH`；adapter 保留声明不符值不重算洗白；新增 E2E `evidence_file_bytes_mismatch` 用例。
- **Low（证据复制失败残留部分 `replay/`）**：复制先落到 runs root 下隐藏 staging（`.replay_staging_<backend>_<hex>.tmp`），成功后原子重命名；任何错误清理 staging → 无部分 `replay/`/无 staging 残留；新增 rename 碰撞与 symlink 用例（symlink 在 OS 支持时运行）。
- **Residual symlink**：子 run 目录/子结果/证据文件 symlink 或解析越界 → `LOCAL_REPLAY_EVIDENCE_UNSAFE`（在读取/复制前拒绝）。
- **Accepted-risk**：`evidence.request` 哈希只绑定 evidence.request 文件（不绑定后端根 request）；已在 README §10.4/§10.7 item 5 明示，建议 LT-11C 增加 root-request 绑定或限制 evidence.request 仅 `replay/request.json`。
- 修复后哈希：`replay_validation.py` 38,017 B `a9ff8383…`/`5b463d4c…`；`run_service.py` 116,080 B `9d4b896a…`/`881f79ab…`；`local_replay_adapter.py` 56,358 B `105be128…`/`108a7e7c…`；`README.md` 100,864 B `ab161d1c…`/`a52ccb48…`；`tests/test_platform_local_replay_adapter.py` 91,052 B `b854a7a4…`/`33f38e02…`；`tests/test_platform_replay_jobs.py` 103,503 B `345335dd…`/`18e8cf0a…`（完整 SHA 见 §5.1/§5.2 与回执）；其他备份/未改文件哈希不变。

## 6. 未修改的 11A/基线文件（本轮只读）

| 文件 | 大小 | SHA-256（前缀） |
|---|---|---|
| `platform/backend/api.py` | 15,119 B | `e71fe018743c11ab…` |
| `platform/backend/replay_adapter.py` | 5,426 B | `0528ba2b6bb85263…` |
| `tests/test_platform_api.py` | 104,370 B | `bf426d6ae6f15881…` |
| `contracts/replay-result-1.schema.json` | 22,601 B | `67522927873068e0…` |
| `runs/lt10_replay_v81_v1/replay-result-1.json` | 8,392 B | `3b7a6d2c39dc52fd…` |
| `runs/lt12_oracle_audit_v81_v1/replay-result-1.json` | 11,601 B | `db98d4f755a5a636…` |
| `uploads/pkg_6e452bb662ae4264/package.json` / `source.zip` | 6,216 B / 64,984,254 B | `87eb7951…` / `6e452bb6…` |

- 未触碰 `platform/device/`（含乙正在推进的 `lt12b_replay.py`、`independent_oracle.py` 等）、`web/`、`experiments/`、`agentic_replayer/`、源包、既有 `runs/`（包括乙 LT-10/LT-12/LT-12B 运行）与 `uploads/`。
- 本轮未在真实 `runs/` 下创建任何 `__device` 子目录（测试全部在临时 runs root；`runs/` 无 `*__device`）。

## 7. 后续规范

1. 修改任何既有文件前先创建 `*.bak_lt11b_pre_20261217_<tag>`（后续轮次沿用对应轮次前缀），并记录原件与备份的 MD5/SHA-256；新文件无需备份。
2. 不伪造/倒填历史备份；若某轮遗漏，单独记录事实、当前哈希与补救措施（如本文件 §1/§2）。
3. 文档/README 编辑使用 Python 显式 UTF-8 或 edit 工具，避免 PowerShell 编码链路（§4）。
4. 备份文件不纳入测试/运行扫描（扩展名非 `.py`）；不随生产包发布。 
