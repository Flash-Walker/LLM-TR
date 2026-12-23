# LT-WO-10 备份流程整改说明（LT-WO-12 / D8 记录）

## 1. 事实记录

LT-WO-10（2026-12-17）在修改已有文件时**没有先创建 `.bak` 备份，也没有在修改前记录 MD5**，不符合后续“改已有文件必须先 `.bak` + 记录 MD5”的要求。涉及的已有文件：

| 文件 | LT-WO-10 修改时间 | 当时情况 |
|---|---|---|
| `platform/device/device_reset.py` | 2026-12-17 14:25:41 | 增加可选 `--script-path` / `--preset-path`、`build_arg_parser()`；**未先建 `.bak`，未记录修改前 MD5** |
| `platform/device/README.md` | 2026-12-17 14:43:39 | 追加 LT-WO-10 文档；**未先建 `.bak`，未记录修改前 MD5** |

其余 LT-WO-10 新增文件（`replayer_adapter.py`、`device_replay.py`、`validate_replay_result.py`、`tests/test_device_replayer.py`）是新文件，不需要 `.bak`。

## 2. 旧版可恢复性核查（禁止伪造历史备份）

已做只读搜索：

- 在工作区 `D:\KEA\LLM-TR` 及 `C:\Users\Lenovo\AppData\Local\Temp` 搜索 `device_reset*.py*`：只有当前 `platform/device/device_reset.py` 和旧的字节码缓存 `platform/device/__pycache__/device_reset.cpython-312.pyc`（2026-12-17 12:00:39）。
- 搜索 `README.md.bak*`：无 LT-WO-10 之前的 README 备份。
- 没有 git 仓库/提交历史可用于恢复；没有可靠的 LT-WO-10 前 `device_reset.py`/`README.md` 源文件副本。
- 未尝试反编译 `.pyc` 来伪造旧源码，也没有把当前文件或重建内容冒充“历史 `.bak`”。**未补造历史备份，未回滚/覆盖当前实现。**

当前（LT-WO-12 修改 README 之前）记录：

| 文件 | MD5 | SHA-256 | bytes |
|---|---|---|---|
| `platform/device/device_reset.py` | `52dc0092574c51d46d1565124e5a2527` | `95d66b387e04c1bfb2486780e556ba10a616f71c491cb03b97ecd54f63ed1e30` | 5887 |
| `platform/device/README.md`（LT-WO-10 版，即 LT-WO-12 修改前） | `1e40981b000d6333482630e6f7efb813` | `4fa71caa6acc4fc324b8ac6d21aeb4713d923e673ebced3e4f377128efba057b` | 21932 |

## 3. LT-WO-12 的执行情况

- `device_reset.py`：LT-WO-12 **未修改**；其当前哈希仍为 MD5 `52dc0092574c51d46d1565124e5a2527` / SHA-256 `95d66b387e04c1bfb2486780e556ba10a616f71c491cb03b97ecd54f63ed1e30`。若后续需修改，将先建 `.bak_lt12_pre_<date>` 并记录 MD5。
- `README.md`：LT-WO-12 修改前已创建备份 `platform/device/README.md.bak_lt12_pre_20261217`，其 MD5 与修改前 README 完全一致：`1e40981b000d6333482630e6f7efb813`（SHA-256 `4fa71caa6acc4fc324b8ac6d21aeb4713d923e673ebced3e4f377128efba057b`，21932 bytes）。该备份是**本次修改前**的真实副本，不是历史回填。
- LT-WO-12 修改后的 `README.md`：MD5 `17380c77a323a64fbecd549efbb3b73b`，SHA-256 `d071abaf83ff84f27068c0cf05d9a9897a743f3e5b1a3b4b775e1c72429b6128`，38484 bytes（新增 LT-WO-12 章节、文件表与整改记录）。备份文件保持修改前原样。
- 其余现有文件（`device_replay.py`、`replayer_adapter.py`、`validate_replay_result.py`、`tests/test_device_replayer.py` 等）LT-WO-12 未修改；新增的 Oracle/文档/测试文件均为新文件。

## 4. 后续规则（自 LT-WO-12 起执行）

1. 修改 `platform/device/` 下任何**已存在**文件前，先创建 `<file>.bak_<task>_<YYYYMMDD>`（与现有仓库 `.bak_*` 命名习惯一致），并记录原文件 MD5（同时建议记录 SHA-256、bytes）。
2. 将备份路径与 MD5 写入本整改说明或 README 的“备份/整改记录”。
3. 不可恢复的旧版不得伪造；只能如实记录缺口。新文件不需要 `.bak`。
4. 不修改历史 `runs/lt10_replay_*`；LT-WO-12 的复评均在新的 `runs/lt12_*` 目录中进行（复制证据重新计算路径/哈希）。
