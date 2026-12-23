# LT-WO-15C 验证记录：共享 `runs_root` 单写保护与只读观察者

- 任务：LT-WO-15C（后端共享 `runs_root` 并发隔离与只读模式整改）；**本单不跑真机**。
- 时间：2026-12-18（Asia/Shanghai）；证据生成 11:16–11:17，最终测试 11:18–11:22。
- 范围：`platform/backend/`、相关后端测试、`platform/backend/README.md`、验证/回执文档；未改 `web/`、`runs/lt15_repeat_real_v2*`、`runs/lt11c_stage_b_real_v1*`、`platform/device/`、契约、冻结 Replayer。
- 关联：`LT-WO-15C_RECEIPT.md`、`LT-WO-15C_EVIDENCE.json`、`LT-WO-15C_BACKUP_RECORD.json`、`LT-WO-15C_FILE_HASHES.json`；事故背景 `LT-WO-15A_INCIDENT_REPORT.md`。

## 1. 背景与目标

LT-WO-15A 中，第二次重复运行 `lt15_repeat_real_v2` 在 `REPLAYING` 时被另一 DSH 会话（LT-WO-15B 只读对照）在共享默认 `runs/` 上启动的只读 `api.py --port 8001` 触发 `RunService.__init__` 启动恢复，被 fail-closed 标为 `INTERRUPTED/INFRA_ERROR`，导致重复 #2 未通过（根因与现场见 `LT-WO-15A_INCIDENT_REPORT.md`）。

LT-WO-15C 目标：让共享 `runs_root` 的**可写后端**具备进程级单写保护；让只读/对照服务可指向独立 root 或以只读观察者方式安全共存；并保留单实例真正重启后的 fail-closed 恢复与 staging 清理。

## 2. 实现摘要

### 2.1 新增 `platform/backend/runs_root_lock.py`

- `RunsRootLock`：针对解析后 `runs_root` 的 OS 文件锁。Windows：`msvcrt.locking(fd, LK_NBLCK, 1)`；POSIX：`fcntl.flock(fd, LOCK_EX | LOCK_NB)`。**不使用 PID 文本判断锁**。
- 锁文件：`runs_root.parent / ".<runs_root.name>.llm-tr-backend.lock"`（`lock_path_for_runs_root()`）；`lock_path_is_safe()` 强制其为 `runs_root` 同级兄弟，**不在 runs_root 内、不在任何 run 目录内**。
- 锁文件布局：byte 0 为锁定哨兵 `\x00`；byte 1+ 为 JSON 元数据（`schema/runs_root/lock_path/pid/service/version/purpose/acquired_at/lock_mechanism/note`）。第二进程通过 `seek(1)` 读元数据（避开被锁字节；Windows byte-range lock 会拒绝触碰锁定字节的整文件读）。`O_BINARY` 写盘避免 Windows 文本模式把 LF 变成 CRLF 截断元数据。
- `acquire()`：打开/必要时写 1 字节哨兵 → 非阻塞加锁 → 失败则读 holder 元数据并抛 `RunsRootLockedError(code="RUNS_ROOT_LOCKED", details={runs_root, lock_path, holder, mode, hint})`，**失败路径不写锁文件、不碰 runs**；成功则写入元数据并返回。
- `release()`：解锁+关闭；文件保留（元数据可诊断）。`info()` 供 health；`read_only_lock_info()` 给只读观察者（不取锁）。
- 进程退出/异常终止由 OS 自动释放；锁文件残留/旧 PID 文本不阻塞新写者（新写者取锁后重写元数据）。同进程第二个 `RunsRootLock`/`RunService` 也会失败（独立 fd/handle 的 OS 锁冲突）。

### 2.2 `platform/backend/run_service.py`

- `RunService.__init__` 新增 `read_only: bool = False`；`read_only` 与 `replay_adapter`/`allow_oracle_verdict` 同时给出 → `READ_ONLY_OPTIONS_CONFLICT`（400）。
- **可写**：在 `PackageStore` 之后、staging 清理/replay 恢复/worker/服务之前调用 `RunsRootLock.acquire()`；失败抛 `RunsRootLockedError`（`RUNS_ROOT_LOCKED`，503），此时尚未做任何清理/恢复/run 写入。随后执行原 staging 清理、`_recover_interrupted_replay_jobs()`（`auto_recover_replay` 默认 true）。
- **只读**：不取锁、不创建锁文件；`auto_recover_replay` 强制 false；`staging_cleanup_result` 记录 `skipped=true, skipped_reason="read_only"`（不扫描/不删除）；不启动 replay worker；`replay_adapter=None`；`_recover_interrupted_replay_jobs()` 返回 0；`_cleanup_orphan_replay_staging()` 返回 skipped；`create_run`/`ingest_package`/`enqueue_replay`/`_ensure_replay_worker`/`_write_manifest` 均以 `READ_ONLY`（403）拒绝。
- 生命周期：`release_runs_root_lock()`（显式交接/重启模拟，不中止可能存活的陈旧 worker）、`acquire_runs_root_lock()`（测试夹具恢复）、`close()`（停止 worker + 释放锁）；`_runs_root_lock_info()` 经 `describe()` 暴露。
- `describe()` 新增：`read_only`、`auto_recover_replay`、`runs_root_lock`、`write_policy`、`replay_supported`（只读为 false）；`runs_root` 原有字段保留；`launch_options` 三键契约不变。
- 原 fail-closed 恢复逻辑（`QUEUED` → `INTERRUPTED`/`execution_status=None`；`REPLAYING` → `INTERRUPTED`/`INFRA_ERROR`；`errors` 含 `REPLAY_INTERRUPTED`；无 replay-result）未改。

### 2.3 `platform/backend/api.py`

- CLI 新增 `--runs-root PATH`（默认 `None`→仓库 `runs/`）、`--read-only`。
- `_validate_launch_options(..., read_only=False)`：`--read-only` 与 `--replay-adapter local-device`、`--allow-real-device`、`--allow-oracle-verdict` 互斥。
- `build_app_from_args`：支持 `args.read_only`/`args.runs_root`（显式 `runs_root` 参数优先）；`create_app(..., read_only=...)`；`read_only=True` 要求只读 service；`launch_options` 仍为三键。
- `create_app`：ASGI `_ReadOnlyGuardMiddleware` — 非 GET/HEAD 统一 403 `{"detail":{"code":"READ_ONLY", ...}}` + `Allow: GET, HEAD`；HEAD 以 GET 分发并抑制 body（200）；GET 透传。FastAPI lifespan shutdown 调用 `service.close()`。
- `run_server`：新增 `read_only`；选项冲突 JSON `READ_ONLY_OPTIONS_CONFLICT` exit 2；构建期 `RunsRootLockedError` → JSON `{"status":"error","code":"RUNS_ROOT_LOCKED",...}` **exit 3**（未绑定端口、未清理/恢复）；`finally` 调 `service.close()`；启动行包含 `read_only` 与 `runs_root`。
- `main`：传递 `--runs-root`/`--read-only`；互斥组合经 argparse exit 2。
- 模块级 `app` 改为 `_LazyDefaultApp`：`import api` 不构建默认 app、不取锁、不清理/恢复（证据：`import api` → `_LazyDefaultApp`、仓库无锁文件、runs 目录 22→22）；首次属性访问/ASGI 调用才构建默认可写 app（`uvicorn api:app` 兼容，首次访问时取默认 `runs/` 锁）。

### 2.4 测试夹具适配（不改用例语义/数量）

- `test_platform_api.py`：pure 用例在模拟新实例前显式 `release_runs_root_lock()`；HTTP 类 `_fresh_client` 交接写锁并在 test cleanup 关闭临时服务/恢复类写锁；额外 `RunService` 用 `_restore_after_extra_writer`；`test_static_web...` 用默认配置（省略 `web_dist`）+ 临时 runs root 验证真实 `web/dist` 挂载，避免导入/访问默认 repo root。
- `test_platform_replay_jobs.py`：`_fresh_client` 释放类服务写锁（crash 用例保留旧 worker 线程模拟进程死亡）+ test cleanup 关闭临时服务并恢复类写锁；`reduced_service` 块临时交接锁并按同一 writer 完成断言；恢复用例的 `_new_run(clean_run, client=recovered_client)` 使用当前 writer；`tearDownClass` 先 `close()` 再清理临时目录。
- `test_platform_local_replay_adapter.py`：tearDownClass/临时服务 `close()`。
- `test_platform_lt11c.py`：`StagingCleanupTests._service` 按顺序交接锁；HTTP/CLI 用例 cleanup 改为 `service.close()`；`_tmp.cleanup` 在服务关闭后执行。
- `tests/test_web_lt14.py`：**LT-14 哈希守卫兼容更新**（见 §6）。

## 3. 真实进程证据（`LT-WO-15C_EVIDENCE.json`）

所有服务均以 `python.exe -B platform\backend\api.py --runs-root <临时目录> ...` 启动（无 adapter、无真实设备/LLM）；使用端口 8150–8153；仓库 `runs/` 未作为活跃 root。证据由 `LT-WO-15C_EVIDENCE.json`（38,588 B；SHA-256 `f50d1026c97de58fb3f1a97be3d5046179f97406dcf7eaea36dd341b26013a4e`）保存，含 13 个步骤、命令、health 快照、树摘要、原始日志（`raw_logs`）。

| 步骤 | 关键实测 |
|---|---|
| `import_api_no_default_lock`（11:16:19） | `import api` rc=0，`type(api.app).__name__="_LazyDefaultApp"`；仓库根锁文件前/后均不存在；`runs/` 目录 22→22、无变化 |
| `writer1_started`（11:16:54） | PID **70564**；health：`read_only=false`、`auto_recover_replay=true`、`runs_root=<tmp>/runs_active`、`runs_root_lock.mode="exclusive-writer"`、`held=true`、`lock_path=<tmp>/.runs_active.llm-tr-backend.lock`、`replay_adapter_configured=false`、`launch_options={none,false,false}` |
| `active_runs_and_staging_seeded`（11:16:55） | 经 writer API 创建 2 个 run 后置为 `QUEUED`/`REPLAYING`；2 个 staging（`..._aaaaaaaaaaaa.tmp`、`..._bbbbbbbbbbbb.tmp`）；runs 树摘要 `c2edc7f0…fdd`；锁 holder PID=70564 |
| `second_writer_rejected`（11:16:57） | 第二个可写 CLI（8151）：**rc=3**；stderr JSON `code="RUNS_ROOT_LOCKED"`、`holder.pid=70564`；端口 8151 未监听；`runs_tree_unchanged=true`、两个 manifest 逐字节不变、staging 仍存在、`replay_interrupted_present=false` |
| `observer_started` / `observer_verified`（11:16:59–11:17:00） | 只读观察者 PID **69444**：health `read_only=true`、`auto_recover_replay=false`、`runs_root=<tmp>/runs_active`、`runs_root_lock.mode="read-only-observer"`、`held=false`、`replay_supported=false`、`replay_staging_cleanup.skipped=true/skipped_reason="read_only"`；`GET /api/runs/lt15c-ev-replaying` → 200 `state=REPLAYING`；`HEAD /api/health` → 200；7 种写请求（POST runs / POST replay / POST packages / PUT / PATCH / DELETE / OPTIONS）全部 **403 `READ_ONLY`** + `Allow: GET, HEAD`；`runs_tree_unchanged=true`、manifest 逐字节不变、staging 仍在、锁定 run 仍 `REPLAYING`、锁 holder 不变、无 `lt15c-ev-should-not-exist` |
| `isolated_root_verified`（11:17:04） | 隔离写服务 PID **71180**（`runs_isolated`，lock 路径不同）：初始 `run_ids=[]`；`POST /api/runs` 建 `lt15c-ev-isolated-b` → 201；B 列表仅 B；A 列表仍仅 A 两 run；`a_tree_unchanged=true` |
| `writer1_killed` / `stale_lock_written`（11:17:04） | writer1 PID 70564 被 kill（rc=1；OS 释放锁），8150 释放；锁文件保留；写入陈旧 legacy 元数据 `pid=999999`（无 OS 锁） |
| `restart_recovery_verified`（11:17:07） | 重启写服务 PID **74192** 成功取锁（**stale PID 未阻塞**；锁 holder PID=74192）；`QUEUED` → `VERDICT/replay_interrupted/INTERRUPTED/execution_status=null/recovered_from=QUEUED`；`REPLAYING` → `VERDICT/replay_interrupted/INTERRUPTED/execution_status=INFRA_ERROR/recovered_from=REPLAYING`；两者 `is_replay_result=false`、有 `REPLAY_INTERRUPTED`、无 replay-result；`staging_cleanup_result.cleaned_count=2`、两 staging 均删除；健康 `replay_staging_cleanup.cleaned` 两项 |
| `cleanup_verified`（11:17:10） | 8150/8151/8152/8153 全部无监听；`adb devices` 空；`emulator.exe/qemu` 0；`runs_active` 无 staging；锁文件保留；所有证据端口释放 |

原始服务器日志（`writer1_8150.log`、`second_writer.log`、`observer_8151.log`、`isolated_8152.log`、`restart_writer_8153.log`）全文嵌入证据 JSON 的 `raw_logs`。

## 4. 自动化测试结果（最终一次，干净日志）

解释器：Python 3.9.13 `C:\Users\Lenovo\AppData\Local\Programs\Python\Python39\python.exe`；Anaconda Python 3.11.7 `D:\Anaconda\python.exe`（无 FastAPI/httpx）。全部命令使用 `-B`。

| 套件 | 命令 | 结果 | 日志（大小/MD5/SHA-256 前缀） |
|---|---|---|---|
| 新 LT-15C 测试 | `py -3.9 -B -m unittest tests.test_platform_lt15c_lock_readonly` | **11 OK**（7.095 s，rc=0） | `clean_lt15c_py39.log` 115 B `b0ff8275…`/`2a94e0fd…` |
| 后端完整（3.9） | `py -3.9 -B -m unittest tests.test_p0 tests.test_kea2_adapter tests.test_platform_graph tests.test_platform_reducer tests.test_platform_api tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c tests.test_platform_lt15c_lock_readonly` | **183 run, OK（183 passed, 0 failed, 0 skipped）**，97.413 s，rc=0 | `clean_backend_py39.log` 289 B `d54bd060…`/`b1328242…` |
| 后端完整（Anaconda） | 同上，`D:\Anaconda\python.exe -B` | **183 run, OK（122 passed, 61 skipped）**，13.799 s，rc=0；skip=API 28 + replay 13 + local-adapter 8 + lt11c 7 + LT-15C HTTP/CLI 5（均因 Anaconda 无 FastAPI/httpx） | `clean_backend_anaconda.log` 302 B `2c1842…`/`057475…` |
| 原有 55（口径 A） | `tests.test_platform_api tests.test_platform_lt11c`（37+18） | **55 OK**，22.511 s，rc=0 | `clean_orig55_api_lt11c.log` 160 B `b51b40…`/`420a1b…` |
| 原有 55（口径 B） | `tests.test_platform_replay_jobs tests.test_platform_local_replay_adapter tests.test_platform_lt11c`（20+17+18） | **55 OK**，76.191 s，rc=0 | `clean_orig55_replay_local_lt11c.log` 160 B `2f961c…`/`efcc68…` |
| Web 27（3.9） | `tests.test_web_lt14 tests.test_web_api_contract tests.test_web_m3_package`（11+9+7） | **27 OK**，2.373 s，rc=0 | `clean_web27_py39.log` 131 B `832c75…`/`23ae0a…` |
| Web 27（Anaconda） | 同上 `D:\Anaconda\python.exe -B` | **27 OK**，2.192 s，rc=0 | `clean_web27_anaconda.log` 131 B `d524fc…`/`02f1f7…` |
| Web 31（3.9，含 LT-15B 4） | `tests.test_web_lt14 tests.test_web_lt15b tests.test_web_api_contract tests.test_web_m3_package` | **31 OK**，7.254 s，rc=0 | `clean_web31_py39.log` 135 B `b8e016…`/`c82d92…` |

模块级计数：`test_p0` 19、`test_kea2_adapter` 4、`test_platform_graph` 25、`test_platform_reducer` 32、`test_platform_api` 37、`test_platform_replay_jobs` 20、`test_platform_local_replay_adapter` 17、`test_platform_lt11c` 18、`test_platform_lt15c_lock_readonly` 11 → 183。干净日志已复制到 `platform/backend/lt15c_test_logs/`（原件亦在 `%TEMP%\lt15c\`；哈希如上）；日志仅含 unittest 输出，无异常/额外 skip（Anaconda 的 61 项为无 FastAPI/httpx 的预期 skip）。

> 说明：Anaconda 解释器**没有** FastAPI/httpx（实测 `importlib.util.find_spec` 为 false），因此 61 项 HTTP/CLI 用例按既有测试设计自动 skip；纯锁/观察者/重启测试（含 LT-15C 6 pure）在 Anaconda 全部通过（122 passed）。若要求 Anaconda 也运行 HTTP 用例，需先在 Anaconda 安装 FastAPI/uvicorn/httpx（本单未联网安装任何包）。

## 5. 备份、变更与哈希

### 5.1 编辑前备份（8 份；完整 pre/current MD5/SHA-256/bytes 见 `LT-WO-15C_BACKUP_RECORD.json`，7,511 B，SHA-256 `ce3ca61f819c78aa48f20f9e80884d43ab122efe8b0bcfa37ff85875e045b4d2`）

| 原文件 | 备份文件 | 备份 SHA-256 前 16 | 当前 SHA-256 前 16 |
|---|---|---|---|
| `platform/backend/api.py` | `api.py.bak_lt15c_pre_20261218_api` | `474e8345ef1b17f9` | `f508d60e96da291b` |
| `platform/backend/run_service.py` | `run_service.py.bak_lt15c_pre_20261218_run_service` | `2617bf1a361afdd3` | `ae9de2613ea8af93` |
| `platform/backend/README.md` | `README.md.bak_lt15c_pre_20261218_readme` | `a61960c6e4e12a32` | `1fa3e3bb057dd211` |
| `tests/test_platform_api.py` | `test_platform_api.py.bak_lt15c_pre_20261218_api` | `bf426d6ae6f15881` | `684126dc6d95b50a` |
| `tests/test_platform_replay_jobs.py` | `...bak_lt15c_pre_20261218_replay_jobs` | `0e06f24bb4a642aa` | `c7f4f44e432fdf52` |
| `tests/test_platform_local_replay_adapter.py` | `...bak_lt15c_pre_20261218_local_adapter` | `33f38e02346ad9e1` | `29bc491e481901f3` |
| `tests/test_platform_lt11c.py` | `...bak_lt15c_pre_20261218_lt11c` | `8518106c48f3a877` | `ec0d0d0bfdc0805d` |
| `tests/test_web_lt14.py` | `...bak_lt15c_pre_20261218_web_lt14`（编辑前即时备份） | `ed5416a1fb43e2e0` | `7615ed8609640112` |

所有备份均 `identical=true`（备份副本=编辑前原件），当前文件均已修改（`modified_since_backup=true`）。

### 5.2 修改/新增文件

- 修改：`api.py`（32,402 B；MD5 `57a7ae47…`）、`run_service.py`（140,806 B；MD5 `e5536a65…`）、`README.md`（150,006 B；MD5 `e5c2bc5c…`）、4 个平台测试、`tests/test_web_lt14.py`。
- 新增：`platform/backend/runs_root_lock.py`（14,915 B；MD5 `c3f09d1e…`/SHA-256 `7e66796c50d9bc4dbc6b458dd6095a070e1224a2ed08fc36cf30115c920a5a81`）、`tests/test_platform_lt15c_lock_readonly.py`（38,103 B；MD5 `0f741c41…`/SHA-256 `41b59172…`）、`LT-WO-15C_BACKUP_RECORD.json`、`LT-WO-15C_EVIDENCE.json`、`LT-WO-15C_VERIFICATION.md`、`LT-WO-15C_RECEIPT.md`、`LT-WO-15C_FILE_HASHES.json`。
- **pycache 清理说明**：本轮曾由 `py_compile`/测试生成 `platform/backend/__pycache__`、`tests/__pycache__`；收尾时删除这两个缓存目录（同时清掉此前会话遗留的 3.12/3.9 缓存；均为生成缓存，**源码/测试源码不受影响**）。最终两目录不存在；`platform/device/__pycache__`、`agentic_replayer/__pycache__` 未触碰（与 LT-15A 快照一致）。完整变更清单见 `LT-WO-15C_FILE_HASHES.json`（`removed_source=[]`）。
- 完整清单与哈希：`LT-WO-15C_FILE_HASHES.json`（含所有改动/备份/新文件/测试日志/证据/受保护资产摘要）。

### 5.3 未改资产复核（对比 LT-15A 终态与预快照）

- `runs/lt11c_stage_b_real_v1` 97 文件 `6b9dbc2949e021d4…`、`...__device` 89 文件 `7d2d07394f6b3136…`、`runs/lt13_device_replay_v81_negative_v1` 89 文件 `4bcfda0a78f613ed…`、`runs/lt15_repeat_real_v2` 96 文件 `c0bb220a4d70c2a0…`、`...__device` 89 文件 `5e5c1b9ce7c3ae4c…`：**全部未变**。
- `runs/` 22 目录（与 LT-15A post 一致）；全部 22 个 run 的 114 个关键文件与 LT-15A post 一致；无 `.replay_staging_*`；无默认锁文件（仓库根 `.runs.llm-tr-backend.lock` 不存在）。
- `uploads/` 499 文件 `2820d60275e69705…`；`platform/device/` 93 文件 `97c9c222c78ff5c0…`；`contracts/` `95cef8b4806a92d2…`；`packages/` `ed316446f3c112cd…`；`experiments/` `f81b79a04d16110f…`；`agentic_replayer/` `077b80b839c83ecf…`：均与 LT-15A 一致。
- 冻结 Replayer `D:\KEA\v1.0.3\Kea2\Reducer_kea\version_8.1\Replayer_Mode1.py` SHA-256 `eb226d00…e39b` 未变；未启动。
- `web/`：与 LT-15A 预快照比 = LT-15B 终态（18,018 文件；新增 14/更新 2/删除 0，全部为 LT-15B 会话资产，含其 `.bak_lt15b_pre_*`）；**LT-WO-15C 未改 web/**。`tests/test_web_lt15b.py` 未改。
- 未启动 AVD/设备/Replayer/真实 LLM；证据中所有服务 `launch_options.replay_adapter="none"`；`adb devices` 空、无 emulator/qemu；无真实模型调用。

## 6. LT-14 哈希守卫兼容更新（透明披露）

- `tests/test_web_lt14.py` 原有 `UNCHANGED_SHA256` 与 `web/docs/verify/lt14_file_hashes.json` 冻结旧 `platform/backend/api.py`（`474e8345…`）。本单获授权改 `api.py`（新 `f508d60e…`），因此更新前 web 27 中 **25/27 通过**，仅 2 项失败：
  - `test_scope_outside_web_and_old_runs_unchanged`：`platform/backend/api.py` 哈希不匹配；
  - `test_file_hash_manifest_zero_mismatches`：manifest 中 `platform/backend/api.py` 哈希不匹配。
- 处置：仅修改 `tests/test_web_lt14.py`（编辑前备份 `...bak_lt15c_pre_20261218_web_lt14`，SHA-256 `ed5416a1…`）：新增 `LT15C_AUTHORIZED_HASH_UPDATES = {"platform/backend/api.py": "<new>"}`，仅对该路径以新哈希重定基线；`UNCHANGED_SHA256` 的 `api.py` 项同步为新哈希；新增 `LT15C_SELF_UPDATED_PATHS = {"tests/test_web_lt14.py"}` 豁免该测试文件在 manifest 中的**自哈希**条目（文件不能包含自身修改后哈希）。**`web/` 与 `web/docs/verify/lt14_file_hashes.json` 未改**；其余冻结条目（device/replayer/contracts/lt11c/lt13/lt12c/m3 等）仍按原哈希严格校验。
- 更新后：web 27 **27/27 OK**（3.9 与 Anaconda）；31 含 LT-15B **31 OK**。此更新属于对授权后端改动的守卫重定基线，需司令部/ LT-14 负责人知悉；若要求 LT-14 侧正式改写 web manifest，需 web 负责人另开工单（本单按边界未改 web）。

## 7. 边界与未决

1. 仅验证本机 Windows NTFS 上 `msvcrt.locking` 行为；POSIX `flock` 分支已实现但本机未实测；网络盘/NFS/SMB 上的锁语义未验证，不建议跨机共享本地 `runs_root`。
2. 锁是合作型保护：只约束使用本后端 `RunService` 的进程；其他直接写 run 文件的工具不受约束。默认 `uvicorn api:app` 首次访问会构建默认可写 app 并取默认 `runs/` 锁；受支持启动器仍为 `api.py`。
3. 只读观察者不阻塞写者，也不提供跨 run 快照一致性（可能在 manifest 原子替换瞬间读到前后之一）；稳定对照请对静止/副本 root 使用。
4. `close()` 对正在阻塞于 adapter 的 replay worker 最多等待 5s 后释放锁；生产优雅退出期间若有活跃 replay，建议先等其 VERDICT（或接受重启后 fail-closed 恢复）；本单未执行真实 replay。
5. 本单未执行 LT-15D、未重跑 `lt15_repeat_real_v2`/未创建 `lt15_repeat_real_v3`；LT-15D 需在独占窗口由司令部另行下发，并按本单机制隔离对照/演示服务。
