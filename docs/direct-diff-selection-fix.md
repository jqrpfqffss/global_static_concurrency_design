# 直接差异选择修复验收记录

日期：2026-12-04。工作区：`H:/global_static_concurrency_design`。

## 1. 修复结论

旧默认集合使用“非 EXCLUDED”，把有直接变化证据、仅间接受影响和缺少排除证明的对象混在一起。入口扇出、解析证明不完整和构建输入变化使 UNCERTAIN 接近全量时，默认展示和复核也随之接近全量。

现在由独立的直接证据集合决定默认范围。原影响图、UNCERTAIN 传播、排除证明、风险结论、全量分类计数和覆盖账本保留。直接待核实对象仍为 UNCERTAIN，继续进入 selected，并从 conservative 扣除；没有通过改分类减少数量。

起始工作区无已有修改；读取了用户提供的全局 AGENTS 规则、README、pyproject 与相关差异开发约定，仓库及其父目录未发现额外 AGENTS.md。全程直接执行，未切换工作分支、重置代码、提交、推送或删除历史扫描数据。测试使用独立数据目录，未改用户数据根配置。

## 2. 修改文件

| 文件 | 关键变化 |
|---|---|
| `ecra/diff_impact.py:9`、`:16` | IMPACT_SCHEMA=2；独立 direct 集合及来源证据；双版本访问；仅向祖先补容器；原分类算法保持。 |
| `ecra/diff_dependencies.py:284` | 从原始访问记录保存直接证据引用；排除继承/重叠补边、API 推测和不完整指针目标；保留已解析的动态下标行、唯一完整指针目标。 |
| `ecra/extract.py:24` | 复用既有 Clang 声明打印能力，仅增加单声明摘要；避免逗号声明继承前一变量初始化文本，识别同尺寸真实类型变化；不替换原分类摘要。 |
| `ecra/git_diff.py:16`、`:844`、`:928`、`:1008` | SUMMARY_SCHEMA=12；统一身份转换、selected/conservative/全量账本分离；对象与行计数；默认 finding 和展示过滤。 |
| `ecra/diff_selection.py:10`（新增） | 权威 selection_scope、必需字段和计数校验、legacy 识别、共享动态文案。 |
| `ecra/diff_review.py:15`、`:65` | 当前选择与基准人工复核权限分开；不丢历史确认。 |
| `ecra/studio/query.py:52`、`:233`、`:306`；`ecra/studio/server.py:435`、`:552` | selected/direct 等价；保守/全量明确查询；基准对象也先限定 scope 再分页计数；非法范围报错；详情按范围读取。 |
| `ecra/report.py:295`；`ecra/html_report.py:1185`、`:1260`、`:1442`；`ecra/cli.py:752` | 默认条目、动态摘要、基准行、容器展开和行级静态计数一致；保留独立对象级风险指标。 |
| `ecra/native_consumers.py:176` | 小型状态/复核投影保留 schema、选择身份和计数，不从全图重建默认列表。 |
| `ecra/review.py:598`；`ecra/workflow.py:145`、`:431`、`:766`、`:962`、`:1025` | 所有复核运行模式校验选择口径；检查点持久化版本；legacy 在恢复树/写收据前阻止新复核；状态分别报告覆盖、展示及任务数。精确版本兼容允许旧全量扫描继续使用，未来静态代码变化仍失效。 |
| `ecra/studio/excel.py:63`、`:226`；`ecra/studio/excel_jobs.py:72`、`:135` | 默认筛选导出使用 selected；显式 conservative/all 保留；固定所需基准证据；任务、幂等请求、收据绑定选择版本。 |
| `studio/src/App.vue`、`ScanDiff.vue`、`diffPresentation.ts` | 直接对象/容器/行数、全量归账、范围切换、legacy 提示、基准详情和删除文案；同步构建 `ecra/studio/web/index.html` 及哈希资源。 |
| `tests/test_diff_direct_selection.py`（新增） | T1–T16 行为边界、真实 HTTP/异步 Excel、恢复队列、删除/缺口/身份和分类不变对照。 |
| `tests/test_diff_focus.py`、`test_diff_impact_contract.py`、`test_diff_private_isolation.py`、`test_diff_evidence_order.py`、`test_diff_graph_index.py`、`test_git_diff.py`、`test_git_diff_storage_shape.py`、`test_studio_filters.py` | 更新旧 selected 断言，同时保留或加强全量分类、图证据、风险变化、覆盖与查询断言。 |
| `tests/test_engine_digest_coverage.py` | 精确前代全量检查点兼容；不接受不同风险分析代码。 |
| `scripts/verify_direct_selection.py`、`scripts/direct_selection_sample.py`（新增） | 隔离测试运行器和真实 C 提取的跨消费端计数复现。 |

## 3. 数据契约

- **direct** 是选择维度，不是风险分类。种子来自自身声明/类型/布局/初始化/实际访问变化，或源码/宏语义确实变化的函数在基线、当前两侧的直接访问并集。原始解析位置、access_id、函数 ID、证据侧与原因保存在 `direct_evidence`。
- `DIRECT_REASONS` 只用于这些独立来源，未按传播得到的同名理由筛选。一般 callee 可达性、UNCERTAIN、缺少证明、全局头文件标记不产生种子。
- **selected** = direct 对象加必要祖先容器；`selected_symbol_ids == direct_symbol_ids`（归档身份域）。容器不向下选兄弟成员。
- **conservative** = 原 UNCERTAIN 行集合减去全部 direct 行，包含对应容器的扣除。两者交集为零。
- **object_accounting** 保留两侧全部已识别对象与容器、原始分类、原因、覆盖证据引用。明确间接影响可同时不在 selected/conservative 中，不能据此丢记录。
- **comparison_objects / conservative_objects** 是预计算的两种范围；`scope=all` 和原 accounting 查询仍明确访问全量。
- **selected_impact_counts** 只统计 selected 中非容器对象的 DEFINITE/UNCERTAIN/EXCLUDED；不替换全量 `impact_counts`。
- **selection_scope** = `DIRECT_EVIDENCE_WITH_ANCESTOR_CONTAINERS_V1`。新数据缺字段、计数不一致或未知口径直接报错，不回退全量，不将缺失值解释为零。

身份运算先使用现有 canonical comparison object_id，发布时映射为当前侧 symbol_id；仅基线存在时使用基线 symbol_id。容器没有另一套独立身份域，也有自己的 symbol_id；`direct_container_ids` 是 direct 的子集。列表/导出行使用 `(symbol_id, evidence_side)`，不按名称或易变行号合并。同文件移动沿用现有 rename 映射，不同文件同名 static 不合并。

| 量 | 口径 |
|---|---|
| `selected_row_count` | comparison_objects 的展示行数，含基准侧和容器；分页、HTML 和行级分母使用此集合。 |
| `selected_object_count` | selected 中非容器行数。 |
| `selected_container_count` | selected 中独立容器 ID 数；对象数+容器数=行数。 |
| `selected_static_counts` | 同一 selected 行集合的静态分类计数；容器单列，分子分母单位一致。 |
| 既有对象级风险指标 | 保留独立的当前实际存储对象口径，HTML 明确标注，不与行级分母混用。 |
| 复核候选/任务数 | 沿用 `review_targets` 的 finding/样本规则；只限定到 selected。容器仅分组，不人为创建任务。进度按实际去重任务集合。 |
| 全量覆盖 | `identified_object_count` 和 `impact_counts` 按非容器对象，`container_count` 单列；object_accounting 包含两者。 |

删除变量、字段、函数及删除访问使用基线证据。已删除整文件中的对象保持 DELETED；文件仍在但对象消失时沿用 ABSENT_IN_BUILD，明确“已从当前活动构建删除；源码删除或条件编译变化待区分”，不冒充更强的删除证明。解析失败造成记录缺失仍是 EXISTENCE_UNCERTAIN，不作为删除直接证据。当前复核引擎要求当前源码，基准侧记录标为 BASELINE_HUMAN_ONLY，保留可查证据和人工确认，不生成注定失败的当前源码任务。

## 4. 测试证据

使用 Windows Python 3.10（`py -3.10`），测试命令从仓库根执行。运行器只给测试进程设置独立 TMP/ECRA_DATA_ROOT，并移除本地测试不需要的失配 Git 注入环境变量。不会修改用户偏好或生产路径校验。

执行记录位于 `workspace/data-roots/direct-selection-tests/logs/`：

| 命令 / 覆盖 | 结果与日志 |
|---|---|
| `py -3.10 scripts/verify_direct_selection.py` | 66 项通过：直接选择、focus、impact contract、Studio filters、Studio contract；`release-focused.log`。 |
| `py -3.10 scripts/verify_direct_selection.py tests.test_engine_digest_coverage.EngineDigestCoverageTests tests.test_diff_direct_selection tests.test_git_diff.SemanticDiffTests` | 46 项通过；`final-evidence-contract.log`。含从修改前 HEAD 分类器独立对照全量分类与计数。 |
| `py -3.10 scripts/verify_direct_selection.py tests.test_diff_direct_selection.DirectSelectionTests.test_T14_legacy_readable_direct_rejected_and_new_incomplete_rejected tests.test_engine_digest_coverage.EngineDigestCoverageTests tests.test_diff_private_isolation tests.test_diff_evidence_order tests.test_diff_graph_index tests.test_git_diff_storage_shape tests.test_git_diff_evidence_summary tests.test_macro_semantics tests.test_diff_risk_contract tests.test_native_consumers.NativeConsumerTests.test_status_projection_keeps_every_identity_and_diff_selection_without_payloads` | 最终 49 项通过；`final-compatibility-regression.log`。包括拒绝缺少直接证据的旧摘要输入，避免伪造空直接集合。 |
| `py -3.10 scripts/verify_direct_selection.py tests.test_git_diff.GitIntegrationTests.test_shared_main_focus_filters_html_queue_and_saved_render tests.test_git_diff.GitIntegrationTests.test_saved_review_failed_uses_persisted_diff_range tests.test_git_diff.GitIntegrationTests.test_saved_status_and_render_do_not_requeue_unselected_risk tests.test_git_diff.GitIntegrationTests.test_T28_T33_T36_empty_diff_saved_scope_and_html tests.test_native_diff_summary_cache.NativeDiffSummaryCacheTests.test_cross_scan_hit_matches_original_full_key_and_summary_without_full_baseline_load tests.test_diff_partial_scan.PartialScanTests.test_symmetric_missing_object_and_partial_cache_exchange` | 6 项真实扫描集成通过；`native-recovery-cache.log`。覆盖空范围、恢复、冷暖摘要缓存、双向缺口和便携交换。 |
| `py -3.10 scripts/verify_direct_selection.py tests.test_diff_risk_archive tests.test_git_diff.GitIntegrationTests.test_saved_status_and_render_do_not_requeue_unselected_risk` | 2 项通过；声明边界修复后的最终原生归档/恢复回归，`final-native.log`。 |
| `py -3.10 -m pytest tests/test_team_excel.py --basetemp <独立测试目录> -q` | 最终 7 项通过；`excel-final.log`。新 schema 的基准侧默认异步导出另外包含在主组合 HTTP 用例中。 |
| `npm run build`（studio 目录） | vue-tsc 与 Vite 构建通过；`frontend-build.log`。 |
| `py -3.10 scripts/direct_selection_sample.py` | 下表跨消费端计数一致；`reproducible-sample.log` 与输出 counts.json。 |
| `git diff --check` | 通过；只有既有 CRLF 转换提示，无补丁空白错误。 |

中途发现并处理：默认 Python 缺少 Web 测试依赖、系统临时盘空间不足、测试之间全局 tempfile 目录污染、Windows 空 Git 注入变量失配、旧断言仍把间接影响当 selected，以及异步创建接口正确状态为 202 的测试断言。开发期间有一轮原生回归因代码仍在编辑，被已有“扫描期间实现变化”保护拒绝；冻结实现后重新执行成功。失败日志保留，不计作通过。

未执行外部 OpenCode 模型复核；验证的是候选、队列、模式恢复、历史收据及进度范围。未进行浏览器人工视觉验收，前端完成编译及对应 HTTP 行为测试。未进行无目的全仓库测试。

## 5. 可复现样本

**未完成原现场样本复测**，不宣称验证了 41 / 22 / 19 / 9 / 13 / 6415。当前未取得与原问题对应的工程、固定基线及归档组合。

`scripts/direct_selection_sample.py` 使用真实 C 提取，包含头文件标记、不完整循环依赖、SysTick 扇出、成员读写和多变量声明。下表“修复前”是在同一完整分类账本上重算旧“非 EXCLUDED”选择规则，不冒充原现场数据或旧二进制重跑。

| 指标 | 旧选择规则 | 新选择规则 |
|---|---:|---:|
| 全量覆盖对象 / 容器 / 账本行 | 18 / 1 / 19 | 18 / 1 / 19 |
| 全量 DEFINITE / UNCERTAIN / EXCLUDED（对象） | 3 / 15 / 0 | 3 / 15 / 0 |
| selected 展示行 | 19 | 4 |
| selected 实际对象 / 容器 | 18 / 1 | 3 / 1 |
| selected 对象 DEFINITE / UNCERTAIN / EXCLUDED | 3 / 15 / 0 | 1 / 2 / 0 |
| conservative 行（包括适用容器） | 16 | 13 |
| selected ∩ conservative | 16 | 0 |
| 当前源码复核候选 | 13 | 1 |

新范围为 source、state.read、state.written 和容器 state。实际生成的去重队列为 1 项；关闭执行器，外部模型调用 0 次。Studio 汇总、selected API、direct API、diff changes、HTML 实际表格、Excel 行生成器均为 **4 行**。selected_static_counts 为 CONTAINER=1、SAFE_PROVEN=2、SUSPECT=1，合计 4 行。selected 与 conservative 合计 17 行，另 2 行仍保留在全量账本，未强求补齐等式。

计数及两侧完整小样本源码保存在 `workspace/data-roots/direct-sample-9daf29b5/counts.json`；脚本每次创建独立目录并打印新证据路径。样本数字只存在于验收记录，不是程序选择上限或常量。

## 6. 旧归档与恢复

旧 schema 显示 LEGACY/legacy 提示，保留原 selected 的历史含义；不能调用 direct 冒充新结果。历史报告、完整包、人工记录、旧复核收据继续可读，不清库、不删除归档。

旧差异归档若要按新规则继续当前源码复核，需要重新差异扫描；阻止点位于恢复源码树和更新收据之前。新检查点校验 summary_schema、impact_schema、selection_scope；新摘要缓存使用 schema=12 和新证据引擎身份。新 Excel 请求/收据绑定这些字段，旧已完成下载仍保留。

无关全量归档通过现有精确版本兼容机制继续读取/复核；没有将所有历史结果强制判为未确认。新提取缓存需要新声明证据，因此保留新缓存键；不是将旧缓存悄悄解释成新 direct。
