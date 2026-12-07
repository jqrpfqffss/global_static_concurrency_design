# OpenCode 技术失败工件专项验收报告

修改基于本地 `optimize_ccc` 分支，空间对照基线为 `e2d8348a`。范围为 ECRA 的复核工作目录、SQLite 事件和证据归档。

## 故障原因与改动

原流程为每次调用写入 Packet、提示词、原始响应、stderr 和执行日志。变量进入 `TECH_FAILED` 后，结果写入器仍构建完整原件清单，将内容和结果收据存入 `evidence`。即使随后释放了工作副本，历史事件仍引用这些对象。语言、格式、摘要修正以及请求重试都会增加原件数量。

| 位置 | 改动 |
| --- | --- |
| `ecra/review.py` 的 `process_candidate`、`invoke`、`completed` | 每轮使用独立分发 UUID，调用前登记具体文件名。各阶段共用最小失败收据。数据库提交返回后，写入器立即清理该轮文件，再发出进度通知。 |
| `ecra/review_failure.py` | 生成和验证版本 2 的失败收据，校验分发事件及已发布终态。 |
| `ecra/scan_persistence.py` | `commit_review_result` 在事务内核对原分发、当前序列和水位。`start_failed_retry` 在 Worker 接手时才重排失败项。`ai_page` 提供队列统计和失败详情。 |
| `ecra/review_archive.py` | `reconcile_reviews` 恢复已封存的失败意图。`release_failed_dispatch`、`recover_failure_work` 按确切文件名释放。`validate_event_archives` 校验失败事件和历史归档。 |
| `ecra/review_integrity.py`、`ecra/workflow.py`、`ecra/review_session_cleanup.py` | 核对队列、收据和扫描身份，保持静态引擎、成功复核缓存及会话维护策略的兼容性。 |
| `ecra/garbage_collection.py` | 安全空间整理可识别已由历史审计索引绑定、可从不可变原件校验的旧失败工作副本。 |
| `ecra/studio/server.py`、`ecra/studio/query.py`、`studio/src/ReviewCenter.vue`、`SymbolAI.vue`、`ReviewFailure.vue`、`ecra/report.py`、`ecra/html_report.py` | Studio 启动时调用 `retry_published_failures` 补删残留。复核中心和变量详情都显示变量、定义跳转、阶段、原因、次数和重试状态。成功详情保留原件入口。 |
| `scripts/benchmark_review_storage.py`、`validate_review_failed.py`、`validate_native_review_ui.py`、`validate_opencode_project.py` | 空间基准增加同样本的失败模式。验收脚本按失败事件与成功原件分别核对。 |
| `tests/test_failed_review_retention.py`、`test_review_session_cleanup_live.py`、既有阶段测试及 `studio/tests/` | 增加真实提交边界、文件锁、批量和历史兼容用例，更新原有失败断言和浏览器验证，重新构建 `ecra/studio/web/` 供上位机直接使用。 |

## 保存内容与故障恢复

新记录保存 finding_id、静态分类、扫描指纹、分发 UUID、基础事件序列、失败阶段、异常类型、限长原因、带时区的失败时间、本轮尝试次数和小型修正计数。累计尝试数与本轮不同时另存累计值。SQLite 保留既有状态、序列、摘要及快照水位。symbol_id、名称和定义位置由 `scan.db` 查询。失败没有有效风险判定。重试资格来自当前状态及中断的重试分发标记。

提交后的失败轮次释放自己的 Packet、主提示词、各阶段提示词、stdout/JSONL、stderr、执行过程收据及登记的暂存副本，涵盖超时部分输出。重试从静态权威库重新构造 Packet 和提示词。失败写入路径跳过原件清单、`archive_receipt` 和内容寻址复制，扫描检查点沿用 `archive_audit` 的固定清单。静态证据、已成功的历史答案、原始收据、调用链及显式手动导出按其原有引用保存。

提交失败会留下恢复意图和工作文件，继续复核时可核对完整意图的摘要并补交。Studio 重启会在后台核对已经发布的失败事件和水位，自动补删已结束调用的工作文件。文件被 Windows 占用时会简要记录，先释放其它文件，保留该轮工作日志供重试。进程仍在执行或文件归属无法证实时会保留。兼容的纯文件队列继续写入一份小型结果 JSON 和队列，历史成功答复可按摘要回读。

OpenCode 自身的会话数据库沿用已有的 `review.session_cleanup` 策略。企业共享库及用户历史会话仍按原有维护范围处理。下列数字衡量 ECRA 扫描工件。

## 旧扫描的使用与清理

Studio **安全空间整理 → 生成回收预览** 检查扫描库身份、数据库完整性、历史事件、当前及历史审计索引。原路径、内容摘要及不可变原件均能核对的工作副本，可以选择 **确认隔离暂存**。隔离后可 **恢复原路径**，核对后也可 **确认永久释放**。

旧事件所绑定的 SHA-256 对象、历史审计索引及有效 DONE 原件必须保留。缺少可寻址原件、字节摘要不同、来源无法证明或仍属于活动调用的文件也会保留。删除它们可能破坏历史包校验或丢失唯一恢复依据。此版本不批量重写旧事件、结果包或人工确认记录。验收使用隔离副本，未对用户的扫描执行回收。

两份已有扫描 `sync-ui-24dc3f80` 和 `sync-ui-dfff2c3e` 的隔离副本均可打开，两库的 SQLite 完整性检查均返回 `ok`。两份副本各有 7 项复核记录，其中 6 项 DONE、1 项待复核。另用旧协议的测试扫描验证当前失败详情、隔离和永久释放，确认仅剩的一份历史原件仍然存在。

在本机原始提交和当前源码上分别计算，静态分析引擎指纹与成功复核的实现缓存键均与修改前一致。用新版本继续复核已有扫描时，仍沿用已有的静态身份和有效成功收据。

## 空间实测

Windows，同一组 100 个变量，4 个 Worker。每项执行一次 ANALYZE 和两次 LANGUAGE_FIX。可复现的执行器给出相同的失败答复，使用实际 Packet 生成器、SQLite 发布、证据归档和检查点。基线与当前代码在隔离目录中运行同一份新版基准脚本，命令为 `py -3.10 -m scripts.benchmark_review_storage --failures --counts 100 --workers 4`。

| 每 100 个失败变量 | 修复前 | 修复后 |
| --- | ---: | ---: |
| 整个扫描目录逻辑字节 | 5,135,732 | 335,924 |
| 文件实际分配字节（按文件身份去重） | 6,459,704 | 335,936 |
| evidence 逻辑字节 | 3,652,955 | 27 |
| evidence 文件数 | 504 | 1 |
| reviews.db 字节 | 1,298,432 | 151,552 |

该样本节省 4,799,808 个逻辑字节（93.46%），实际分配减少约 94.80%。剩余的一个 evidence 文件是扫描级审计索引。对照执行器不创建 OpenCode 原生会话数据库。项目中的实际节省量取决于 Packet 大小、原始响应长度、修正次数和既有历史对象。

## 功能验收

| 场景 | 观察结果 |
| --- | --- |
| 用户提供的 LANGUAGE_FIX 案例 | `GS-017cde26380baaf4` 保存三次调用、失败阶段及 `evidence.2.claim` 原因。重新生成 Packet 复核成功。其间另一个 DONE 收据、静态库字节与人工确认历史保持一致。 |
| 其他失败阶段 | 覆盖 ANALYZE 接口报错、超时部分输出、非零退出、格式校验及 FORMAT_FIX、SUMMARY_FIX 次数耗尽。变量准备失败记录实际调用次数 0。任务级 OpenCode 初始化失败沿用 PENDING，修复启动条件后可以继续。 |
| 100 项连续失败 | 逐项进度回调读到已提交的事件，并验证该项工作文件已经释放。在第 1、50、100 项插入审计检查点，evidence 文件数保持为 1。4 个 Worker 仅重试这 100 项，再次失败后每项本轮次数均为 1。 |
| 60 DONE、30 TECH_FAILED、10 PENDING | 8 个 Worker 生成混合结果，校验 60 份成功收据。仅重试时实际调用的身份集合恰为 30 项，保留 10 项待办及其原有文件。 |
| 暂停与重启 | 已结束和未派发的项保留原状态。被中断的失败重试仍计入可重试集合。覆盖 SQLite 实际写锁、Windows 实际文件占用、提交边界硬退出、分阶段删除中断、封存意图损坏和诊断写入空间不足。 |
| 存量、人工及结果包 | 旧失败详情可以显示，具备原件的历史工作副本可隔离。完整包导入后，状态、进度、人工确认历史和成功原件校验通过。同一变量经历 DONE → TECH_FAILED → DONE 后，仍可核对第一次成功的答案、执行收据和原件。 |
| 实际 Studio 与 OpenCode | 使用本机安装的 OpenCode 1.18.35、Chrome、真实任务子进程和隔离的回环模型端点。注入一次服务错误后，两个 Studio 页面均显示该变量的原因，定义可打开，页面没有请求失败原件。点击“仅重试技术失败”后任务完成，结果转为 DONE，另一个 DONE 保持原样。开启会话清理的案例还从共享测试库回读了历史手动会话，并核对了成功会话的删除记录。 |

受控模型端点用于复现协议、错误和重试，不使用企业账号。磁盘耗尽采用 I/O 错误注入，进程中断使用真实子进程强制退出。

## 回归结果

Windows、Python 3.10。全仓收集 251 个测试文件、2,219 个测试项。按测试标识合并分组执行、环境复测和显式启用的本机集成用例，最终 2,215 项通过、1 项失败、3 项跳过。参数化用例单独计数，`unittest` 的子断言和重复运行只计入所属测试项一次。Studio 前端另有 41 项通过，Vite 生产构建通过。

- **本机集成。** `test_review_session_cleanup_live.py` 的 11 项全部通过，涵盖真实 CLI 和 Studio、1/4/8 Worker、共享库历史、启动失败重试、暂停与恢复。多套独立集成任务同时运行时，8 Worker 首次运行的 9 项业务复核全部成功，其中一个成功会话的可选维护接口超时，账本记为可补偿。单独按原配置复测耗时约 103 秒，9 个成功会话均完成清理和收据校验。
- **基线既有失败。** `test_serial_diff_stress.py::SerialDiffStressTests::test_real_fixture_baseline_and_delta` 的 H01、H02、H03、H04、H05、H06、H08、H10 没有进入该用例期望的 Git 差异选择集合。同一用例在原始 `e2d8348a` 和本次工作树中复现相同断言。保留了原断言和静态风险算法。
- **跳过。** 两项需要显式启用的外部模型业务语料用例 `test_live_six_cases`、`test_live_opencode_reviews_new_fixtures`，以及需要实际中文物理安装路径 ARM GCC 的 `test_actual_physical_chinese_toolchain_and_stdint_parse`。
