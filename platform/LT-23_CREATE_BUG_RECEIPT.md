# LT-23 Wikipedia create Bug 全流程回执

- 任务：LT-23（Wikipedia 非崩溃 create Bug；Kea2 录制 → 可上传 `.zip` → 平台提交 → 真实 DeepSeek Reduction → emulator-5556 真机回放 + 独立 Oracle）
- 完成时间：2026-12-22（Asia/Shanghai）
- 最终交付结论：**PASS**（真实 DeepSeek Reduction 通过 9/9 确定性校验；emulator-5556 真机回放 `COMPLETED`；独立 Oracle `TARGET_VIOLATION`，`target_reproduced=true`）

## 1. Bug 定位与样本

- Bug 本体：Wikipedia Saved 页创建阅读列表时，列表名含 `<` 会导致已创建列表标题在 Saved 页被截断到 `<` 之前；属性断言“Saved 页存在完整新列表名”失败（非崩溃 Bug）。
- 目标 APK：`org.wikipedia.alpha`，实际安装/回放版本 `2.7.50550-alpha-2025-11-17` / `versionCode 50550`；APK 路径 `D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename_tutorial_r1_v1\app\org.wikipedia.alpha-2.12.0-vc149.apk`，SHA-256 `fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1`，与 Pixel_9_b target 冻结值一致。
- 属性/脚本：基于 `_tools_wiki\wiki_seed71.py`（SEED=71，首个生成列表名 `P$<bHtzH`，预期截断 `P$`）创建录制专用副本 `_tools_wiki\wiki_seed71_precheck.py`，仅将 `@prob(0.7)` 改为 `@prob(1.0)` 以命中仓库既有 BL160 precheck-on-start 路径，使属性在冷启动 GUI 上直接首轮执行、无前置 Monkey 点击污染；输入与断言内容与 seed71 相同。
- 录制命令（emulator-5556，BL160 precheck 生效，`MonkeyStepsCount=0`）：
  `kea2.exe run --serial emulator-5556 --driver-name d --packages org.wikipedia.alpha --running-minutes 3 --max-step 2 --throttle 1500 --take-screenshots -o D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_create_lt23_20261222_v4 propertytest discover -p wiki_seed71_precheck.py`
- 录制结果：`Fails:1 / Errors:0`，`No crash was found in this run`；29 事件 trace（ScriptInfo 8 / Script 20 / Monkey 1），首轮 fail 位于源行 1–7：
  - line 1 `ScriptInfo start`，line 2–4 点击 Saved/overflow/Create new list，line 5 `setText("P$<bHtzH")`，line 6 点击 OK `[842.0,1060.0]`，line 7 `ScriptInfo fail`。
  - 后 3 轮为 pass 轮，line 29 为尾部 Monkey scroll，均不属于目标 fail 轮。
- 动作目标 == 断言对象校验：
  - line 6 点击点 `[842,1060]` 命中弹窗 OK 按钮；`screenshots\screenshot-0-095822996.png` 显示输入框为 `P$<bHtzH` 且 OK 按钮位置被红框标出；click 后 `xml\1-175829184-00003.xml` 显示弹窗已关闭、Saved 页新行 index 3 标题为 `P$`。
  - 动作目标错位负向对照（合成 dialog XML，使 click `[842,1060]` 命中 description 输入框）：Oracle 明确返回 `PRECONDITION_MISSING / ACTION_TARGET_MISMATCH`，不判 `TARGET_VIOLATION`。

## 2. 尝试记录（保留证据，不静默覆盖）

1. `LLM_TR\wiki_create_lt23_20261222`：脚本相对路径错误导致仅跑 Monkey，无属性执行；不作为目标 trace。
2. `LLM_TR\wiki_create_lt23_20261222_v2`：seed71 录制成功，`Fails:1`，fail 轮为 lines 2–8；已打包为 `packages\wiki_create_lt23_r1_v1_platform_package.zip`，上传 `pkg_c18adc1115752c0f`，真实 DeepSeek run `lt23_create_ds_5556_01` 通过 9/9 校验但保留候选含 line 1 `Monkey click Edits`。真机回放时新装镜像的 Edits/Activity 入口弹出 onboarding，导致 `setText` 前定位失败、回放 `EXECUTION_UNRESOLVED`（`STUCK`）。保留为失败尝试证据，不修改其 run/报告。
3. `LLM_TR\wiki_create_lt23_20261222_v3`：同初始 Monkey 点击 Edits 问题，未用于最终包。
4. `LLM_TR\wiki_create_lt23_20261222_v4`：BL160 precheck-on-start + seed71_precheck，首事件即目标属性，**最终采用**，见上节。

## 3. 可上传 `.zip` 与 create 专用契约

- 最终包：`D:\KEA\LLM-TR\packages\wiki_create_lt23_r2_v1_platform_package.zip`
  - 大小 51,105,358 B，SHA-256 `2db107e6b80033d8ab975f7163cec02bbb90b55e04544a57032490c62cf3f272`，63 条目，flat 布局；package_id `pkg_2db107e6b80033d8`。
  - 内容含 `steps.log`、`xml/*.xml`、`screenshots/*.png`、`app/org.wikipedia.alpha-2.12.0-vc149.apk`、`property/wiki_seed71_precheck.py`、`restart/RestartWikiRename_bl291.py`、`restart/preset_3lists.db`、`evidence/*`、`manifest.json`、`canonical.json`、`device_profile.json`、`platform_package.json`、`vc/violation_checks.py`（仅哈希，不执行）、`oracle/input_contract_clean_reset.json`、`oracle/reference_reset_after.xml`。
- Profile 核验：`device_profile.json` `profile_hash=6b691b9ba616df9dfecca96ccbab52de8afbe08d72f0b2d8a11c25d1e524dec4`，stable fields 哈希 `4fdfdbd83dcfb8f78e6e8b2b75de8b96ee395f93e58178dac4257dc238b37eb0`，与 Pixel_9_b 冻结值一致；APK 哈希一致。
- 新 create 契约已冻结：`experiments\wiki_create_lt23_r2_v1\oracle\wiki_create_lt23_r2_v1_clean_reset.json`（SHA-256 `373d5b97d2f7f404642c8067bc9be3e2df5379b3ea21bbfe0bc78424ef288b90`），`assertion_mode=create_new_row`：
  - `expected_new_name="P$<bHtzH"`，old sentinel `__NO_OLD_TARGET_CREATE__`；
  - reset 基线要求 Saved 页 alpha/beta/gamma 三行顺序及几何锚点一致、弹窗关闭、expected/prefix 均不存在；
  - 创建后断言要求目标行 index 3 绑定到记录几何（`[42,1831][804,1888]`）+ 前文 context gamma/beta/alpha + 标题为完整 expected 或 strict prefix；错行/位移会 fail-closed 为 `PRECONDITION_MISSING`；
  - 冻结参考 reset XML：`oracle/reference_reset_after.xml`，SHA-256 `bc74a9c86b815d7df0457eb7f3f266eb4dbfec42610b634bac21bc6e481d4433`。
- 源码变更（改前 `.bak`+哈希备份）：
  - `platform\device\clean_reset_binding.py`：增加 `wiki_create_lt23_*_clean_reset` create-mode 校验分支；改动前/备份 SHA-256 `35920908d71cad69746fe4f97cb4763f61fe4959544e0560685afd35b29d328c`，改动后 `c7af98a0488715b34443758c72439aa2e28268d35e11a816ad62f681796d98e4`；备份文件 `.bak.lt23_20261222`。
  - `platform\backend\local_replay_adapter.py`：当上传包同时含 `oracle/input_contract_clean_reset.json` 与 `oracle/reference_reset_after.xml` 时向 `device_replay.py` 显式传 `--oracle-contract` / `--reference-reset-xml`；仅含其一则 fail-closed；不含则保持旧默认行为。改动前/备份 SHA-256 `b9de09e487c6b07a8e16482c10cea876a5f30a38ce32dbbed778a06812c59546`，改动后 `ccfdf5963984ec63ac5e2d915170e91cfd0c008a38b8648f08a0e5437427f919`；备份文件 `.bak.lt23_20261222`。
- 离线校验与负向对照（`experiments\wiki_create_lt23_r2_v1\validation\*.json`）：
  - clean-reset precheck：`valid=true`，titles `['alpha','beta','gamma']`，0 failure。
  - 录制 fail XML 独立 Oracle 正向：`TARGET_VIOLATION / target_reproduced=true`，`target_title='P$'`。
  - **行位扰动对照**：交换 P$ 与 alpha 行 → `PRECONDITION_MISSING`，codes `CONTEXT_ROWS_MISMATCH,PREFIX_OUTSIDE_TARGET_SLOT`；行几何下移 120px → `PRECONDITION_MISSING`，codes `TARGET_ROW_GEOMETRY_MISMATCH,LONG_PRESS_POINT_NOT_IN_TARGET_ROW`。
  - 完整名负向：将标题替换为 `P$<bHtzH` → `NOT_REPRODUCED`。
  - 动作目标错位负向：`PRECONDITION_MISSING / ACTION_TARGET_MISMATCH`。
  - reset 扰动（alpha 改名 alphaX）：`valid=false`，`failure_codes=['baseline_titles']`。
  - 旧 tutorial rename 契约回归：`valid=true`，未破坏旧路径。

## 4. 平台提交与真实 DeepSeek Reduction

- 上传：`POST /api/packages` → HTTP 201，`validation.valid=true / PASS`；7 项上传离线检查全 PASS（zip_safety、zip_limits、required_files、device_profile、canonical、vc_violation_checks、trace_organization 29 events）。
- 显式 real-model 提交：run_id `lt23_create_ds_5556_02`，package_id `pkg_2db107e6b80033d8`，`reduction_adapter=real-model`。
- 后端 opt-in 启动参数：`python -X utf8 -B platform\backend\api.py --port 8000 --replay-adapter local-device --allow-real-device --allow-oracle-verdict --reduction-adapter real-model --allow-real-reduction --reduction-config-source providers-file --reduction-provider deepseek`；默认模式保持 `mock`，仅 DeepSeek（`deepseek-chat`），未接 Qwen。
- 运行结果：
  - `manifest.mock=false`、`manifest.real_model_called=true`、`reduction.selection=explicit`、`reduction.effective=real-model`、`reduction.model=deepseek-chat`。
  - `reducer_model_call.json`：`call_id=llmcall-6347db444aa7`，`status=ok`，`http_status=200`，`model=deepseek-chat`，`config_source=providers-file`，usage prompt 3276 / completion 164 / total 3440。
  - 候选 keep：7 条 `wiki_create_lt23_r2_v1-line-000001..000007`（完整目标 fail 轮，无前置 Monkey 点击，无尾部 pass 轮）。
  - 确定性校验：**9/9 PASS**（parse、context、non_empty、out_of_bounds、duplicates、order、anchors 3/3、action_guard 5、pbt_boundary_guard `['pbt-01']`）。
  - `vc/violation_checks.py` 仅哈希记录，未执行。
  - 凭据卫生：run/解包/日志中未出现 Bearer、`providers.json`、provider entry、API key 或真实密钥；通用字符串扫描的 `Authorization`/`sk-`/`api_key` 命中均来自 canonical 文本或 APK/Android dumpsys/截图二进制误报，后端日志实际敏感模式命中为 0。

## 5. emulator-5556 真机回放 + 独立 Oracle

- 回放入口：`POST /api/runs/lt23_create_ds_5556_02/replay`；仅操作 `emulator-5556`，回放前停止手动 5556 实例，由 `device_replay.py` 启动 Pixel_9_b / 5556；5554 未执行任何 adb 命令。
- 设备/契约选择：从上传包 `oracle/input_contract_clean_reset.json` 读取 create 契约（runtime `source_path` 位于 `runs\lt23_create_ds_5556_02__device\oracle\input_contract_clean_reset.json`，SHA-256 `373d...88b90`）；clean-reset precheck 与 reset-after binding 均 `valid=true`，reset 后 Saved 页为 `['alpha','beta','gamma']`。
- Replay 执行：
  - `execution_status=COMPLETED`；`replayer_result_v81.json`：`bug_reproduced=true`，`protocol=strong`，`total_events=7`，`ok=5`，`fail=0`，`scriptinfo_fail=1`，`stuck=false`，`locator_failures=0`，`c_unresolved_count=0`。
  - `replay/xml/replay_after.xml` 实际观察：Saved 页 titles `['alpha','beta','gamma','P$']`，目标行 index 3 标题 `P$`、bounds `[42,1831][93,1888]`（与冻结契约 row3 几何一致）。
- 独立 Oracle：`oracle_result.json` → `oracle_status=TARGET_VIOLATION`、`target_reproduced=true`、`target_binding.binding_ok=true`、`status=TARGET_ROW_BOUND_TRUNCATED_PREFIX`、`observed_titles=['alpha','beta','gamma','P$']`、`target_row_index=3`、`expected_new_name='P$<bHtzH'`；Oracle 版本 `independent-wiki-rename-oracle-1`（create 模式），未使用历史属性脚本作为独立 Oracle。
- 平台最终 run：`state=VERDICT`，`verdict.execution_status=COMPLETED`、`verdict.oracle_status=TARGET_VIOLATION`、`verdict.target_reproduced=true`。

## 6. 测试

- 定向平台测试：71 tests OK（skipped=1），涵盖 `test_device_oracle_clean_reset`、`test_device_oracle`、`test_platform_local_replay_adapter`、`test_device_replay_lt12c_flow`、`test_platform_lt21_real_reduction`。
- 追加回归：97 tests OK，涵盖 `test_platform_lt22_per_run_selection`、`test_platform_api`、`test_platform_reducer`、`test_p0`。
- 日志：`experiments\wiki_create_lt23_r2_v1\validation\unit_tests.log`、`unit_tests_more.log`。

## 7. 运行态与清理核验

- 后端：验收后已停止；port 8000 无监听；`.runs.llm-tr-backend.lock` 存在且可独占打开 `LOCK_RELEASED=True`，锁文件 SHA-256 `a0fe6f0846dbe193e796a452071f700ab5b39bc33bde7e8606b9306db7808323`。
- emulator-5556：回放后自动执行 `adb -s emulator-5556 emu kill` 并停止；`adb devices` 中无 `emulator-5556`；`cleanup_verification.json` `clean=true`、`target_port_in_use=false`、`port_5554_in_use=false`、`ime_restored=true`。回放结束后 18:06 外部进程另行启动了 `emulator-5554`（本次 LT-23 未触碰、未发送任何 5554 命令，保留原状）。
- 历史文件：未修改历史 runs、旧报告、旧冻结清单及旧 rename 包；r1 失败尝试完整保留。

## 8. 关键证据路径

- 录制：`D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_create_lt23_20261222_v4\res_2026122217_5802255491`（`output_...\steps.log`、`xml\1-175829184-00003.xml`、`output_...\screenshots\screenshot-0-095822996.png`）；日志 `C:\Users\Lenovo\AppData\Local\Doubao\User Data\Default\.doubao\agent_mode\workspace\sessions\38449001394529538\agents\o_000ou9EIbnB\lt23_record_v4.log`
- 打包/实验：`D:\KEA\LLM-TR\experiments\wiki_create_lt23_r2_v1`（`build_package.py`、`canonical.json`、`oracle\wiki_create_lt23_r2_v1_clean_reset.json`、`validation\`）；zip `D:\KEA\LLM-TR\packages\wiki_create_lt23_r2_v1_platform_package.zip`、构建报告 `...build.json`
- 平台 run：`D:\KEA\LLM-TR\runs\lt23_create_ds_5556_02`（`manifest.json`、`candidate_keep.json`、`validation.json`、`reducer_model_call.json`、`reducer_raw_response.txt`、`replay-result-1.json`）
- 真机回放/Oracle：`runs\lt23_create_ds_5556_02\replay\{summary.json,oracle_result.json,pre_replay_gate.json,clean_reset_contract_precheck.json,clean_reset_binding_validation.json,cleanup_verification.json,xml\replay_after.xml,screenshots\replay_after.png}`
- 证据哈希清单：`D:\KEA\LLM-TR\experiments\wiki_create_lt23_r2_v1\validation\LT23_EVIDENCE_MANIFEST.json`
- r1 失败尝试保留：`D:\KEA\LLM-TR\runs\lt23_create_ds_5556_01`、`packages\wiki_create_lt23_r1_v1_platform_package.zip`