# LT-WO-15C 回执：共享 `runs_root` 单写保护与只读观察者整改

- **结论：PASS（本单不跑真机）。** 后端共享 `runs_root` 已具备**进程级 OS 文件锁**单写保护（第二可写实例启动即 `RUNS_ROOT_LOCKED`/exit 3，零清理/零恢复/零 run 改动）；新增 `--runs-root PATH` 与 `--read-only` 观察者（仅 GET/HEAD、写操作 403 `READ_ONLY`、不取锁/不清 staging/不恢复/不启 worker）；单实例真实重启后原 fail-closed 恢复与 staging 清理保持；11 项新回归 + 183 项后端全量 + web 27 均通过（3.9/Anaconda 精确计数见 §3）。**未启动 AVD/设备/Replayer/真实 LLM；未重跑 `lt15_repeat_real_v3` 或任何真机 run。**
- 证据/文档：`LT-WO-15C_EVIDENCE.json`（38,588 B，SHA-256 `f50d1026c97de58fb3f1a97be3d5046179f97406dcf7eaea36dd341b26013a4e`）、`LT-WO-15C_VERIFICATION.md`、`LT-WO-15C_BACKUP_RECORD.json`（7,511 B，SHA-256 `ce3ca61f819c78aa48f20f9e80884d43ab122efe8b0bcfa37ff85875e045b4d2`）、`LT-WO-15C_FILE_HASHES.json`（全量哈希/测试日志/受保护资产摘要）。

## 1. 改动说明

| 文件 | 类型 | 内容 |
|---|---|---|
| `platform/backend/runs_root_lock.py` | 新增 | `RunsRootLock`：Windows `msvcrt.locking(LK_NBLCK,1)` / POSIX `flock(LOCK_EX\|LOCK_NB)`；锁文件为 `runs_root` 同级隐藏兄弟 `.<runs_root.name>.llm-tr-backend.lock`（不在 runs_root/run 目录内）；byte 0 锁哨兵 + byte 1+ 诊断元数据；`RunsRootLockedError`（`RUNS_ROOT_LOCKED`）；`read_lock_metadata`；`read_only_lock_info`；`lock_path_is_safe`；OS 退出自动释放、陈旧锁文本不阻塞 |
| `platform/backend/run_service.py` | 修改 | `RunService(..., read_only=False)`；可写在 staging 清理/恢复/worker/服务**之前**取锁，失败 `RUNS_ROOT_LOCKED` 且不做任何清理/恢复/run 写入；只读不取锁、强制 `auto_recover_replay=false`、跳过 staging 清理与恢复、不启 worker、写方法/`_write_manifest` 403 `READ_ONLY`；`release_runs_root_lock`/`acquire_runs_root_lock`/`close`；`describe()` 增 `read_only`/`auto_recover_replay`/`runs_root_lock`/`write_policy`/`replay_supported`。原 fail-closed 恢复语义未改 |
| `platform/backend/api.py` | 修改 | CLI `--runs-root PATH`、`--read-only`；互斥校验（`READ_ONLY_OPTIONS_CONFLICT`/exit 2）；ASGI 中间件：只读非 GET/HEAD → 403 `READ_ONLY` + `Allow: GET, HEAD`，HEAD→GET 去 body；`run_server` 取锁失败 → JSON `RUNS_ROOT_LOCKED` + **exit 3**（不绑端口/不清理/不恢复）；`finally`/lifespan `close()`；模块级 `api.app` 改为惰性默认可写代理（`import api` 零副作用）；`launch_options` 仍三键 |
| `platform/backend/README.md` | 修改 | 新增 §12（锁协议、`--runs-root`/`--read-only`、健康字段、兼容性、测试/证据、备份/范围/边界）；修正旧“模块级 app 导入即清理”等说明；保留历史 §1–11 |
| `tests/test_platform_api.py` 等 4 个后端测试 | 修改 | 仅锁/重启夹具适配：显式交接/恢复写锁、临时服务 `close()`、`tearDownClass` 先关服务再清临时目录；**用例数/断言语义不变**（37/20/17/18） |
| `tests/test_platform_lt15c_lock_readonly.py` | 新增 | 11 项回归（6 pure + 5 HTTP/CLI），复现 LT-15A 事故并验证修复（见 §3） |
| `tests/test_web_lt14.py` | 修改（透明披露） | 仅 LT-14 哈希守卫对**授权改动的 `api.py`** 重定基线 + 自哈希条目豁免；`web/` 未改；见 §6 |

**未改**：`runs/lt11c_stage_b_real_v1*`、`runs/lt15_repeat_real_v2*`、`runs/lt13_device_replay_v81_negative_v1`、其余既有 runs、`uploads/`、`platform/device/`、`contracts/`、`web/`（保持 LT-15B 终态）、冻结 Replayer v8.1、`agentic_replayer/`、`experiments/`、`packages/`；未启动设备/Replayer/真实 LLM。

## 2. 备份与哈希清单

- 编辑前备份 8 份（`*.bak_lt15c_pre_20261218_*`；`tests/test_web_lt14.py` 于编辑前即时备份）；全部 `identical=true`；完整 pre/current MD5/SHA-256/bytes 见 `LT-WO-15C_BACKUP_RECORD.json`。

| 文件 | 大小 | MD5 | SHA-256 |
|---|---|---|---|
| `LT-WO-15C_BACKUP_RECORD.json` | 7,511 B | `1a5926183cf86abbb3e77d9df8177d42` | `ce3ca61f819c78aa48f20f9e80884d43ab122efe8b0bcfa37ff85875e045b4d2` |
| `LT-WO-15C_EVIDENCE.json` | 38,588 B | `50c957d7243516ea5e3215520e165bef` | `f50d1026c97de58fb3f1a97be3d5046179f97406dcf7eaea36dd341b26013a4e` |
| `platform/backend/runs_root_lock.py`（新） | 14,915 B | `c3f09d1ec53f52ca62c5696f9d12a9c5` | `7e66796c50d9bc4dbc6b458dd6095a070e1224a2ed08fc36cf30115c920a5a81` |
| `platform/backend/api.py`（改） | 32,402 B | `57a7ae47c702822437c64e1af8c8a840` | `f508d60e96da291b92df0b8d3fc2003f45e2b0e5795e59680800b122d1c2abfd` |
| `platform/backend/run_service.py`（改） | 140,806 B | `e5536a657af2581a518061ae28ecbff7` | `ae9de2613ea8af935d7270f2c1a3a1fdece0fe30257559ee84512cacf4258854` |
| `platform/backend/README.md`（改） | 150,006 B | `e5c2bc5c3cbf578a5397a83880ab18a7` | `1fa3e3bb057dd2117b73bb6bc14ad41fdf98e82527d7d96d4c647cbbd6ae3fed` |
| `tests/test_platform_lt15c_lock_readonly.py`（新） | 38,103 B | `0f741c41970cb21578b42037c68c4f52` | `41b59172eb93cbd8460d9d4b0a2f71c36ede28cad87bfac167dae3cb89da84dd` |
| `tests/test_platform_api.py`（改） | 109,440 B | `f2cce2484149703e42d9683ab9f77e17` | `684126dc6d95b50aa248ebb3a3547c16add26a4bc525a1f69314d991afc43c3e` |
| `tests/test_platform_replay_jobs.py`（改） | 106,478 B | `c33f9bea590d1ca7baeab7250d0c46d7` | `c7f4f44e432fdf52984701337b5976f7d0e299add550fe33afe64cded61f0ac0` |
| `tests/test_platform_local_replay_adapter.py`（改） | 91,270 B | `68f5ffd859fa4a7d6897eb52235481f9` | `29bc491e481901f3937771f70e48d2697952ae7703a9df945259611510ad6f53` |
| `tests/test_platform_lt11c.py`（改） | 62,619 B | `3b5eb702d3bbcfacf9debe3cc7735644` | `ec0d0d0bfdc0805db79533020b33f635326c514d9fd1321cbe1b591c0951d8a0` |
| `tests/test_web_lt14.py`（改，守卫） | 25,543 B | `5d7595492e0d2f2605286d66e7fb93ca` | `7615ed8609640112791d974484067337fe5d3b2bee601ac50b09586f7d7cdab8` |

- 备份 pre 哈希（前 16 位）：`api.py 474e8345ef1b17f9`、`run_service.py 2617bf1a361afdd3`、`README.md a61960c6e4e12a32`、`test_platform_api.py bf426d6ae6f15881`、`test_platform_replay_jobs.py 0e06f24bb4a642aa`、`test_platform_local_replay_adapter.py 33f38e02346ad9e1`、`test_platform_lt11c.py 8518106c48f3a877`、`test_web_lt14.py ed5416a1fb43e2e0`；完整 pre/current 见 `LT-WO-15C_BACKUP_RECORD.json` 与 `LT-WO-15C_FILE_HASHES.json`。
- `LT-WO-15C_VERIFICATION.md` / 本回执 / `LT-WO-15C_FILE_HASHES.json` 的哈希见交付消息及 `LT-WO-15C_FILE_HASHES.json`（自哈希不嵌入自身）。

## 3. 完整测试输出摘要（最终一次，rc=0）

| 套件 | 命令 | 结果 |
|---|---|---|
| LT-15C 新回归 | `py -3.9 -B -m unittest tests.test_platform_lt15c_lock_readonly` | **11 OK**（6 pure + 5 HTTP/CLI；7.095 s） |
| 后端完整（**Python 3.9.13**） | `py -3.9 -B -m unittest tests.test_p0 tests.test_kea2_adapter tests.test_platform_graph tests.test_platform_reducer tests.test_platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c tests.test_platform_lt15c_lock_readonly` | **183 run, OK（183 passed / 0 failed / 0 skipped）**，97.413 s |
| 后端完整（**Anaconda Python 3.11.7**） | 同上，`D:\Anaconda\python.exe -B` | **183 run, OK（122 passed / 61 skipped）**，13.799 s；61 skip = API 28 + replay 13 + local-adapter 8 + lt11c 7 + LT-15C HTTP/CLI 5（Anaconda 无 FastAPI/httpx；纯测试全过） |
| 原有 55（37+18） | `tests.test_platform_api tests.test_platform_lt11c` | **55 OK**，22.511 s |
| 原有 55（20+17+18） | `tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c` | **55 OK**，76.191 s |
| Web 27（3.9 / Anaconda） | `tests.test_web_lt14 tests.test_web_api_contract tests.test_web_m3_package` | **27 OK / 27 OK**（2.373 s / 2.192 s） |
| Web 31（3.9，含 LT-15B 4） | 加 `tests.test_web_lt15b` | **31 OK**（7.254 s） |

- 模块计数：p0 19、kea2 4、graph 25、reducer 32、api 37、replay 20、local-adapter 17、lt11c 18、lt15c 11 → 183。完整干净日志：`platform/backend/lt15c_test_logs/`（哈希/大小见 `LT-WO-15C_FILE_HASHES.json`）；日志仅 unittest 输出，无异常。
- 说明：Anaconda 未安装 FastAPI/httpx，因此 HTTP/CLI 按既有设计 skip；未联网安装包。若需 Anaconda 全量含 HTTP，需另授权安装依赖。

## 4. 并发双启动失败证据（真实进程）

来源：`LT-WO-15C_EVIDENCE.json`（`second_writer_rejected` / `restart_recovery_verified` / `cleanup_verified`）。

- 写服务 PID **70564** 以 `python.exe -B platform\backend\api.py --port 8150 --runs-root <tmp>/runs_active` 启动；health：`read_only=false`、`auto_recover_replay=true`、`runs_root_lock.mode="exclusive-writer"`、`held=true`、lock=`<tmp>/.runs_active.llm-tr-backend.lock`；无 adapter、无设备。
- 启动后经 writer API 构造活动 run `lt15c-ev-queued`（`QUEUED`）与 `lt15c-ev-replaying`（`REPLAYING`）+ 2 个 staging（`..._aaaaaaaaaaaa.tmp`、`..._bbbbbbbbbbbb.tmp`）；runs 树摘要 `c2edc7f0…fdd`。
- 第二个可写 CLI（`--port 8151 --runs-root <同一 root>`）：**rc=3**；stderr JSON `{"status":"error","code":"RUNS_ROOT_LOCKED", "details":{"holder":{"pid":70564,...},...}}`；**8151 未监听**；`runs_tree_unchanged=true`；两个 manifest **逐字节不变**；staging 仍存在；**无 `REPLAY_INTERRUPTED`**；锁 holder/acquired_at 不变。→ 复现 LT-15A 事故场景，证明第二个写者 fail-closed 且零清理/零恢复/零 run 改动。
- 额外：同进程第二 `RunService`/`create_app` 在单测中同样 `RUNS_ROOT_LOCKED`（`test_second_writer_fails_closed...`、`test_second_writable_app...`）；CLI `run_server` 返回 3（`test_second_writer_cli_start...`）。
- 重启：写服务被 kill（rc=1；8150 释放；锁文件保留）；写入陈旧 legacy 元数据 `pid=999999`（无 OS 锁）；重启写服务 PID **74192** 正常取锁（holder PID=74192；**陈旧锁未阻塞**）；`QUEUED` → `VERDICT/replay_interrupted/INTERRUPTED/null/recovered_from=QUEUED`；`REPLAYING` → `VERDICT/replay_interrupted/INTERRUPTED/INFRA_ERROR/recovered_from=REPLAYING`；`is_replay_result=false`、有 `REPLAY_INTERRUPTED`、无 replay-result；**2 个 staging 均被清理**（`cleaned_count=2`）。→ 单实例真正重启的 fail-closed 恢复与 staging 清理不回归。

## 5. 只读模式无副作用证据（真实进程）

来源：`LT-WO-15C_EVIDENCE.json`（`observer_started` / `observer_verified`）。

- 只读观察者 PID **69444** 以 `python.exe -B platform\backend\api.py --port 8151 --runs-root <同一 root> --read-only` 启动，**与持有写锁的写服务共存**。
- health：`read_only=true`、`auto_recover_replay=false`、`runs_root=<tmp>/runs_active`、`runs_root_lock.mode="read-only-observer"`、`held=false`、`replay_supported=false`、`replay_adapter_configured=false`、`replay_staging_cleanup.skipped=true/skipped_reason="read_only"`；`launch_options={replay_adapter:"none", allow_real_device:false, allow_oracle_verdict:false}`。
- 读：`GET /api/runs` 200（两 run 仍 `QUEUED`/`REPLAYING`）；`GET /api/runs/lt15c-ev-replaying` 200 `state=REPLAYING/status=replay_running`；`GET /result` 200；`GET artifacts/graph.json` 200；`HEAD /api/health` 200。
- 写：7 种 `POST /api/runs`、`POST /api/runs/{id}/replay`、`POST /api/packages`、`PUT`、`PATCH`、`DELETE`、`OPTIONS` 全部 **403**，`detail.code="READ_ONLY"`，`Allow: GET, HEAD`。
- 无副作用：`runs_tree_unchanged=true`、两 manifest 逐字节不变、staging 仍在、run 仍 `REPLAYING`、锁 holder 不变、无 `lt15c-ev-should-not-exist`、观察者 `held=false`；观察者**未创建/未改写锁文件**。另有无写者场景：`--read-only --runs-root` 启动后锁文件不存在（单测 `test_read_only_cli_observer...`）。
- 互斥：`--read-only` + `--replay-adapter local-device`/`--allow-real-device`/`--allow-oracle-verdict` 均拒绝启动（`build_app_from_args` ValueError；`run_server` exit 2 + `READ_ONLY_OPTIONS_CONFLICT`；`main` exit 2）；单测验证无锁文件/无端口/无设备。

## 6. 隔离 root 与清理

- 隔离写服务 PID **71180**（`--port 8152 --runs-root <tmp>/runs_isolated`）：独立锁路径；初始 `runs=[]`；`POST /api/runs` 建 `lt15c-ev-isolated-b` → 201；B 仅见 B，A 仍仅见 A 两 run；A 树逐字节不变。单测另验证两 root 互不可见/互不影响、只读观察者仅见其 root。
- 收尾（`cleanup_verified`）：8150/8151/8152/8153 全部无监听；`adb devices` 空；无 emulator/qemu；`runs_active` 无 staging；锁文件保留（预期）；证据端口全部释放。证据目录保留于 `%TEMP%\lt15c\evidence`（原始服务日志已嵌入证据 JSON）。

## 7. 未改资产与范围复核

- `runs/lt11c_stage_b_real_v1`（97 文件 `6b9dbc2949e021d4…`）、`...__device`（89 文件 `7d2d07394f6b3136…`）、`runs/lt13_device_replay_v81_negative_v1`（89 文件 `4bcfda0a78f613ed…`）、`runs/lt15_repeat_real_v2`（96 文件 `c0bb220a4d70c2a0…`）、`...__device`（89 文件 `5e5c1b9ce7c3ae4c…`）逐字节一致。
- `runs/` 22 目录、全部 114 关键文件与 LT-15A 终态一致；无 staging；仓库根无默认锁文件。`uploads/`（499 文件）、`platform/device/`（93）、`contracts/`、`packages/`、`experiments/`、`agentic_replayer/`、冻结 Replayer 均未变。
- `web/` 与 LT-15A 预快照比 = LT-15B 终态（18,018 文件：+14/-0/2 更新，带 LT-15B 自身备份）；LT-WO-15C **0 改 web**；`tests/test_web_lt15b.py` 未改。
- 未启动 AVD/设备/Replayer/真实 LLM；证据服务全部 `replay_adapter="none"`；`adb` 空、无 emulator/qemu。
- **pycache 清理**：收尾删除 `platform/backend/__pycache__` 与 `tests/__pycache__`（含此前遗留缓存及本轮 `py_compile` 生成；纯生成缓存，源码/测试源码不变；`platform/device/__pycache__`、`agentic_replayer/__pycache__` 未动）；最终无这两个缓存目录、无仓库根锁文件。

## 8. 需司令部知悉 / 后续

1. **LT-14 哈希守卫**：`tests/test_web_lt14.py` 仅对授权改动的 `platform/backend/api.py` 重定基线（并豁免自哈希条目）；`web/` 未改；更新前 web 27 为 25/27（2 项仅哈希冻结失败），更新后 27/27。若要求 LT-14 侧正式更新 web manifest，需 web 负责人另开工单。
2. **Anaconda 环境**：`D:\Anaconda\python.exe`（3.11.7）无 FastAPI/httpx，HTTP/CLI 61 项按设计 skip；纯锁/观察者/重启及既有 pure 测试全过（122 passed）。未联网安装任何包。
3. **LT-15D 待命**：本单未重跑 `lt15_repeat_real_v2`、未创建 `lt15_repeat_real_v3`、未执行 LT-15D；待 LT-WO-15C 验收后由司令部下发独占窗口，对照/演示服务改用 `--read-only` 或副本 `--runs-root`，不得再对活跃共享 `runs/` 启动第二个可写/可恢复后端。
4. 限制：锁仅针对本机本地文件系统与本后端合作进程；网络盘/跨机共享未验证；只读观察者不提供跨 run 快照隔离，稳定对照建议对静止/副本 root 使用；`close()` 对阻塞中的 replay worker 最多等 5s。详见 `LT-WO-15C_VERIFICATION.md` §7。

## 9. 交付物

- `platform/backend/LT-WO-15C_RECEIPT.md`（本文件；哈希见交付消息/FILE_HASHES）
- `platform/backend/LT-WO-15C_VERIFICATION.md`
- `platform/backend/LT-WO-15C_EVIDENCE.json`
- `platform/backend/LT-WO-15C_BACKUP_RECORD.json`
- `platform/backend/LT-WO-15C_FILE_HASHES.json`
- 代码/测试：`platform/backend/runs_root_lock.py`、`api.py`、`run_service.py`、`README.md`、`tests/test_platform_lt15c_lock_readonly.py` 及适配的 4 个后端测试、`tests/test_web_lt14.py`（守卫）；8 份 `.bak_lt15c_pre_20261218_*` 备份；干净测试日志 `platform/backend/lt15c_test_logs/`（8 份）。

**最终状态：LT-WO-15C 实现、回归与真实进程证据全部完成；未跑真机、未改受保护资产；等待司令部验收后下发 LT-15D。**
