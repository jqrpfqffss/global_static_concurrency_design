# 团队服务与 Excel 交付验收（2026-12-02）

当前分支 `optimize_ccc`。开发开始时工作区无未提交修改；本次未提交 Git commit，未修改扫描算法或风险分类逻辑。

后续按用户要求完成更大范围回归与真实浏览器操作，187 项测试、69 个子测试通过，并修复团队标题同步和被拒绝导出请求的恢复操作；详见[兼容性与浏览器复测报告](team-excel-ui-regression.md)。

## 实现范围

- `ecra/studio/team.py`：工作区服务身份、个人邀请、撤销、角色、个人预设；`instance.py`／`__main__.py`：Windows 进程锁、实际网卡地址、端口回退、重复启动复用。
- `human_reviews.py`：读写事务分离、WAL、已知结构升级、与事件原子提交的操作回执。保持原 `expected_heads`、证据指纹、不可变事件及离线合并规则。
- `filter_spec.py`／`query.py`：页面、预览、导出共用筛选和多 finding 汇总。`excel.py`／`excel_jobs.py`：固定账本快照、流式文本工作簿、独立队列、取消、恢复与产物清理。
- `TeamCenter.vue`／`AdvancedFilters.vue`／`ExcelExport.vue`：团队入口、可选导出、字段顺序、明细和个人预设。个人浏览器存储独立模块，主页面保留已有工作台职责。
- 新增锁定依赖 `XlsxWriter==3.2.9`，纳入 Windows cp310 离线 wheel 哈希校验、许可清单和 Portable 安装；不需要 Excel。

## 已执行的自动化

1. 现有人工确认、Studio 筛选／API／下载：首次 36/37 通过，剩余旧测试期待共享 coverage 位置；已修改为人员命名空间并新增“不重建共享键”的断言，单项重跑通过。
2. 现有结果包、人工继承、全量／增量后台导出、当前结果、AI 结果、差异工作台与上述位置测试：60 项通过，另含 32 个 subtests。
3. 新增 `tests/test_team_excel.py` 最终 7 项通过（60.76 秒）：两个实例、四个成员、凭据隔离、管理权限、个人状态、异变量并发、同变量冲突、幂等与篡改拒绝、读事务、旧账本升级、真实 xlsx 读取、120 个筛选对象、跨页显式对象、列顺序、明细关联、长中文、公式文本、任务／下载隔离、重复下载、撤销后票据失效、双侧同 ID、多 finding、复制团队凭据更新、完成任务重启恢复、发布中断后的孤立文件清理。另将双侧测试扩展到实际后台任务，单项通过（18.22 秒），验证清空页面差异筛选后“全部变量”仍包含基准侧。
4. 新测试与现有 Portable 构建／文档测试组合：48 项通过，另含 7 个 subtests。Vue `vue-tsc --noEmit` 与 Vite production build 通过。
5. 最后人工账本／筛选回归发现首次建库同时切换 WAL 的 `SQLITE_BUSY`，已加入只作用于该初始化步骤的 10 秒有限重试。针对原竞争测试与 7 项新测试重跑，8 项通过；同一操作 ID 另验证了不能从当前侧重放到基准侧。最终核心测试又通过 7 项。

主要复现命令：

```powershell
py -3.10 -m pytest tests/test_team_excel.py -q
py -3.10 -m pytest tests/test_human_reviews.py tests/test_studio_filters.py tests/test_studio_api.py tests/test_studio_downloads.py -q
py -3.10 -m pytest tests/test_report_package.py tests/test_review_inheritance.py tests/test_export_jobs.py tests/test_studio_current_results.py tests/test_studio_ai_results.py tests/test_diff_studio_contract.py -q
npm run build --prefix studio
py -3.10 scripts/validate_team_excel.py
```

上述结果按测试批次记录，含重复执行，不累加为不重复测试总数。FastAPI 测试客户端有上游 `httpx` 弃用提醒，没有影响断言通过。

测试使用仓库 `tests/conftest.py` 的受管隔离目录。初次直接运行 `unittest` 因系统临时目录不属于工作区而失败；没有绕过原路径保护，后续使用 `pytest` 正确入口。测试库 `openpyxl` 用于实际读取 `.xlsx`，不属于产品运行依赖。

## 多进程性能实测

`py -3.10 scripts/validate_team_excel.py --keep-servers` 在新建隔离目录生成 4,200 个对象、4,200 条访问和 4,200 个复核项。两个本机服务进程均有两个成员。数据相同工程名、批次名、变量名，身份仍隔离。结果记录来自该次运行，不能外推为并发人数上限。

| 项目 | 实测 |
| --- | --- |
| 50 项列表查询，5 次 | 0.187–0.219 秒 |
| 4 线程、12 次不同对象确认 | 0.063–0.813 秒，0 错误 |
| 生成中继续人工确认 | 0.313 秒 |
| 全部对象及全部明细 Excel | 58.64 秒 |
| 两份导出排队总时间 | 64.98 秒 |
| 服务进程峰值 Working Set | 67,928,064 字节（约 64.8 MiB） |
| 任务区峰值空间 | 15,127,312 字节（约 14.4 MiB，含固定静态库链接的逻辑大小） |
| 取消另一个排队任务 | 被取消任务结束，其余两项均完成 |
| 临时文件 | 完成任务的独立临时目录均清除 |
| 端口冲突／重复启动／进程强杀恢复 | 均通过 |

工作簿已使用 ZIP/XML 校验主表 4,200／120 行、全表无公式、行内版本与回执版本一致；单元测试另用 openpyxl 验证中文表头、列序、值、文本类型、冻结及自动筛选。

可检查[机器记录](assets/team-excel/multiprocess.json)、[4,200 对象工作簿](assets/team-excel/4200-objects.xlsx)和[120 个筛选对象工作簿](assets/team-excel/120-filtered.xlsx)。仅包含合成测试数据，无成员访问凭据。

上述 AI 更新为调用现有归档接口写入的受控测试数据，没有调用真实 OpenCode。数据库锁等待未单独从 SQLite 内部计时，确认响应包含等待；报告没有把端到端响应等同于纯锁等待。

## 浏览器与本机网卡验收

通过 Playwright 控制 Chromium，在同一浏览器同时打开团队 A 管理员、团队 A 张工、团队 B 张工。团队 A 勾选 1 项，团队 B 仍为 0 项、没有 A 的草稿；页面与标签标题显示正确团队和人员。成员页面不显示工程配置、扫描、数据管理入口，服务端权限另有自动化断言。

团队 A 输入草稿后刷新并重新打开对象，文字恢复。注入“一次请求已经由服务端提交、响应被浏览器丢弃”，页面显示核对状态；重试后返回已保存，账本只有 1 个对应事件且人员为张工。注入产生的 1 条网络控制台错误是预期测试现象。

真实点击导出配置并通过普通浏览器下载路径下载（测试禁用增强的 `showSaveFilePicker`）。[浏览器下载样本](assets/team-excel/browser-selected.xlsx)由 openpyxl 读取，主表 1 行对象、访问明细 1 行、无公式。截图：[团队入口](assets/team-excel/team-center.png)、[导出配置](assets/team-excel/team-excel-preview.png)、[重试后保存](assets/team-excel/team-review-retry.png)。

还通过本机实际网卡地址访问成员 bootstrap 和已完成的 386,639 字节 Excel，均为 HTTP 200。这验证绑定、Host／Origin 和下载路径，不能验证第二台电脑的网络或防火墙。

## Portable 与迁移

执行 `./build_portable.ps1 -OutputDir dist/team-excel-20261202 -SkipZip -KeepBuildWork`，完整目录包的原有 Windows 验收通过。入口为 `dist/team-excel-20261202/ECRA-Portable/ECRA.cmd`；复制整个 `ECRA-Portable` 文件夹即可使用。此次交付目录包，没有执行 ZIP 解压验收。

构建初次因本地缺少锁定的 Unicode CMake 4.3.3 缓存停止；随后从构建清单指定的官方地址下载并核对原 SHA-256，正常重跑。没有绕过依赖、路径、结果包或完整性门禁。

[原有 Portable 验收摘要](assets/team-excel/portable-original-checks.json)记录 Python 3.10.9、XlsxWriter 3.2.9、PyYAML 与 libclang 实际加载；中文路径原生／ARM 编译、归档与人工记录、缺少 OpenCode 时的可恢复失败、移动工具目录后的默认工作区，以及实际全量／重复差异扫描通过。部分扫描按夹具预期输出 INCOMPLETE，验收没有将其改成安全或完整结论。

原有整包验收后，同步最后的 WAL 初始化重试、确认回执身份绑定、导出中断清理、网页及说明。最终包对所有未涉及文件继续比对原已验收 SHA-256，对更新文件逐个比对当前源码，再生成完整文件清单。没有重新下载或更换工具链。

在同一包的隔离测试副本中，用包内 Python 执行 `validate_team_excel.py`（stdlib 验收脚本），再次完成两实例、每实例两成员和 4,200 对象流程；[包内实测](assets/team-excel/embedded-4200.json)如下。此时另一进程正在发布／复制大文件，因此保留其负载背景。

| 项目 | 包内 Python 3.10.9 实测 |
| --- | --- |
| 列表查询 | 0.344–0.688 秒 |
| 并发确认 | 0.188–2.797 秒，0 错误 |
| 导出期间确认 | 0.375 秒 |
| 4,200 对象及全部明细 | 125.17 秒 |
| 两任务排队完成 | 129.38 秒 |
| 峰值 Working Set | 72,691,712 字节（约 69.3 MiB） |
| 峰值任务区 | 15,205,634 字节（约 14.5 MiB） |

另用 420 对象夹具，停止服务后将工作区改为中文目录名再启动，检查服务／归档身份、原成员访问与对象数量，[迁移检查通过](assets/team-excel/migration.json)。最后的全部范围修复后，包内 420 对象流程[再次通过](assets/team-excel/final-embedded.json)。复制工作区时凭据更新的规则另由单元测试覆盖。换物理主机或跨卷迁移仍需在目标设备补验。

## 使用与边界

入口和迁移步骤见 [使用说明](studio-team-excel.md)。不含自动跨实例复制、共享 SQLite、多团队自动合并、强制领取和账号服务器。

真实两台电脑局域网、第二台电脑 Windows 防火墙规则及真实 OpenCode 调用需要相应设备／服务环境；本次环境仅可执行同机多进程、多浏览器会话和本机网卡访问测试。复现实体局域网验收：在 A／B 各解压 Portable、启动团队模式、分别建成员，C 同时打开两份邀请；检查顶栏、跨对象确认、同对象冲突、跨页 Excel 下载和断网草稿，最后撤销成员并验证旧下载票据失效。
