# 团队与 Excel 功能：兼容性回归和浏览器操作验收

日期：2026-12-02；分支：`optimize_ccc`。本轮针对新增功能进行复测，保留当前工作区改动，未提交 Git commit。以下结果仅代表实际覆盖的范围，不等同于全部平台、全部工程或真实多人局域网验收。

## 结论与修复

现有相关模块的 **187 项测试、69 个子测试全部通过**，耗时 1645.63 秒。Vue 类型检查及 production build 通过。已测范围未发现原有功能回归。

真实 Chromium 页面操作发现并修复两处新增功能问题：

1. 修改团队显示名后，顶栏和浏览器标题仍显示旧名称。`TeamCenter.vue` 保存后通知 `App.vue` 更新；其他已打开页面在重新激活或定期同步时更新团队名，不改动个人草稿和筛选。管理员、两名成员页面均已复测。
2. 未勾选对象却生成“已勾选变量”导出时，服务端明确拒绝；原页面仍保留该请求，改成“全部变量”后继续重发旧配置。`ExcelExport.vue` 现在对明确的客户端请求拒绝清除待核对操作，允许修正后生成；网络错误、服务端错误等结果未知的情况继续保留原操作 ID 和完整请求。页面复测同时验证了“拒绝后修正成功”和“已提交但响应丢失后返回同一个任务”。

本轮修复没有修改扫描算法、风险判断、人工账本、导出数据口径或数据库结构。

## 如何执行浏览器验收

在隔离目录运行 `py -3.10 scripts/validate_team_excel.py --objects 160 --keep-servers`，创建两个独立服务、相同工程名／批次名／变量名的测试归档和四个测试成员。再用 Playwright CLI 控制有界面的 Chromium，按可见按钮、表单、列表、分页、文件选择和下载操作；没有用直接调用保存／导出接口代替核心页面操作。

管理员从页面新增“验收张三”“验收李四”两份个人邀请。同一浏览器中分别打开管理员、两个成员、另一个团队成员的标签页。团队 A 的成员页面使用本机真实网卡地址访问，团队 B 使用另一个端口。

网络故障使用浏览器路由拦截注入：一类在请求到达服务端前断网；另一类先让真实服务端处理导出，再丢弃响应。后续恢复仍点击页面按钮。响应状态和任务 ID 仅用于测试断言。操作使用合成数据和内置教学示例，没有改动用户正式工程。

| 操作 | 实际结果 |
| --- | --- |
| 创建邀请、成员进入、团队改名 | 人员自动带出；成员没有管理导航；团队名、顶栏和标题更新一致 |
| 张三／李四同时编辑同一对象 s30 | 首次 200，第二次 409；李四原文保留，展示最新人员、时间和结论 |
| 冲突后核对最新记录再提交，随后撤销 | 两次确认和撤销共 3 条历史保留；撤销恢复上一条结论 |
| 张三确认 s31、李四确认 s32 | 两个页面同时点击，均返回 200 |
| s33 写入草稿，断网后提交，再刷新 | 显示连接中断和核对状态；恢复后找回原文与操作；点击核对只生成 1 个事件 |
| 跨页选择 s30、s55、s150 | 翻页保留 3 项；定义目录、访问目录、C 类型、存储类别等组合筛选后匹配 120 项，明确提示 1 项在筛选外；移除后留下 2 项 |
| 从 13 列减到 4 列并调换顺序 | 下载列顺序为“定义文件、变量／字段名、人工结论、确认说明”，随后自动保留“对象 ID、证据侧” |
| 选择明细、保存“验收四列”预设、刷新 | 筛选、2 项勾选、列序和预设均恢复；张三没有李四的预设／选择 |
| 同时打开另一个团队 | 显示团队 B 的人员和批次，0 项勾选、160 项未筛选结果、默认字段，没有团队 A 任务 |
| 导出筛选全部、已勾选、批次全部 | 实际下载分别为 120、2、160 个对象，未只导出当前页 |
| 生成空选择，再改为全部 | 明确拒绝空选择；修复后修改范围可正常创建任务 |
| 已接收导出但浏览器丢失响应，再次生成 | 返回原任务 ID，未创建重复任务 |
| 连续生成 3 个任务，取消最后一个 | 1 个取消、其余完成；取消项无下载入口，服务端无半成品，独立临时目录清理 |
| 重新下载已完成 Excel | 两次文件字节完全一致 |
| 管理员撤销李四访问 | 页面显示个人访问失效；再次下载已完成文件的票据请求返回 401 |
| 原有“打开示例”→变量→归档源码 | 16 个原扫描对象可浏览，源码及行号可直接在网页读取 |
| 原有人工确认→完整包／人工增量下载→重新导入 | 两种格式正常下载、校验、导入；完整包显示完整性通过；重复导入新增事件为 0 |

## 文件与截图证据

以下文件是本轮通过浏览器实际下载的产物，已用 `openpyxl` 读取。核对了对象 ID 集合、工作表、列顺序、明细数量、中文值、文本 ID、冻结表头、自动筛选和全表无公式；没有仅检查文件扩展名或 ZIP 可打开。

| 工作簿 | 变量 | 访问明细 | AI 明细 | 人工历史 |
| --- | ---: | ---: | ---: | ---: |
| [筛选结果](assets/team-excel/uat-filtered-120.xlsx) | 120 | 120 | 未选择 | 16 |
| [跨页勾选](assets/team-excel/uat-selected-2.xlsx) | 2 | 2 | 未选择 | 3 |
| [全部对象及明细](assets/team-excel/uat-all-details-160.xlsx) | 160 | 160 | 180 | 19 |

这些文件来自各自正式任务快照，期间新增的人工记录使不同任务历史数量不同，不能将其误判为同一快照内部不一致。160 项文件的 AI 明细包含 160 条基础记录和 20 条受控归档结果，未调用真实 OpenCode。

[产物断言与 SHA-256](assets/team-excel/uat-final-artifacts.json)还记录了请求重放不重复创建任务、取消任务无产物、临时目录清理和重复下载一致性。

截图：[同对象冲突](assets/team-excel/uat-conflict.png)、[断网草稿](assets/team-excel/uat-offline-draft.png)、[导出任务](assets/team-excel/uat-export-jobs.png)、[取消隔离](assets/team-excel/uat-cancel-isolated.png)、[另一团队](assets/team-excel/uat-team-b-isolation.png)、[原有源码页](assets/team-excel/uat-original-source.png)、[原有导入完成页](assets/team-excel/uat-original-import.png)。已查看代表性截图，确认内容可读、没有成员访问凭据。

## 回归命令和覆盖范围

```powershell
py -3.10 -m pytest tests/test_human_reviews.py tests/test_review_inheritance.py tests/test_report_package.py tests/test_export_jobs.py tests/test_import_jobs.py tests/test_studio_api.py tests/test_studio_downloads.py tests/test_studio_filters.py tests/test_studio_current_results.py tests/test_studio_ai_results.py tests/test_diff_studio_contract.py tests/test_review_session_cleanup.py tests/test_review_storage_lifecycle.py tests/test_studio_history.py tests/test_studio_preferences.py tests/test_source_view.py tests/test_team_excel.py -q
npm run build --prefix studio
```

[完整测试结果](assets/team-excel/uat-regression.log)：187 passed、69 subtests passed；1 条现有测试客户端的上游弃用提醒。包括人工确认／撤销／继承、不可变事件校验、旧结果包与增量合并、后台导入导出、原有下载票据、筛选汇总、差异当前侧／基准侧、AI 归档与存储清理、历史、启动偏好和源码查看。[前端构建结果](assets/team-excel/uat-web-build.log)记录类型检查和构建通过。

这是相关模块回归，没有运行整个仓库所有测试；本轮未改扫描算法。此前已执行的真实 Portable 编译／全量与差异扫描、Python 3.10.9、4,200 对象性能和迁移验收仍见[原交付报告](team-excel-acceptance.md)。各批测试有重叠，不累加为不重复测试总数。

## Portable 最终复测

将本轮前端修复、网页产物和验收说明同步到 `dist/team-excel-20261202/ECRA-Portable`。逐文件校验允许更新的文件与源码相同，其他文件保持原验收包 SHA-256，重新生成完整清单；没有替换工具链或依赖。

实际使用包内 Python 3.10.9 在包内新建隔离工作区，按“本机使用”启动。Chromium 页面完成团队改名（标题立即更新）、打开内置示例、空勾选导出被拒绝后改为全部范围（400 → 202）、生成及浏览器下载。包内下载的 [16 对象工作簿](assets/team-excel/uat-portable-16.xlsx)再次由 openpyxl 校验行数、工作表和无公式，[实测记录](assets/team-excel/uat-portable-smoke.json)保留版本和 SHA-256。

测试服务已停止，包内临时工作区已移除，交付包不带本轮成员访问凭据或测试库。本轮是既有完整构建基础上的前端更新、全文件完整性检查和包内启动／导出冒烟，没有重复执行整个耗时编译验收。

## 环境边界

本轮是 Windows 本机多服务进程、同一 Chromium 多个人标签页和本机网卡地址访问。没有第二台实体电脑，因此不声明真实两台电脑跨网卡、防火墙或跨主机迁移已经通过。未使用真实 OpenCode 服务；AI 更新为受控归档测试。真实局域网补验步骤及使用入口见[使用说明](studio-team-excel.md)和[原交付报告](team-excel-acceptance.md)。
