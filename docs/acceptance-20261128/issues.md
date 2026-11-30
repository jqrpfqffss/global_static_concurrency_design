# 故障闭环与限制清理

### I74　受损 Portable 误用开发机 Python

|原限制或错误|影响、根因和修复|实测结果|
|---|---|---|
|包内解释器缺失时共用源码回退分支|隔离副本仅移走 `runtime\python.exe`，开发机的 Python 接管并返回 0。修复 `ECRA.cmd`，根据随包清单识别安装类型，损坏的 Portable 直接指出缺失路径和恢复方法。源码版继续使用开发 Python。|修复前实测调用主机 Python。修复后 CLI 和工作台缺项退出 3；同一路径恢复原文件后退出 0，并完成扫描、导出与重开。|

本项产品提交 `cde04ec3455bdd4a9ec303df7cc6563f70a14c29`，补充了 Windows 原生启动器回归。[快速验收矩阵](快速验收.csv) · [逐对象结果与摘要](快速验收结果.json)

## 此前问题及对应版本

产品提交 `c49592928d3eeef3c6cd9d5ccf99c445f539143b`。I01–I73 的问题、改动和证据按版本保留。

## 限制清理与可用性整改

|原限制|受阻场景|实际保护目标|调整方式|用户现在怎样操作|实测证据|
|---|---|---|---|---|---|
|I71。浏览器在同一地址只记一个批次|换工具目录或打开新资料库时卡在旧批次的失败页|保留有效历史和损坏批次的错误诊断|在读取资料库目录后按其路径和设备标识恢复选择。旧值存在于新目录时才迁移|在新目录正常开始使用，完整迁移后能重新选批次|修复前 [默认窗口](<H:/ecra-accept-20261128/evidence/r35a2-first-page-diagnostic.json>) [实际截图](<H:/ecra-accept-20261128/evidence/r35a2-diagnostic.png>)。修复后 [实际切换和复制](<H:/ecra-accept-20261128/evidence/R36A-active-catalog-retry/receipt.json>) [冻结 A](<H:/ecra-accept-20261128/evidence/R37A-active-catalog-retry/receipt.json>)|
|I72。损坏数据库读失败后文件仍被占用|用户在已打开的 Studio 中用正确备份修复时 Windows 拒绝替换|损坏和错误版本仍必须报告，保全其他有效归档|在只读 SQLite 连接初始化失败时关闭句柄，并把原始异常交给调用者|恢复自己的有效备份，然后在同页点击“重试读取”|复现 [实际占用](<H:/ecra-accept-20261128/evidence/R36A-current-selection-real/receipt.json>) [原连接可继续执行](<H:/ecra-accept-20261128/evidence/r36-invalid-reader-before.log>)。修复后 [22 个测试与 8 个子测试](<H:/ecra-accept-20261128/evidence/r36-invalid-reader-after.log>) [原位修好与重读](<H:/ecra-accept-20261128/evidence/R36A-active-catalog-retry/receipt.json>)|
|I73。真实模型风险摘要缺少句号即失败|两份摘要已完整描述并发风险，仍需重试整项|保留原答复、模型判定、准确的源码引用和未知状态|仅对风险等级匹配、完整且有明确结尾谓语的一句话容许省略句末标点。原文逐字保留，其他摘要和签署检查仍执行|按原有方式复核，历史技术失败可选择仅重试技术失败|[原输出与拒绝原因](<H:/ecra-accept-20261128/evidence/r36-original-summary-replay.json>) [原始答复字段、引用与不变的历史](<H:/ecra-accept-20261128/evidence/r37-original-summary-replay.json>) [51 个测试与 123 个子测试](<H:/ecra-accept-20261128/evidence/r37-summary-and-receipt-contracts.log>) [实际新模型调用](<H:/ecra-accept-20261128/evidence/R37A-model-local4-offline.json>)|

**I71。** Vue 初始化阶段原先直接从 `ecra-scan` 指定批次，尚未读取当前资料库。提交 `2b60718d32fa` 在 `studio/src/App.vue` 与 `studio/src/storedScan.ts` 改用当前目录、持久设备标识及实际批次清单，后端引导响应提供已有设备标识。失败历史保留在已发布目录，仍可被明确选中并查看诊断。

**I72。** `ecra/scan_store.py` 在读取 SQLite 的 `PRAGMA user_version` 时可能抛出 DatabaseError，调用者此时尚未取得连接。同一提交在这个所有权边界关闭真实句柄，权限、只读模式、schema 和全部输入校验仍执行。

**I73。** `ecra/review_summary.py` 把终止标点一律作为完成的前提。新规则允许明确的完整风险结尾。`events` 与 `heartbeat` 的实际源码分别含两处自增，重放分别核对 11 和 10 个非摘要字段、原始日志摘要及签署来源。错误等级、变更非摘要字段、残句和不一致来源继续拒绝。已存在的技术失败没有被改写。

**仍需保留的并发限制。** 工程背景和案例库可在同一工具的不同资料库间共用。相同资料的并发写入需要版本、占用和原文校验。R35 的模型试验与另一个背景编辑同时写入，界面保留显式占用错误；R36 的真实模型另用同版独立工具副本。 [原版并发操作及状态](<H:/ecra-accept-20261128/evidence/R35A-model-local4-offline.json>) [独立配置后的真实操作](<H:/ecra-accept-20261128/evidence/R36A-model-local4-offline.json>)

## I01–I70 及此前各版可用性整改

|原限制|用户遇到的阻碍|实际保护目标|调整方式|现在如何使用|实测证据|
|---|---|---|---|---|---|
|打包目录曾限于仓库和固定层级|工具、源码、固件和交付文件分盘；有其他文件的交付目录无法使用|防递归打包及覆盖无关文件，保住先前有效包|独立暂存、精确发布，只创建这次需要的目录。同名相撞时生成新名称|为正式脚本传 `-OutputDir`；只要 ZIP 可加 `-ZipOnly`|[真实外部、仓内及失败操作](<H:/ecra-accept-20261128/evidence/r13-format-within-source.json>) [本轮正式脚本](<H:/ecra-accept-20261128/evidence/r35-final.json>)|
|I67。完整报告及增量的接口曾拒绝外部保存位置|界面允许另存，但同一实际输出通过后端会失败|保全源归档、人工事件、已有文件|把用户目标和受管数据目录分开，校验后在目标卷排他发布|在数据与共享页另存，程序调用也可指定普通目标文件|[修复前后端拒绝](<H:/ecra-accept-20261128/evidence/r31-explicit-file-restriction.json>) [三盘实际签署数据回读](<H:/ecra-accept-20261128/evidence/R34A-explicit-reports-3.json>)|
|I68。暂存目录一次改名失败就中止，并可能由清理异常覆盖首错|Windows 读者或防病毒短暂持有目录时，完整合法报告无法导入|输入摘要、排他发布、旧历史及新来文件的归属|对可恢复共享错误有界重试；记录确切的目录与文件身份，仅回收未变化的自有成员|短时争用自动恢复；持续占用时释放句柄，在原页重试同一报告|[原版真机四次失败](<H:/ecra-accept-20261128/evidence/r32-real-import-diagnostics.json>) [原始 Windows 句柄异常](<H:/ecra-accept-20261128/evidence/r33-import-on-real-windows-lock-first.log>) [真实界面失败、重试与重开](<H:/ecra-accept-20261128/evidence/R34A-import-sharing-ui-2/receipt.json>)|
|I69。导入成功时页面隐藏后台已有的清理提示|用户看不到暂存目录或该如何释放占用|已提交结果与有效历史保持可用；保留陌生文件|成功任务同样展示可换行的提示及完整路径|在数据与共享页查看本次导入，按路径处理占用后重新导入|[旧界面的截图和真实回执](<H:/ecra-accept-20261128/evidence/R33A-complete-cleanup-advisory/receipt.json>) [修复后真实页面](<H:/ecra-accept-20261128/evidence/R34A-import-sharing-ui-2/receipt.json>)|
|I70。必须让父进程继续运行到第二次 Windows 调用才能收回子进程|在扫描、构建或复核刚启动时关闭工具，挂起子进程和日志可能留下|只回收本项启动的进程，保留其他任务和用户原会话|创建进程时登记 Windows Job，同时保留限制令牌、显式标准流和暂停后才执行的行为|照常启动、取消或退出。再启动时可读取已可靠归档的数据|[旧版创建边界](<H:/ecra-accept-20261128/evidence/R34A-creation-before-assignment/receipt.json>) [新版相同时点](<H:/ecra-accept-20261128/evidence/R35A-frozen-native-job/receipt.json>)|

## I68–I70 的复现、根因和回归

**I68** 在带真实人工事件的归档导入中，Windows 在正常输入上重复返回拒绝访问。随后使用不允许共享删除的真实目录句柄，复现改名失败和旧版临时目录清理遮住首错。提交 `512c15520c93` 调整 `ecra/common.py`、`ecra/report_package.py`、`ecra/data_transfer.py` 并新增 `ecra/import_staging.py`。持续占用仍报告失败。重复导入合并相同事件的数量为零；清理遇到后来加入的文件时予以保留。[真实占用](<H:/ecra-accept-20261128/evidence/r33-import-on-real-windows-lock-first.log>) [源码回归](<H:/ecra-accept-20261128/evidence/r33-final-source-import-integrity.log>) [三卷真实完整包和增量](<H:/ecra-accept-20261128/evidence/R33A-reusable-outputs/report-output-65662acd42e54910ba3e69a6c506a1ba.json>)

**I69** 首次实测后台记录了完成及待清理，成功面板只渲染成功状态。提交 `1be3743a28c6` 修改 `studio/src/ImportProgress.vue` 及编译后的交付资源。成功警告在实际页面可见、可复制；同一批次的统计和人工事件不增加。[旧版画面](<H:/ecra-accept-20261128/evidence/R33A-complete-cleanup-advisory/01-success-with-pending-cleanup.png>) [完整交互与截图索引](<H:/ecra-accept-20261128/evidence/R34A-import-sharing-ui-2/receipt.json>) [Studio 39 项交互测试](<H:/ecra-accept-20261128/evidence/r34-studio-interactions.log>)

**I70** 上版全套回归中，终止基准程序后扫描子进程超过五秒仍在。被测程序先创建挂起的进程，随后才调用 `AssignProcessToJobObject`。在两个系统调用之间终止父进程可以确定性复现。提交 `ea0199a234fd57c255295c5d8877da417eb18f38` 在 `ecra/studio/write_guard.py` 的扩展创建属性中传入任务 Job，`ecra/studio/tasks.py`、`ecra/guarded_cmake.py`、`ecra/review_process.py` 和源码验证器采用相同机制。兼容测试另用旧版引擎开两个窗口，验证端口冲突与重试。[历史基准测试原错](<H:/ecra-accept-20261128/evidence/r34-full-suite/000.json>) [原版实际成员资格](<H:/ecra-accept-20261128/evidence/R34A-creation-before-assignment/receipt.json>) [本版精确终止](<H:/ecra-accept-20261128/evidence/R35A-frozen-native-job/receipt.json>) [基准程序回归](<H:/ecra-accept-20261128/evidence/r35-source-lost-supervisor.xml>) [历史引擎兼容](<H:/ecra-accept-20261128/evidence/R35A-older-engine-ports/receipt.json>)

**保留的必要条件** 包和报告发布前仍须通过清单和归档校验；源代码变化、多个不同目标、无法独立取得 Git 对象及真实文件权限分别诊断。日常数据按工具根解析，显式选择的外部 `OPENCODE_DB` 和交付文件按用户设置处理。修改这些目录不改变变量身份、保护规则或人工优先级。相同输入的实测对照见[扫描对照](扫描对照.md)。

## 此前各项限制整改及其原始证据

|原限制|阻碍的场景|需要保护什么|删除或调整方式|用户现在怎样操作|实测证据|
|---|---|---|---|---|---|
|I67。完整包与人工增量的导出函数强制目标位于受管目录|已选 C 盘或其他团队交付目录，真实有效批次仍被拒绝|源批次锁定、签署结果可信、原文件不会被中断或覆盖|把显式文件目标与内部数据分开解析。内部数据库快照留在工作区，跨卷交付在目标卷暂存，经完整校验后排他发布|在数据与共享页另存报告。使用导出接口时传入目标文件，缺失父目录会创建；已有同名文件时改名重试|[两种导出修复前均失败](<H:/ecra-accept-20261128/evidence/r31-explicit-file-restriction.json>) [本版三个真实盘符](<H:/ecra-accept-20261128/evidence/R32A-explicit-reports-3.json>) [并发、占用与事务回归](<H:/ecra-accept-20261128/evidence/r32-frozen-report-publication.log>)|
|早期打包要求仓内或指定层级，非空目录不能使用|交付到中文、跨盘、共享的团队目录，或明确选择系统盘|防止递归打包与误删无关文件，保住已有有效包|每次使用独立暂存。仅发布本次资产，已有同名包会保留，最终 ZIP 采用新的名称。默认输出目录仍可省略|给正式打包脚本传入 `-OutputDir`，只需要压缩包时加 `-ZipOnly`|[实际仓内发布及失败保护](<H:/ecra-accept-20261128/evidence/r13-format-within-source.json>) [本版打包命令和状态](<H:/ecra-accept-20261128/evidence/r32-final.json>)|
|历史配置、构建缓存、目标识别、外部数据库与错误恢复|多工程和迁移时重复手填参数或挪目录|真实编译输入、快照独立、历史判定和会话归属|各项变更、保留条件、实际复现及影响见下方历史问题记录|有效固件路径单独选择。唯一固件目标可自动识别。启用模型复核时，可明确选择外部 `OPENCODE_DB`|[F407 原生目标和扫描](<H:/ecra-accept-20261128/evidence/R30A-f407-business.json>) [外部共享库和无清理对照](<H:/ecra-accept-20261128/evidence/r30-verified-shared-database-observer.json>) [当前无模型的本地扫描](<H:/ecra-accept-20261128/evidence/R32A-core/receipt.json>)|

## I67 的复现、根因、修复与验证

从一个包含人工判定的已发布批次分别调用 `export_report` 和 `export_delta`，将目标设在 C 盘自选目录。两次均在写出前被内部目录边界拒绝。旧实现对用户选择的文件调用 `managed_path`，并假设发布时总能硬链接。浏览器的另存操作可以完成，后端调用的目标规则与其不一致。[原始异常](<H:/ecra-accept-20261128/evidence/r31-explicit-file-restriction.json>)

提交 `716a91268ed2112d32a635b2572da61e1ee921b2` 修正目标解析、暂存位置和排他发布。保留源归档锁、原始对象根摘要、人工事件来源校验及 HTTP 任务自己的托管路径。设备名、不可写目标、文件占用仍会给出真实原因。多个写入者争用同一名字时只有一个能发布。

源码版 25 项定向回归通过。三个真实卷产生的六个文件都重新导入独立资料库，已有人工事件重放计数为零。原批次静态数据库和人工事件保持一致；目标目录内没有留下数据库或临时文件。源码与最终包的状态见 F07-20。[源数据、目标文件和同名保护](<H:/ecra-accept-20261128/evidence/R32A-explicit-reports-3.json>) [单独运行的回归](<H:/ecra-accept-20261128/evidence/r32-frozen-report-publication.log>)

## 此前发行的限制清理与可用性整改

|原限制|用户场景与实际保护目标|改动和现在的操作|实测证据|
|---|---|---|---|
|手册将所有包外目标都称为配套源码，I66|搬动后用户按手册找旧 build/dist 日志；需要保留可追查的出处。|发布时分别检查包内成员，以及源码树和源码交付清单。包内可点击，源码引用给出文件行号，历史记录标明出处。|[修复前 53 个无法找到的目标](<H:/ecra-accept-20261128/evidence/r30-guide-source-reference-targets.json>) [127 条独立逐项预期](<H:/ecra-accept-20261128/evidence/r31-authoritative-guide-link-classification.json>) [实际嵌入式命令重放](<H:/ecra-accept-20261128/evidence/r31-embedded-movable-documentation.json>) |

### 自选路径与自动恢复

|操作|过去遇到的限制和保护目标|用户当前怎样操作|已执行的证据|
|---|---|---|---|
|打包到同盘、其他盘、仓内或仓外|目录级拒绝使团队交付位置不可用。要保护原包、无关文件并防止递归。|指定可写的 -OutputDir，脚本创建缺失目录。发布时只处理本轮产物，已有同名包会保留；-ZipOnly 只交付 ZIP 及收据。|[仓内中文非空目录、旧包和故障保护](<H:/ecra-accept-20261128/evidence/r13-format-within-source.json>)  |
|报告、参数文件、固件与数据库分别存放|旧判断把主动输出混入了内部数据限制。需要保护用户已有文件和会话。|在报告界面另存所需目录，CLI init 可显式选择配置文件，工程向导选固件，有意配置的外部 OPENCODE_DB 可继续使用。内部缓存仍按运行根解析。|[本版 C 盘导出和重开](<H:/ecra-accept-20261128/evidence/R31A-core/receipt.json>) [独立外部库暂停恢复与会话保护](<H:/ecra-accept-20261128/evidence/r30-verified-shared-database-observer.json>)|
|自动识别目标与重建|重复要求填写可唯一识别的目标或删除过期构建目录。保护实际目标和完整输入。|单一固件目标留空；存在歧义时从实际候选选择。切换生成器和迁移后按真实输入重建，历史批次保留。|[F103 真实目标和完整 TU](<H:/ecra-accept-20261128/evidence/R30A-f103-business.json>) |
|深目录及旧 Git 布局|硬性路径或库布局限制阻碍合法工程。保证私有副本不依赖原库的对象和配置。|保留固件原路径，构建和 Git 只在任务专属目录适配。需要的对象或历史确实缺失时按具体诊断补齐。|前期 I06 和 I59 的原生 Git 失败、私有 worktree 与重试收据见下文。|
|可选 OpenCode 与本地静态扫描|复核服务冷启动不应阻止本地任务。需要区分技术失败、业务无法判断和已保存结论。|未启用模型时，直接预检、扫描和查阅。需要复核时再配置模型和数据库，按实际操作验证服务；已归档后按真实会话归属清理。|[本版无模型核心流程](<H:/ecra-accept-20261128/evidence/R31A-core/receipt.json>) [真实维护启动](<H:/ecra-accept-20261128/evidence/candidate-maintenance-readiness-real.json>)|

## 本次新增记录

|问题|复现、影响与根因|修复和行为变化|验证与状态|
|---|---|---|---|
|I66|旧包有 127 条开发机绝对文件引用。前版投影把其中所有 87 条包外目标都写成配套源码，实际源码 ZIP 缺少 53 个历史产物。|`scripts/prepare_portable_docs.py` 联合源码清单谓词和实际文件分类，测试覆盖已排除的真实文件及已移除的路径。|源码重放覆盖 40 个包内、34 个源码、53 个历史引用，另有 49 条主要手册链接。[回归用例](<H:/ecra-accept-20261128/evidence/r31-release-contracts.xml>) |
|QA15|H743 真实重试运行约 6,473 秒后，验收程序两次读取任务列表超时并关闭其专属 Studio。此轮没有发布结果。|大型验收采样器仅在能核实原任务身份、磁盘运行状态及专属活动工作进程时继续采样，记录反馈间断。成功仍需要真实服务终态、完整 TU 和变量、数据库绑定和页面读取。|[原始两次超时和进程普查](<H:/ecra-accept-20261128/evidence/r31-retained-large-task-after-timeout.json>) [正在运行的真实任务、受控读故障和真实反馈恢复](<H:/ecra-accept-20261128/evidence/r31-feedback-observation-replay.json>) [原现场重开、两条中断记录和原检查点](<H:/ecra-accept-20261128/evidence/R27A-reopened-native-task-detail/receipt.json>)|

## 前次产品修复与已执行的限制整改

以下保留每项发生时的版本、根因、影响与实测记录。
本轮发行源码 `c2d0b90544380a09e315290b846109c699036acd`。下列修复均保留原始失败证据；测试观察程序的问题单独注明。

## R30 发行资产和输出路径

|原限制／阻碍的场景|实际保护目标|调整方式和现在的操作|实测证据|
|---|---|---|---|
|自选输出不能放在工具外、含其他文件或与源码重叠|避免误删、覆盖有效发行物和递归归档|用 `-OutputDir` 选可写目录。缺失目录自动创建，本次暂存由工具管理；同名发行物另取名称，原包在发布失败时保留。|[历史版本实际仓内中文非空目录及失败保全](<H:/ecra-accept-20261128/evidence/r13-format-within-source.json>)  |
|将日常数据的边界用于用户选择的报告或模型数据库|保全扫描数据和其他会话|导出选定路径，用工作台设置固件根。运行缓存默认位于工具 workspace；显式配置的外部 OPENCODE_DB 继续有效。|[本版 C 盘导出和关停后读取](<H:/ecra-accept-20261128/evidence/R30A-core/receipt.json>) [外部数据库实测](<H:/ecra-accept-20261128/evidence/r30-verified-shared-database-observer.json>)|
|包内 Python 命令随安装位置移动即无法启动，I62|命令应调用本包自己的 CPython 和锁定的 Python 分发|在创建包时生成相对启动器，并同步校正 wheel RECORD。用户直接移动整包。|[三个命令原始失败](<H:/ecra-accept-20261128/evidence/r29-absolute-windows-launchers-before.json>) [移动重命名后实际输出](<H:/ecra-accept-20261128/evidence/r29-real-three-relocated-launchers.json>) |
|整份复制本机 Ninja 的安装目录，I63|保留发布程序、许可证及内容可验证性|可继续指定本机安装目录、上游 ZIP 或先前的缓存。只选上游 Windows 发行件中的 ninja.exe，单独验证并复制许可证，旧收据仍完整校验。|[上游摘要与原文件逐字节一致](<H:/ecra-accept-20261128/evidence/r30-official-ninja.json>) [两种输入及真实 Ninja 构建](<H:/ecra-accept-20261128/evidence/r30-ninja-source-and-cache-proof.json>)|
|手册和源码链接写死开发盘，以及正常离线教程缺图，I63/I64|读者可从搬动后的安装根查看文档并定位确有的源码证据|真实存在的 40 个包内目标改用相对链接。旧版把 87 个包外引用统一称为配套源码；逐项核实其中 34 个随源码交付，53 个为历史记录。补入 10 张教学图和 F4 自动目标说明。|[原 ZIP 全部命中位置](<H:/ecra-accept-20261128/evidence/r27-all-members-machine-paths.json>) [实际指南及 127 个旧绝对链接](<H:/ecra-accept-20261128/evidence/r30-verified-movable-documentation.json>) [十张原始截图与像素范围](<H:/ecra-accept-20261128/evidence/r30-tutorial-image-origins.json>)|

## 本轮新增的故障闭环

|编号|复现和影响|根因与改动|回归及改变的行为|
|---|---|---|
|I62|旧 ZIP 的 idna、uvicorn、fastapi 访问已经不存在的暂存解释器；某些 wheel RECORD 也指向错误的 bin 目录。|scripts/prepare_portable_entrypoints.py 重写已有的 Windows 控制台启动器，校核旧散列并为真实安装路径记录新 SHA 和大小。|idna 实际完成编码，uvicorn 显示本包 Python，fastapi 明确显示其可选组件要求。[业务命令与输出](<H:/ecra-accept-20261128/evidence/r29-real-launcher-gate.json>)|
|I63|旧 ZIP 的 37,826 个成员中，19 个含本开发环境路径，包括 3 个启动器、15 篇文档、1 个 WinGet 安装库。|build_portable.ps1、scripts/portable_common.ps1、config/portable_sources.psd1、scripts/prepare_portable_docs.py 和发行自检分别核对实际运行内容、文档目标与版本摘要。|新离线套件从上份资产逐文件核验，签发 27,916 个完整文件的清单，保留旧收据摘要。[旧 ZIP 完整扫描](<H:/ecra-accept-20261128/evidence/r27-all-members-machine-paths.json>) [新依赖包及验证](<H:/ecra-accept-20261128/evidence/rebuild-assets-r3.json>) |
|I64|按实际入门教程打开发布目录，预检查图片链接报缺失。扩展到全部操作指南后，共有 10 个图像链接及一处 F4 指南落空。|四份 studio 用户指南改用 docs/assets 下的原图或原图面板，发行时带入 docs/fixes；打包门禁逐条打开本地目标。|10 张图片逐像素比较；预检查等图裁去历史机器路径，保留真实控件。[第一次按真实链接检测失败](<H:/ecra-accept-20261128/evidence/r30-check-actual-guide-projection.log>) [校正后的离线用户指南](<H:/ecra-accept-20261128/evidence/r30-verified-movable-documentation.json>)|
|I65|Windows 故障诊断的父进程见到 ready.json 就读取，偶发 JSONDecodeError，未能完成指定的低内存验证。|scripts/probe_diagnostic_memory.py 和 scripts/windows_memory_limit.py 的就绪、限制凭据改为在同目录写完并关闭后原子发布。|实际 128 MiB Job 下主进程和工作进程均产生 MemoryError 诊断；故障注入也证明旧记录可保全。[原失败栈](<H:/ecra-accept-20261128/evidence/r28-full-suite/016.xml>) [本版真实主进程记录](<H:/ecra-accept-20261128/evidence/R30A-128MiB-native-main/result.json>) [握手和双来源实测](<H:/ecra-accept-20261128/evidence/r30-handshake-complete.xml>)|
|QA13|实际外部 OpenCode 会话都已归档，验收程序另起维护服务回查会话时，两次使用低于正式维护预算的裸 HTTP 读取而超时。|tests/test_review_session_cleanup_live.py 按现有维护预算发出单次只读请求，保留逐会话内容、其他任务身份和清理断言。生产请求、清理条件和超时配置相同。|关闭清理与暂停后恢复两个实际测试各通过一次。[同一用例的独立复现](<H:/ecra-accept-20261128/evidence/r30-source-isolated-045.xml>) [修复后真实 OpenCode 收据](<H:/ecra-accept-20261128/evidence/r30-verified-shared-database-observer.json>)|
|QA14|Explorer 列表行的自动“可点击中心”实际落在修改日期列，发送双击后没有打开应用。|验收程序校核所选 ECRA.cmd 的真实图标及前台窗口，再双击图标，并独立验证浏览器地址、数据库及截图。|[列与图标坐标](<H:/ecra-accept-20261128/evidence/r30-file-icon-observer-before.json>) [最终源码桌面操作](<H:/ecra-accept-20261128/evidence/explorer-r30a-proof.json>) |

## 需要保留的判断

输入确有变化、目标存在歧义、Git 对象不独立、TU 未成功提取、归档尚未提交、会话身份不符或发布物校验失败时，相关操作必须如实提示。这些条件分别保护比较基准、扫描覆盖、归档和其他用户的会话。采用独立暂存、可恢复缓存、逐项收据与有界重试。

## 先前修复与现场记录

以下为前次修复发生时的直接证据。文中的版本标签和实际日志均保留，当前环境的实测见验收矩阵。


“通过”只用于有终态和业务断言的条目。问题表保留最初失败和历次迭代证据，每个证据对应自己的版本。

## R28 历史发行验证

|原限制／受影响场景|实际保护目标|调整方式与用户操作|实测证据|
|---|---|---|
|压缩包限于工具目录或要求空目录|防止递归打包、错误覆盖和半成品发布|用 -OutputDir 指定可写目录。脚本创建缺失目录，在独立暂存区构建并验证再发布。同名成品保留，新增一个有区分的名称。|正在执行正式脚本。[构建步骤及退出码](<H:/ecra-accept-20261128/evidence/r28-final.json>) [实时构建日志](<H:/ecra-accept-20261128/evidence/r28-formal.log>)  [较早版本实际非空中文目录](<H:/ecra-accept-20261128/evidence/r13-format-within-source.json>)|
|用户选择 C 盘保存时与内部数据边界混淆|控制缓存和扫描数据的默认落盘|工程和固件分别选取；打包选择 -OutputDir，导出选择另存为。工具管理的日常数据沿用其内部 workspace，显式 OPENCODE_DB 可以外置。|[当前源码导出与重开](<H:/ecra-accept-20261128/evidence/R28A-core/receipt.json>)  |
|深的合法中文路径导致包内 Git 创建私有工作树失败，I59|保证基准、当前提交和缓存都属于本次私有仓库|检测到 Git 的路径错误时在本工具的专属暂存位置以短名登记工作树，再通过 Git 移到原目标。恢复必须核对归属、HEAD 和干净状态，保留用户文件。使用者可以维持原有位置。|[原生 Git 错误](<H:/ecra-accept-20261128/evidence/r24-deep-frozen-git-app.json>) [同一现场两次验证](<H:/ecra-accept-20261128/evidence/r25-same-failed-worktree-after.json>)  |
|OpenCode 冷启动和会话清理曾依赖较广的服务初始化探测|只清理任务拥有、已归档且可核实的真实会话|按实际要使用的操作判断可用性，复核技术失败单列；静态扫描和报告可独立完成。|[真实维护服务](<H:/ecra-accept-20261128/evidence/candidate-maintenance-readiness-real.json>) |

## I60 快速切页后的上次位置

原始操作为先选 g_counter，再选 g_msgSP。在一次真实详情回复尚未交付时切到人工确认，点击继续上次位置。R26 读出的已保存身份仍是 c:@g_counter。结果页已显示新变量，但写入上次位置要等待五项详情读取，切页会使回调提前结束。[原始请求、标识和截图](<H:/ecra-accept-20261128/evidence/R26A-quick-position-before/receipt.json>)

修改 studio/src/App.vue 和对应交互测试，重建随包网页。列表已对应当前批次时，直接保存点击确定的身份；详情继续读取，过时回复仍会丢弃。扫描和人工记录的内容不随点击改变。运行源码正式入口，在原批次重放，快速切页及重启都恢复 g_msgSP。[R27 原两次恢复及扫描库散列](<H:/ecra-accept-20261128/evidence/R27A-quick-position/receipt.json>) [本版源码重放](<H:/ecra-accept-20261128/evidence/R28A-quick-position/receipt.json>)  [39 项交互测试原始输出](<H:/ecra-accept-20261128/evidence/r28-front-end-tests.log>)

## I59 和 QA10 的复现与回归

|问题、影响|根因与改动|行为差异和验证|
|---|---|---|
|I59。此前重建的 Portable 在 179 个 UTF-8 字节的中文安装根执行固定 Git 比较，原生 Git 返回 128，错误为 $GIT_DIR too big。|Git 登记的 worktree 管理目录使用较长的目标叶名；仅换盘符别名不能缩短物理管理路径。ecra/independent_git.py 在命中这一错误时短名登记后移动，记录可核实的本次暂存归属，并处理受控中断恢复。|原失败路径以两提交各两次匹配 blob、保留源仓库、没有遗留本次暂存。较浅路径保持原有操作，外来或已修改的目标会被保留。[原路径复现及修复](<H:/ecra-accept-20261128/evidence/r25-same-failed-worktree-after.json>) [28 项 Git 回归](<H:/ecra-accept-20261128/evidence/r25-git-owned-unit.xml>) |
|QA10。运行全部 Studio 测试，分页最后一项被移除时的两项用例因 pendingList 未定义失败。|studio/tests/evidence-interaction.test.mjs 从 App.vue 只装载 loadList，漏了其实际依赖的 pendingList 和 readList。补齐这两个组件成员，保留原分页断言。|剩 100 行和 0 行两个边界均通过，共 35/35。两份 1,027 文件归档只有这一个测试文件变化。[R26 修复前后原始运行](<H:/ecra-accept-20261128/evidence/r26-frontend-paging-fixture.json>) [R25 与 R26 源码归档差异](<H:/ecra-accept-20261128/evidence/r26-actual-source-and-verifier.json>)|

## 保留的历史问题与证据

以下记录各问题首次出现和修复时的版本。
## I56–I58 和验收器修复

|编号与复现|影响、根因和修复|实际对照与回归|
|---|---|---|
|I56 中断基准审计后日志仍被占用|scripts/benchmark_project_scan.py 通过普通子进程启动扫描。父进程被终止后，扫描器仍可运行并持有日志。现在先将扫描进程加入本次 Windows Job 再恢复执行，基准测试依据任务输出区分停滞与进展。|在扫描器确实被暂停后终止基准进程。旧版扫描器仍存活，新版退出并成功重命名日志，两次独立对照进程均存活。真实 Git 审计覆盖完成、恢复和变更后的拒绝。[修复前](<H:/ecra-accept-20261128/evidence/benchmark-interrupt-suspended-before.json>) · [修复后](<H:/ecra-accept-20261128/evidence/benchmark-interrupt-suspended-after.json>) · [真实审计](<H:/ecra-accept-20261128/evidence/benchmark-progress-and-ownership-regression.xml>)|
|I57 已签署变量的 OpenCode 会话清理超时|ecra/review_opencode_sessions.py 原先对完整服务说明设置短时限。现在通过鉴权状态接口及会话操作确认能力，同时核对截止期限、进程、归属、活动子会话和删除后的状态。|此前记录 DELETE_FAILED。真实端点返回未认证 401、已认证状态和指定会话。[原始失败](<H:/ecra-accept-20261128/evidence/R22A-offline-review-storage-measurement.json>) · [实际鉴权及会话读取](<H:/ecra-accept-20261128/evidence/candidate-maintenance-readiness-real.json>)|
|I58 真实 ARM 扫描接近退出时被打包验收终止|scripts/validate_portable.py 只观察显式检查点，真实 ARM 命令没有传入。现在观察 stdout、stderr 和阶段文件，分别限制无进展和总耗时。真实退出码决定是否继续验证 ELF、Clang 写入者和扫描归档。|旧版在持续输出时仅收到 3 条，新版收到全部 14 条并取得退出码 2。4 项回归还覆盖卡死、总时限和无关子进程。[原正式打包退出](<H:/ecra-accept-20261128/evidence/r22-final.json>) · [旧标准流](<H:/ecra-accept-20261128/evidence/portable-live-output-before/proof.json>) · [新标准流](<H:/ecra-accept-20261128/evidence/portable-live-output-after/proof.json>) · [进程回归](<H:/ecra-accept-20261128/evidence/portable-standard-streams-ownership.xml>)|
|QA09 启动或保存配置时验收器提前判失败|scripts/validate_context_forms.py 使用统一入口等待本次 Studio 发布可读会话。verify_profile_files.py 等待保存响应和随后读取的同一配置，再检查提示与 YAML。|同一版工作台的配置表单和项目资料两条真实界面流程均通过。[执行参数和收据](<H:/ecra-accept-20261128/evidence/r22-forms-observed.json>)|

I57 的补偿使用原安装内同一份已签署记录和外部数据库。在独立 Python 进程中加载本次实际变更的维护模块，沿生产恢复入口执行。会话由 34 个变为 33 个，只有原先 DELETE_FAILED 的调用消失。其他 33 个会话、全部模型签署记录和静态库散列均已比对。跨目录直接打开旧安装的尝试被数据归属检查挡住。[精准清理及对照集合](<H:/ecra-accept-20261128/evidence/r24-owned-installation-signed-recovery/result.json>) · [安装归属边界](<H:/ecra-accept-20261128/evidence/r24-signed-cleanup-recovery/result.json>)

相同的 56 项维护回归在冻结源码 SSD 副本通过，另有 9 个子用例。两个任务分别含 100、12 个变量，各 8 个 worker，原 300 秒时限下单独复测约 24 秒。繁忙机械盘上的原失败保留。压力用例使用模拟模型传输和真实本地归档。[原失败](<H:/ecra-accept-20261128/evidence/candidate-maintenance-contract-suite.xml>) · [原时限重跑](<H:/ecra-accept-20261128/evidence/r24-concurrent-maintenance-execution.json>)

## I53–I55 真实证据与人工确认位置

|问题|实际复现与影响|根因和修复|业务验证与兼容性|
|---|---|---|---|
|I53 模型错引具体更新位置|第一次回答引用花括号；另一次正确引用主循环第 18 行，却把第 5 行的函数声明当作中断自增。真实中断更新在第 10 行。[第一次签署](<H:/ecra-accept-20261128/evidence/R20A-actual-citation-before.json>) · [第二次实际输出](<H:/ecra-accept-20261128/evidence/R21A-model-mixed.json>)|ecra/review_contract.py 原来只识别完全错引的部分形式。协议 4 针对已证实可抢占、未受保护的直接标量更新对。当确认风险仅以这两个操作为据，实际源码必须支持两处更新。其他独立源码依据可以单独支持不同解释。ecra/review.py 在提示中给出确切位置。|两次都从原始静态库重新建包，保留原回答、旧协议和访问 ID；新协议要求重读源码。技术失败仍可重试。[旧版单测失败](<H:/ecra-accept-20261128/evidence/r22-one-site-before.xml>) · [花括号原文回放](<H:/ecra-accept-20261128/evidence/R22A-citation-braces.json>) · [函数声明原文回放](<H:/ecra-accept-20261128/evidence/R22A-citation-entry.json>) · [复核合同回归](<H:/ecra-accept-20261128/evidence/r22-review-regression.xml>)|
|I54 点击继续后只有列表|同一真实批次的汇总、待办读取和用户点击交错。两个列表返回相同六个身份、相同版本，旧版最终未选择任何项。[两份原始响应与截图](<H:/ecra-accept-20261128/evidence/R21A-resume-overlap-ordered/receipt.json>)|studio/src/App.vue 原来对每次读取都递增序号，后台重复读取可使人工操作提前返回。现在同一批次、列表条件和结果版本共享在途读取；不同条件继续保持独立。|受控重排真实响应后显示 g_counter。静态库哈希和待办集合一致。另从配置、概览、筛选、详情进入，关闭重开后仍读取全部 16 项。[同一真实输入](<H:/ecra-accept-20261128/evidence/R22A-resume-overlap/receipt.json>) · [完整操作链](<H:/ecra-accept-20261128/evidence/R22A-result-cards/receipt.json>)|
|I55 继续位置总在第一页寻找|F407 第三页记录 hpcd.Init.ep0_mps 后关闭重开，旧版改选第一页的 TimHandle.Instance。[修复前两次实际持久化](<H:/ecra-accept-20261128/evidence/R21A-page-three-identity-before/receipt.json>)|原工作台清零翻页偏移，只查首 50 项。ecra/studio/query.py、server.py 和 App.vue 现在在同一只读事务、相同待办筛选及排序下按规范身份和证据侧定位。已不在范围内的对象回到当前待办，避免误选同名变量。|同一 F407 冻结归档恢复 hpcd.Init.ep0_mps；关闭前及重开后偏移均为 100，对象身份、侧别、静态库校验值一致。[重开后的第三页和身份](<H:/ecra-accept-20261128/evidence/R22A-page-three-identity/receipt.json>)|

## 问题闭环

|编号|现象与复现|根因与实际影响|修改文件与行为差异|修复前证据|修复后与关联回归|
|---|---|---|---|---|---|
|I01|将打包目录指向含同名旧包或解压目录的位置，打包立即退出。旧实现还将暂存、自检目录与用户选择的交付位置混用|失败依据是目录和名称，无法判断已有内容是否与本次任务有关；重打包需要用户不断另选目录|build_portable.ps1、scripts/publish_portable.py、scripts/portable_common.ps1。每次在私有目录构建，两次真实验收后在目标卷暂存、复核 SHA 并发布。碰到同名保留旧内容，报告新名称；可仅交付 ZIP|before-pack-existing.log|publication-tests.xml 同名、故障和保留原配置；完整产物对应正式打包收据|
|I02|从 Studio 保存配置后立即扫描，同一工程同一目标却报告“重新配置的 CMake 目标或选择依据与原检查点不同”|冷配置会执行编译器探测，已有缓存的配置跳过这批模块，生成的构建图元数据也不同。目标、编译闭包、真实源码及参数没有变化|ecra/build_target_checkpoint.py 和调用它的 CMake 流程。记住第一次配置的缓存条件，重验输入后使用带所有权的 ECRA 构建目录重现冷配置。真实更改仍使当前任务失败。首次预检查接续正式扫描可能多一次冷配置|ui-A01、target-repro、target-ninja、target-make|fixed-ninja、fixed-make、ui-A04/receipt.json；tests/test_object_firmware_target.py 在 Ninja 和 MinGW 对照两个 TU，另行更改源码确认拒绝|
|I03|在数据与共享页导出，任务已完成，原界面只能打开默认目录|已有受控下载接口，进度组件没有调用。用户无法从该界面把结果直接交付到选择的位置|studio/src/ExportProgress.vue、studio/src/api.ts 与随包前端。可下载完整包或确认增量；支持 File System Access 的浏览器另外提供系统“另存为…”。使用已有的一次性下载授权，原归档保留|ui-A03|ui-A04 使用真实下载将完整包保存至 C 盘并核对 SQLite；handoff1 成功完成增量下载、导入、撤销及重复导入|
|I04|源码或工具位于系统盘，或中文工具根没有可用的 ASCII 短名，合法数据路径因盘符、字符或固定长度被预先拒绝|盘符和别名拼写不能证明目录不可写，也不能证明项目路径与工具数据相互隔离|ecra/workspace.py、ecra/portable.py。保留真实工具根、受控写入范围、链接目标及文件归属校验，在系统实际提供的路径上执行操作|源码基线 c0723f5 对应文件、短名探测|unicode-real-make.log、unicode-real-make-exit.txt，同一中文带空格工具根真实 MinGW 与 ARM/Clang 流程；C 盘导出见 ui-A04。原生 Windows 11、全部长度不作外推|
|I05|CLI 明确指定 init 配置保存路径时被要求位于工具数据区；显式选择数据根时，不生效的旧环境值仍可能阻止启动|显式用户交付文件与工具内部受管数据共用规则，解析优先级先校验了非活动输入|ecra/cli.py、ecra/studio_preferences.py。配置导出目标按用户选择排他创建，已有文件原样保留。只对当次实际选择的数据根执行完整校验|基线源码与回归断言|cli-init-external.json、cli-init-preserve.log、tests/test_studio_preferences.py|
|I06|正式打包的未压缩验收中，原生与固件编译、完整静态扫描成功，首次 Git 差异失败。另有测试 Git 进程因缺少空的凭据 reset 值报告 128|独立仓库检查仅凭 GIT_CONFIG_COUNT 存在就拒绝。启动方确实注入 credential.* 和 http.*，均仅用于网络；Windows 子进程还可能丢失空环境值|ecra/git_diff.py、ecra/independent_git.py、ecra/working_snapshot.py。仅当整组都是 HTTP/credential 配置或条目数为零时，从本地 Git 子进程中去除该组。含仓库、外部对象、过滤器或其他语义配置时继续检查。宿主环境和普通 Git 配置保留|final-build.log、首个包 qa/uncompressed/Git 差异 fixture-logs/diff-first.log、fix-regressions.log|git-qa-repro-logs、git-checks.xml。新测试真实镜像、fsck、标签、无 alternates，并用混合危险配置验证仍拒绝|
|I07|成功重打包仍保留多套仅供校验的完整工具链；历史 UI 验收截图被当作发行文档递归复制|打包暂存没有成功后的释放步骤，技术文档与历史测试子目录共用整树复制|build_portable.ps1、scripts/cleanup_portable_stage.py。保留收据和 QA 日志；成功后仅释放本次唯一暂存下的三套重复二进制、候选 ZIP 和临时目录。需要完整现场可用 -KeepBuildWork。技术文档与使用说明保留，历史截图留在源码侧|第一轮暂存 qa/test-tool、zip-check 的物理布局|publication-tests.xml 用真实 NTFS junction 验证外部固件、已交付 ZIP 和证据均保留|
|I08|历史自动化第二次设置同一复核配置返回 HTTP 409；部分界面脚本在启动前失败|复核控制器没有读取当前配置 revision。另一些控制器把含凭据的 session-file 写在工作数据区之外，或指定与实际执行代码不一致的假 Portable 根|修正测试控制器的版本、会话位置、运行根、已派发任务所有权；保持生产并发写保护和凭据边界|local-model-64k-run.log、ui-context.log、ui-missing.log、ui-missing2.log|local-model-64k 后续真实调用进入任务；相应 UI 单列收据，档案和成功模型结论需独立核对|
|I09|迁移旧版 direct/target_ref 配置时，用户需要重新输入已有基准|固定版本模式的校验读取新字段，未转换能唯一确定的新旧对应关系。merge_base 等不同语义不能直接推断|配置加载层把旧 direct 的目标转换为实际固定引用，保留 YAML 原文、注释和高级字段，存在歧义时定位原字段。提交 d42b1bc|legacy-direct.xml 中保留旧型输入；旧版加载行为来自基线实现|legacy-direct.xml、ui-context8/acceptance.json。真实保存后重开和旧配置备份可读|
|I10|Windows PowerShell 5.1 在中文资源路径验证 ARM 工具时读出乱码，合法 ELF 产物和库路径被判缺失|GNU Arm 的路径响应采用 Windows 当前代码页，另一些工具使用 UTF-8。原统一解码使路径指向不存在的文件|scripts/portable_common.ps1 按实际工具解码路径，同时检查退出码和诊断。没有扩大允许缺项的范围。提交 d42b1bc|native-path-experiments.py 和同轮探测日志|d42-repo-release.log、r4-offline.log 中的 cc1、collect2 和目标库实测|
|I11|将整套 Portable 移至中文根后，GCC 驱动存在却找不到同包 cc1/cc1plus|同一工具树的 bin 目录与父目录被映射成互不关联的别名，驱动相对查找 libexec 和标准库时走错位置|ecra/portable.py 优先沿用经核实的整个工具树目录映射，准确校验其物理目标。紧凑构建目录仍使用自己的稳定映射。提交 cf0e9ef|probe-arm-layout.py、native-cmake-bundle-clean.log|tool-layout2.xml、arm-same-checkpoint.py 及对应 ARM 对照。目标产物逐字节一致，原有失败任务可在原数据位置继续|
|I12|真实中文安装根上，CMake 3.29.6 的路径转换在编译器探测阶段崩溃，换成同系列 3.31.12 仍可复现|用纯 CMake 路径转换最小化，复现为 Windows 进程状态 0xc0000409。仅改变项目目录拼写不能解决相同输入|ecra/portable.py、预检查与打包清单对非 ASCII 工具根统一选择随包上游 CMake 4.3.3，ASCII 工具根继续使用 3.29.6。上游归档按 SHA 和运行能力验证。额外发行依赖使包体增大。提交 65229a5|cmake-pure-paths.json、vendor-cmake-4.3.3/pure.log|vendor-cmake-4.3.3/results.json 记录实际配置、ARM 编译链接。最终包的实际使用结果按 ZIP 身份单列|
|I13|较深数据目录中的固定提交工作树在 worktree add 报内部 Git 目录过长，中途退出后原数据槽难以恢复|Git 的内部路径缓冲区与 Windows 能实际打开的路径不一致。原创建状态只允许新建或完全就绪|ecra/independent_git.py 在特定原生失败后验证仓库及目标父目录别名，重新核对 HEAD、common-dir、管理目录、对象库与空 Hooks。仅接续属于同一项目和提交的创建收据，OS 锁保护并行创建。提交 65229a5|deep-git-probe.py、原试验工作区的 diff-first.log|deep-git-engine.xml、deep 固定差异 复测-acceptance.json 的首次与重复 Diff。不同输入和已有未知数据保留|
|I14|未压缩包的 PE 闭合检查把 CMake GUI 的三个系统 DLL 判成缺失，导致正式发布失败|清单遗漏 Windows 实际提供的 d3d12.dll、dwrite.dll、icuuc.dll。真实依赖校验已解析出缺项名|scripts/validate_portable.py 仅补入这三个系统库，保留其余架构、导入项和再分发库检查。提交 d858109|r2-short-formal.log、r2-deep-formal.log，原有效 ZIP 的摘要不变|cmake-system-dependencies.json 记录本机系统路径、签名、摘要。cmake4-pe-verified.json 解析 429 个 PE 文件|
|I15|工作区全量扫描的克隆在深路径中同样遭遇 Git 内部缓冲区限制。给源和目标都使用目录别名仍然失败|fetch-pack 向 index-pack 传递解析后的物理仓库路径，故障与固定提交的 worktree add 不同|ecra/working_snapshot.py 在该原生错误且目标未占用时，使用当前工具数据区的短物理暂存目录执行相同的 --no-local、--no-hardlinks 克隆。验证完整性和无外部对象引用后原子移回，之后校验索引、HEAD 和所有输入字节。提交 84df293|deep-real-cmake-git.log、working-clone-folders.json，三种别名组合的真实失败|working-clone-native-options.json、working-fix-git.xml、native-working-compact-repair.log。原有选项、暂存内容、独立副本保证和源端文件均按回归用例核对|
|I16|两个发布者同时向同一目录发布，分别选择仅 ZIP 和目录加 ZIP，结果同名目录显示第二个构建、ZIP 却来自第一个构建，第二次发布报 WinError 183|两种模式使用不同文件声明名称，分别确认名称可用后都能占用同一基本名称。普通串行测试无法覆盖竞态|scripts/publish_portable.py 为全部模式使用同一排他名称声明，持有期间再次检查名称，并逐个发布真实已校验的文件。Windows 自动释放退出进程的占用。最后改名失败会收回本次临时收据。tests/test_portable_build.py 增加对应回归。提交 fac58e7|publish-order-r4.json。两个可辨识的真实 ZIP，只控制操作交错的时机|publish-order-r5.json，两个发布者各自成功、目录与对应 ZIP 的身份一致。r5-publication.xml 的 5 项用例均通过，包括最终改名故障与旧包保护|
|I17|已生成两份有完整配置的原生 ARM 归档，首次进入多核合并界面时列表长时间仍为空，收起再打开才能选择|读取候选的代码共用整页 busy 状态。进入数据与共享时后台存在其他读取，首次点击打开面板被跳过；没有自动接续。诊断真实 history 返回 2 项且配置散列有效|studio/src/MulticoreCenter.vue 为候选目录读取记录独立的进行中状态，展示读取反馈。再次打开无条目的目录时读取当前第一页。归档、ELF、共享地址、发布和人工记录的校验仍在|linked-cores-source-a/receipt.json、linked-choices.log。两份真实链接 ELF 均在 0x38000000 布置 4 字节对象|修复后完整扫描、合并及重开收据在 linked-cores-source-c/receipt.json、linked-cores-source-r7/receipt.json；两份实际 ELF 和原归档哈希在关闭重开后不变|
|I18|在界面选定真实 H745 的 CM7 和 CM4 原生批次与 ELF，两个原批次各有私有变量，合并时却用第一个核心的 scope 重新取数，可能丢掉另一侧私有成员或因工具当前目录找不到固件而失败|多核组装复用单核提取的后处理，默认以工具启动目录为项目根、重读当前源文件和预处理，且重复应用单核范围。历史归档只授权使用当时的固定证据|ecra/multicore.py、ecra/missing_source.py 及抽取/分类共用的归档路径。合并从所选原始归档恢复每个核心的作用域、函数身份和失败证据，失去依据的位置保留未知。原生独立单核扫描仍读取其真实输入。提交 ae0386c|linked-cores-source-b/receipt.json、linked-choices.log、tests/test_multicore_publication.py|linked-cores-source-c/receipt.json、linked-cores-source-r7/receipt.json。两个 Cortex-M 的共享字为 0x38000000 / 4 字节，last_cm7 和 last_cm4 各自保留；linked-retry-r6/receipt.json 记录失败任务原位重试及两个未更改的原始数据库 SHA|
|I19|在旧归档中保留两个失败的同名编译变体，缺少可区分的 TU 编号。其中只有一个变体的预处理成功；合并后检查 mailbox，被错误排除|把 (source_file,tu_id) 当成唯一键的字典覆盖了先前记录。最后一份成功的标识符集同时被用作多个变体的证据，可能将不确定的共享访问漏报|ecra/missing_source.py、ecra/multicore.py。按已有标识分组保留该组全部证据。无法一一对应的成功证据也要额外保存不可确定项；完整且唯一的映射仍可明确排除无关对象。提交 dab003b|legacy-gap-before.xml 和 legacy-gap-before.log，使用 R6 的冻结源码实测|legacy-gap-after.xml 三项，multicore-r7-complete.xml 25 项及 14 个子用例；linked-cores-source-r7/receipt.json 双核真实构建、合并、重开。对该旧格式降低确信程度，保留用户判断所需证据|
|I20|扫描任务页中已选择手动预算并输入 9 GiB，第一条真实任务详情随后返回，面板自行合拢，输入不可见|TaskCenter.vue 将原生 details 的 open 与异步 detail 反向绑定。用户在读取期间已开始编辑，响应抵达仍强制改变展开状态|只按进入页面时已有的任务焦点决定初始展开状态。之后保留原生展开或合拢；预算范围、执行门禁和实际资源策略保留。重编译前端及随包静态资源。提交 5dec611|task-form-source-a.log、budget-observe-old-b/receipt.json 和前后截图，使用真实响应仅控制返回时机|budget-observe-fixed-b/receipt.json 前后 9 GiB 仍可见；task-form-source-d/receipt.json 实际以 8 GiB 运行并检查两项变量、诊断包、服务重开，npm run build 成功|
|I21|同一真实合成固件的两份模型结果分别把双侧 ++ 判为安全，或引用相邻变量的行号。随后一次模型把函数声明当作排除抢占的证据，另一回合填入归档中不存在的路径|旧契约验证引用行存在，未充分核对行上操作的对象。修格式时禁读源码，不能纠正事实引用。若直接归档，错误的“安全”会覆盖用户看到的模型结论|ecra/native_review_packet.py、review_contract.py、review.py、review_sources.py 和归档读取。新包以原生访问、抢占及实际代码构造有版本的读改写对。目标不符、函数入口和无关递增均不能证明互斥。允许一次有界的引用源码复核。超时落 TECH_FAILED。旧收据使用其原契约验证|review-rmw-before.json，R9A-model.json，R9A2-model.json|R9-rmw-oracles.json 逐条重放 3 份不当结论及 1 份实证结论。新规则拦住前三份。R9A3 的真实 300 秒超时保留。R9A4 从界面仅重试该项，返回 CONFIRMED，真实文件行 10 和 18 均为 ++events。原有 22 个会话保留。模型自然语言另写错两处括号行号，原文和人工核对同时保留。r9-citation-typed-site-tests.xml|
|I22|解压到深层中文带空格目录后，INAV 的 Ruby 生成步骤把两个本应为单个路径的参数拆开，H743 编译失败|固件自带脚本再次拼接命令行。完整引用外层 CMake 调用不足以改变生成器中的路径拼写，部分卷没有可用 8.3 短名|ecra/windows_build_alias.py、portable.py、workspace.py。优先使用原有可用短路径，需要时为本登录会话创建空闲的临时驱动器别名并核对物理指向。最后一个使用者退出时由 Windows 释放。数据仍在所选工具目录。缓存将实际使用的路径纳入比较|R8B-h743.log，R9-development-engine.json|temporary-build-spelling-proof.json 验证同目录、跨进程共用和最后持有者异常退出。R9-development-h743-compiled.json 记录实际链接、388 个 TU 和无缺失输入。R9-dev-embedded-targets/receipt.json 验证真实 arm-gcc、Ninja 和 MinGW 目标|
|I23|深层 Portable 中建立 Git worktree 失败。仅从短别名启动同一命令仍报 Git 内部 gitdir 路径过长|Git 会在管理记录中写入解析后的物理路径。原私有镜像层级过深。扫描和 OpenCode 恢复必须使用同一个管理仓库|ecra/workspace.py、independent_git.py、studio/opencode_recovery.py。新镜像使用项目专属短路径，并保留旧镜像和原状态账本。发生已确认的内部长度错误时，只在此次没有创建残留工作树的条件下尝试工具所有的持久别名。已有或非本次目录不会被接管|R9-git-spellings.json，R9-git-relative-probe.json，R9-git-compact-probe.json|R9-dev-embedded-git-revision2/git.json 在实际深目录中使用包内 Git 通过 23 项。旧布局、无关目录及状态账本均有回归。r9-frozen-scan-preflight.xml 验证相同输入的 MinGW 自动识别、显式目标和检查点接续|
|I24|将 1 MiB 的基线备份到可写目录，因可用空间不足 8 GiB 被预先拒绝，旧行为还会改动来源文件的只读属性|备份沿用了大型扫描的固定预留值，且在普通备份流程同时冻结原件|scripts/freeze_native_baseline.py。按实际文件容量检查，独立复制、逐项哈希、以独占名称发布。默认只冻结新副本。显式 --freeze-original 仍支持有意冻结原件。失败保留可诊断的部分副本|r7-final-suite 的备份失败条目|R9-small-volume-independent-backup.json 实测剩余 6,955,991,040 字节，备份 1,048,576 字节并核对 SHA-256。原件可写，副本只读。r9-freeze-regression.xml、r9-observer-and-backup.xml 覆盖失败、恢复和重名保护|
|I25|650 像素窗口打开主导航后，侧栏盖住同一按钮。鼠标重试 25 秒仍被品牌元素挡住。原 Escape 还会同时关闭当前变量详情|窄窗侧栏从屏幕顶端覆盖页头。按钮的可访问名称只有“展开导航”，状态未区分|studio/src/App.vue、style.css 及编译后的正式前端。侧栏从页头下缘展开，按钮按当前状态显示展开或收起并暴露 aria-expanded。优先收起打开的导航并保留当前变量|R9A-recovery/receipt.json、interrupted.png 和点击拦截详情|R10A-summary-and-menu/receipt.json。真实鼠标开关、Esc 返回同一个变量、两处读取故障转到历史和原位重试、关闭重开均已验证。npm 前端构建记录在 r10-build-navigation.log|

Git 组合回归的 `git-checks.xml` 同时包含 4 个早期失败。对应三个真实目标测试和一个时钟比较测试分别重跑通过，以 `target-fastdisk.xml` 和 `clock-stable.xml` 为准。CMake 4.3.3 的来源及 Windows ICU 的系统归属可在上游核对。[Kitware CMake 4.3.3](https://github.com/Kitware/CMake/releases/tag/v4.3.3) · [Microsoft Windows ICU](https://learn.microsoft.com/en-us/windows/win32/intl/international-components-for-unicode--icu-)

## 前期路径、缓存和复核整改

|原限制或现象|阻碍的场景|实际保护目标|处理方式|用户现在怎样操作|实测证据|
|---|---|---|---|---|---|
|发布目录必须避开已存在的发布名称|发布到团队共享的同一目录，保留上一版|防止覆盖唯一旧包和无关文件|移除目录级拒绝，按本次交付文件精确发布|重复指定同一 -OutputDir，取终端打印的实际新文件名|I01、publication-tests.xml|
|用交付目录存放打包临时文件和 QA|跨盘、仓内输出和普通文件夹使用|避免递归把自身、历史、缓存打入包|源码下唯一暂存与目标卷的原子发布分开；完整发行目录、ZIP 和其收据从资源递归复制中剔除|按需指定 -OutputDir，默认 dist；-ZipOnly 只带走 ZIP 和收据|I01、I07、两套正式打包日志|
|把系统盘、非 ASCII 别名或路径长度当作统一禁用条件|工具放在 C 盘或中文路径|保证受控数据在工具下，底层编译器实际可用|按实际根、链接、真实读写及编译验证；编译工具优先使用可用短路径或独立别名|整套解压至可写目录，固件路径可单独选择|I04，unicode-real-make.log|
|用户配置文件也强制落在工具 workspace|按已有目录组织 YAML|避免无意覆盖原文件|明确的 init 输出采用排他创建，临时数据和默认数据根继续独立|给 init 传 --config 指向期望的文件|I05，cli-init-external.json|
|过期的非活动 ECRA_DATA_ROOT 仍被校验|移动后显式指定一个有效的数据根|实际使用的根要可写、不能嵌套或混入源码|按优先级只校验本次生效值|以 --data-root 选择当前工具的数据根|I05，tests/test_studio_preferences.py|
|冷、热 CMake 配置按同一形式指纹比较|正常预检查后直接开始|输入闭包、目标、编译器及构建图真实稳定|重现原配置条件，重新验证；用户无须手动删缓存|自动识别单一固件目标；真实多候选时再显式选择|I02，ui-A04、fixed-make、fixed-ninja|
|本地差异扫描拒绝网络凭据配置|从配置了联网凭据的终端启动，静态 Git 差异被阻断|确保独立镜像、对象和工作树不被定向至原库|仅移除不参与本地读取的网络选项；不修改用户 Git 设置|按相同方式启动即可|I06，git-qa-repro-logs|
|导出结束只能打开默认目录|直接保存到任意盘、本地交付|保护服务端归档与会话授权|标准下载与显式另存为使用受控下载票据|数据与共享 → 导出 → 下载结果包或另存为|I03，ui-A04、handoff1|
|旧字段可无歧义转换仍被拒绝|复制历史配置后启动|保留原先指定的基准|direct 自动迁移，歧义时指出对应字段|导入已有 YAML，保存前可看原文|I09、legacy-direct.xml、ui-context8|
|工具驱动和资源必须靠同一种路径编码|非 ASCII 工具根及合法工程路径|找到同版解释器、前端、库与头文件|按工具解码，保留整个工具树的相对定位，非 ASCII 安装选择已验证的随包 CMake|保持原有目录与盘符，直接运行正式入口|I10–I12，中文 ARM 配置、链接、提取日志|
|Git 层沿用操作系统目录类别作为失败终点|深目录固定提交与工作区全量|保持相同提交、索引、未提交文件及独立对象库|根据失败的原生操作分别使用验证后的别名或同卷短物理暂存|原位置重试，真实输入变化时按提示重新扫描|I13、I15，两个独立 Git 路径的收据|
|仅凭创建中状态拒绝再次创建|进程异常退出后就地重试|避免接管其他工作树及用户修改|核实状态、项目、提交、注册和清洁度，OS 锁释放后仅接续可证的私有树|返回任务页校验输入并重试|deep-git-engine.xml、ssdui-crash-a/acceptance.json|
|把宿主已提供的系统 DLL 当成应随包分发的资产|包已完整却不能发布|排除缺少再分发运行库的残包|精确加入实机验证的系统库名，继续检查每一个包内 PE|按正常打包参数执行|I14，cmake4-pe-verified.json|
|不同打包模式同时提交到同一目录可能需要操作者手工辨别版本|同一交付目录的并发发布|每套目录、ZIP、收据身份一致，旧包保留|统一占用最终名称，冲突时自动选择新名称|不同任务可以传入同一个输出目录，按实际输出名称交付|I16、publish-order-r4.json、publish-order-r5.json、r5-publication.xml|
|首次打开多核输入有时还要关闭并重开|进入页面后立即选择已有核心归档|只提交有确切归档及链接证据的核心|首次候选读取独立于整页后台活动，实际读取时显示进度|打开多核合并后直接选择核心批次和 ELF|I17、linked-choices.log、双核心链接与合并收据|
|多核归档合并依赖旧固件路径和第一个核心的范围|固件移动、在另一目录查看，或合并具有不同宏和私有符号的两个核心|合并必须有原始事实、核心身份和实际 ELF 地址证据|按每个归档的真实范围与原始证据组合，缺失证据继续显示未知；失败任务可用同一批原输入重试|选择各自的原生归档和 ELF 后合并；原始输入仍能单独查看|I18、I19，linked-cores-source-r7、linked-retry-r6、legacy-gap-after.xml|
|后台首次读取强制收起资源表单|输入预算过程中无法继续填写|根据是否有任务选择合适的初始布局|将首次布局与用户主动展开、合拢分开，保留用户当前选择|打开资源预算填写即可，状态刷新持续显示当前稿|I20，budget-observe-fixed-b、task-form-source-d|
|缺少 ASCII 8.3 工具根就需要换盘或改路径|固件生成器在中文带空格的安装目录运行|传给第三方生成器的引用有效且实际数据可追溯|对同一真实目录自动选择可用的兼容拼写，核对物理归属并安全释放|保持原文件夹及芯片配置，用原入口构建|I22，R9-development-h743-compiled.json|
|深目录需要缩短用户选择的安装根以迁就 Git|固定基准扫描及其后续复核|独立 Git 对象、引用和可恢复的 worktree 注册|缩短工具内部管理路径并自动查找旧镜像|安装根和固件目录继续分别选择|I23，R9-dev-embedded-git-revision2/git.json|
|备份小批次要额外留出 8 GiB，默认冻结原文件|空间适合本次小备份，用户还要继续用原数据|容量、字节独立性和备份完整|按真实复制需求检查容量，逐文件校验，对原件的冻结另设显式参数|给基线备份脚本指定可写目标即可|I24，R9-small-volume-independent-backup.json|
|窄窗口打开导航后只能换页或使用键盘退出|用鼠标临时看导航，再回原变量|保留当前定位并可返回|保留独立的页头开关，Escape 优先关闭菜单|再次点击“收起导航”或按 Esc|I25，R10A-summary-and-menu/receipt.json|

## 后续现场问题与限制整改

### I26 总览刷新期间点选变量丢失

在资源管理器双击正式 R10，打开教学示例后立即点击 `g_counter` 的“查看证据”。页面进入变量列表但右侧一直要求选择对象。可重复的浏览器用例只延后同一真实示例的 HTTP 响应，复现了同一现象。总览先切页，再借用提交操作的互斥入口加载详情，已有请求占用入口时点选被丢弃。`studio/src/App.vue` 改用已有的只读详情加载路径，继续按批次与对象身份校验返回值；重新构建交付的静态资源。修复后检查刷新前、刷新后两个时点，均选中 `g_counter`，最终显示 `main.c:3` 及实际中断访问，归档数据库摘要未变。[R10 复现](<H:/ecra-accept-20261128/evidence/R10B-evidence-while-reading/receipt.json>) · [源码复测](<H:/ecra-accept-20261128/evidence/R11A-evidence-while-reading/receipt.json>)

### I27 保存配置重复探测本机工具

真实浏览器先检查再保存。跟踪实际 Git 探测函数，修复前相同配置执行两次。保存事务重新调用包含工具诊断的完整检查，且丢弃该诊断结果。`ecra/studio/server.py` 让检查和保存共享配置解析、固件路径和数据归属验证，显式检查保留工具诊断，保存继续核对旧版本、同步文件并原子替换。检查和保存现在合计一次 Git 探测，能够重开，YAML 注释和未知字段原样保留。用户的操作步骤相同。[修复前](<H:/ecra-accept-20261128/evidence/r10-redundant-probe-before.xml>) · [修复后](<H:/ecra-accept-20261128/evidence/r11-profile-check.xml>)

|原限制|用户遇到的阻碍|保护目标|调整|现在的操作|实测|
|---|---|---|---|---|---|
|刷新时所有读写共用忙状态|点选总览卡片后详情空白|保证对象属于当前批次|只读请求按批次和对象核对|直接点击“查看证据”|I26，修复前后同一教学对象|
|配置检查和保存各启动一次环境探测|磁盘繁忙时保存等待无关子进程|配置真实且不串写|分别在需要时执行环境检查和保存校验|检查后直接保存，或单独保存有效配置|I27，真实 Git 调用计数及重启回读|

### I28 仅缺摘要分类前缀触发额外模型调用

R10 解压版用真实 OpenCode 复核 `events`。模型给出 `CONFIRMED` 并引用两处无保护自增。仅因中文摘要未加固定前缀，工具又发出 `SUMMARY_FIX`。第二次调用没有最终正文，队列保留技术失败。`ecra/review_summary.py` 和 `ecra/review.py` 现在只在原摘要唯一问题是缺少前缀、添加后的长度、语义一致性及其他原检查均通过时，从结构化状态添加显示标签。原句、分类、源码引用和其余分析逐字保留。归档记录原始回答摘要，重开时从原始 stdout 重新计算并验证，旧收据沿原规则读取。错误标签、相反结论、不完整文字及过长摘要仍走原有修复。原失败队列用只读重放核对，保持历史状态。[真实回答重放](<H:/ecra-accept-20261128/evidence/R12A-native-response-replay.json>) · [修复前复现](<H:/ecra-accept-20261128/evidence/r11-prefix-before.xml>) · [50 项摘要、证据及归档回归](<H:/ecra-accept-20261128/evidence/r12-summary-contract.xml>)

### I29 Portable 自检误杀有进展的差异验收且遗留子进程

在本机新解压 R10，实际运行迁移验收脚本。全量对照已完成、第二次扫描已启动，三次扫描合计达到 600 秒。外层 `subprocess.run(timeout=600)` 只终止顶层 Python，留下该测试的原生扫描进程。`scripts/validate_portable.py` 现在为每条命令在启动前建立独立进程组，保留标准输出、标准错误及真实退出码。组合验收按逐次扫描的真实日志字节和结果收据判断是否有进展，仍有停滞和总时限。`scripts/validate_portable_diff_target.py` 实时写出子进程输出。单步无进展仍会失败。使用活动时间超过停滞上限的真实多阶段进程，以及故意停止反馈的父子进程实测；后者的无关旁路进程正常完成。两个正式门槛仍须真实完成编译、提取和差异语义核对。[同机迁移演练失败收据](<H:/ecra-accept-20261128/evidence/r10-handoff-rehearsal.json>) · [真实进程专项](<H:/ecra-accept-20261128/evidence/r12-portable-process.xml>)

|原限制|用户遇到的阻碍|保护目标|调整|现在的操作|实测|
|---|---|---|---|---|---|
|摘要必须由模型原样写出固定标签|正确的字段和源码证据因第二次模型无正文而未归档|摘要分类须与原始回答一致|对唯一缺失的展示前缀做本地、可重放的格式处理|正常复核即可，详情仍可看原始回答|I28，真实回答及历史队列保护|
|三次全量与差异校验共用单次墙钟时限|机械盘有进展仍失败并留下扫描进程|发布测试不可无限挂起或误报通过|观察本次阶段进展，保留单次与组合时限，按本次进程树清理|使用同一正式命令并查逐步收据|I29，失败前日志、进程与专项回归|

### I30 异常退出后，导出任务留下数据库临时文件

在隔离批次的真实界面发起完整导出，进程在证据校验阶段退出。R12 冷启动正确显示中断，重新导出后，原临时目录里的四个文件合计 163,840 字节，仍全部存在。匿名临时目录的名称及写入者没有随任务保存。强制退出时，Python 清理上下文没有执行机会。[同批次异常重开、重试和人工事件](<H:/ecra-accept-20261128/evidence/R12A-reopen-interrupted-export-retry/receipt.json>)

Studio 现在把任务编号、随机所有权标识和实际写入的文件身份关联。包括 SQLite 实际出现的附属文件。重开时持有该数据根的导出锁，逐个回收已登记且身份吻合的文件。陌生、已替换或无法证明归属的文件保留，原因和重试信息随任务显示。早期版本遗留的匿名目录保留供核对。无法提供稳定文件身份的文件系统可继续通过原有临时目录导出。清理失败不会覆盖已经发布的完整包或人工增量。

修复涉及 `ecra/studio/export_scratch.py`、`export_jobs.py`、`ecra/report_package.py` 和 `ecra/review_archive.py`。在相同扫描批次的真实界面中精确终止新的服务，再次启动回收 164,093 字节已登记文件。重试 29.25 秒，下载包中静态库和所有人工事件与原档相符。另一独立任务、形似摘要的陌生文件、被替换文件和清理失败后再启动的独立断言另列。[真实界面和文件清单](<H:/ecra-accept-20261128/evidence/R13A-registered-scratch/receipt.json>) · [原生强退与隔离断言](<H:/ecra-accept-20261128/evidence/r13-final-archive-core.xml>)

### I31 复核库升级与首次绑定分开提交

原 `ReviewStore` 先开始事务，再调用 Python SQLite 的 `executescript`。该调用会先提交已有事务，导致建表语句分别生效。注入无效 DDL 后可以看到部分表；用错误的批次身份打开旧库也可能先更新其结构。机械盘实际导出的性能记录里，三次建表脚本累计 30.247 秒。[修复前失败](<H:/ecra-accept-20261128/evidence/r12-schema-atomic-before.xml>) · [函数耗时](<H:/ecra-accept-20261128/evidence/r12-native-export-functions.txt>)

`ecra/human_reviews.py` 将 `BEGIN IMMEDIATE` 放入初始化脚本，保持建表、兼容升级和首次绑定在同一事务内完成。身份不匹配或初始化失败会回滚；并发创建只允许一个真实绑定。保留 `synchronous=FULL`、外键、不可改写触发器及人工事件历史。在同一磁盘、同一已关闭批次的两次采样中，完整导出分别为 38.47 秒和 15.11 秒；机器同时有其他测试，数字仅用于复核本次观测。两份输出分别成功导入独立的同级数据根，逐事件核对。[初始化与竞争测试](<H:/ecra-accept-20261128/evidence/r13-five-contracts.xml>) · [原版导出回读](<H:/ecra-accept-20261128/evidence/r12-profile-independent-import.json>) · [修复版导出回读](<H:/ecra-accept-20261128/evidence/r13-profile-independent-import.json>)

### I32 慢盘上重复持久化心跳，证据校验缺少可量化进度

R12 的同一真实导出在证据校验阶段长时间显示未知剩余量。重启后重试用时 415.83 秒。每次心跳都可能写入 SQLite，限流时间记在写盘前；当提交本身超过间隔时下一次心跳随即触发另一次写盘。调用链还已知待核对的索引条目和源文件数量，但未向界面转发。

`ecra/studio/job_progress.py` 在每次完成读写后重新计算间隔，半秒检查取消，有实际变化时持久化，阶段无变化时最多每五秒保存耗时。导入与导出共用这一逻辑。索引成员和源文件只有核对成功才递增，在开始下一段复核事件检查时重置。技术错误继续上报。八个针对性测试覆盖损坏的第二个证据对象、事务回滚、并发、迟到的异物、慢盘回调与重开。完整界面再次打开相同批次并下载已核验结果。[同一失败批次的真实重试](<H:/ecra-accept-20261128/evidence/R12A-reopen-interrupted-export-retry/receipt.json>) · [证据与进度断言](<H:/ecra-accept-20261128/evidence/r13-extra-contracts.xml>) · [真实修复后进度](<H:/ecra-accept-20261128/evidence/R13A-registered-scratch/receipt.json>)

|原限制或障碍|受影响的使用场景|保护目标|整改方式|用户现在怎样操作|实测证据|
|---|---|---|---|---|---|
|异常导出的匿名暂存没有可恢复归属|关闭、重开、继续交付|只回收本任务实际写过的文件|新增按任务和实际文件身份登记的恢复机制|重新打开后直接导出，另有重试清理提示|I30 的真实界面及压力测试|
|核对绑定之前库结构已经发生变化|旧版人工意见迁移、首次并发打开|原记录与正确扫描一一对应|在同一事务内升级和绑定|用原工程直接打开历史，错误身份会保全原件|I31 的旧库、并发及独立回读|
|稳定阶段仍大量写入心跳，已知数量未显示|慢盘导入、导出、取消|可观察真实进展并及时停止|分开检查取消与保存进度，统计完成的真实条目|通过进度面板查看阶段、计数、耗时及取消操作|I32 的原生 IO 与真实下载|

## 仍需保留的输入、归档与清理边界

- 日常受控写入须属于当前工具的数据根。真实软链接、Junction、数据库归属错误或与固件重叠可能导致写入原项目或清理另一任务，仍按对象检查。用户明确选择的导出或 ZIP 单独处理。
- 仅在全部 TU 入账、输入闭包和所有权可证时复用检查点。源代码、编译参数、生成器和动态时钟语义变化需要重新取证。真正不同的同名 static 仍保留独立身份。
- 迁移合并用户数据需要核对内容哈希、SQLite 及历史归属。批次损坏、差异缺少基准对象、复核证据无效会分别失败。外部 OPENCODE_DB 使用用户指定路径；没有配置模型时可使用独立静态扫描与本地报告。
- 真实技术失败不计作模型结论；未能证明私有仓库独立时给出阻断原因。缺少父提交的浅仓库、未物化的对象或影响工作树身份的有效覆盖仍须补足所需输入。


## I33 变量访问记录的下一页被后台保存选中位置挡回

|项目|记录|
|---|---|
|复现与影响|在包含 58 条访问的 F4 实际归档中，选中 shared_drive，前 50 条出现后立即点“继续读取访问”。旧版本保留 50 条，提示上一项操作进行中。最后八处读写证据在这次操作中不可见。|
|根因与修复|Studio 的 App.vue 通过同一个 run 忙碌标志管理位置写入和无副作用的证据读取。现在按当前批次、变量和页偏移管理请求，同一页只能发出一次。失败可在当前位置重试，切换变量后忽略旧响应。|
|行为与验证|58 条源码位置和顺序逐行核实。双击只产生一次 GET，503 后既有 50 条保留，重试能补全。切换到只有一条访问的 slot_00，上一变量的迟到响应不会改变新列表。重开后仍读到原扫描库。|

[修复前的可重复失败](<H:/ecra-accept-20261128/evidence/R14-access-position-before/receipt.json>) · [修复后逐项验证与界面截图](<H:/ecra-accept-20261128/evidence/R14-access-position-after/receipt.json>) · [访问、调用链等七项界面操作](<H:/ecra-accept-20261128/evidence/R14A-native-pages/receipt.json>)

## I34 OpenCode 工程验证拒绝用户选择的外部证据目录

|项目|记录|
|---|---|
|复现与影响|从 scripts/validate_opencode_project.py 指定 --evidence 到工具外可写目录，旧命令在启动 OpenCode 前报“位于当前工具的数据区域之外”。|
|根因与修复|用户选择的报告与运行会话共用了 managed_path 检查。证据输出现在使用用户指定位置，空缺目录自动创建。目录已存在时，在其中创建独有 ECRA-review-* 子目录并打印实际位置。即时会话和未经脱敏的控制台写入工具内的独有临时目录。|
|验证与业务边界|在含无关文件的 H 盘外部目录完成真实 OpenCode 调用，原文件的 SHA-256 保持一致，导出的控制台记录已脱敏。此轮本地 1.7B 模型未满足摘要规则，收据保留 TECH_FAILED，静态库与其他对象保持原状。此证据仅证明目录与技术失败路径。|

[旧版错误](<H:/ecra-accept-20261128/evidence/r13-local-model-A-answer.log>) · [真实调用、已选目录和原文件摘要](<H:/ecra-accept-20261128/evidence/r14-small-local-model.json>) · [外部目录中的实测结果](<H:/ecra-accept-20261128/evidence/R14A-local-small-answer/ECRA-review-j2wd0boa/result.json>)

### 限制清理与可用性整改补充

|原限制|阻碍的用户场景|实际保护目标|删除或调整方式|用户现在怎样操作|实测证据|
|---|---|---|---|---|---|
|无关的后台位置写入也会锁住分页|点击后立即读取后续证据|避免重复请求和跨变量混页|按批次、变量、页控制请求|可直接点“继续读取访问”，失败后就地重试|I33 的旧版失败、故障注入和逐行对照|
|显式指定的诊断输出必须位于工具数据根|保留共享验收目录，按工程收集问题|用户数据隔离、凭据不进入报告|外部目录接收脱敏证据，私有运行文件独立暂存|向 --evidence 提供所需目录，无需清空目录|I34 的外部目录、收据和兄弟文件摘要|

## I35 缺项诊断工具误拒外部工作目录，也不能单独复现所选工具缺失

原验证器限定工作目录在验证程序自己的数据区，给另一份隔离的源码或 Portable 运行时设置目录会提前失败。另一个问题是一次性去掉多项依赖，在含中文的工具目录可能先报另一个缺项。影响诊断脚本及其故障归因。完整安装的运行规则没有因为这项整改发生变化。

现在向 scripts/validate_missing_tools_ui.py 的 --work 指定可写目录即可。验证器在其中新建自己的子目录，准备完整工具后仅暂移一个实际可执行文件，通过真实界面取报告，最后恢复该文件并核对哈希。原有工作目录内容保留。中文目录中的 CMake、Ninja、Git 分别指向对应配置项。[源码版故障注入和恢复](<H:/ecra-accept-20261128/evidence/R14A-missing-single/acceptance.json>) · [正式包故障注入和恢复](<H:/ecra-accept-20261128/evidence/R14B-missing-native/acceptance.json>)

## I36 生命周期兼容测试把后续复核结论规则也当作旧缓存

R14 全套测试第 22 组将当时的最新 validator 摘要硬性等同于历史签名。Git 中仅改持久化生命周期的前后版本确实保留同一有效答复身份，后来改变读改写核对、源码证据和展示前缀的三次修订会改变答复的有效性。原断言把这两种情况混在一起。保留历史配对及经取证的签名，并明确验证后续规则各有独立身份。产品模块未因本项修改。六个原测试文件、相同 76 项在原产品代码上重跑通过。[历史源码签名](<H:/ecra-accept-20261128/evidence/r14-review-contract-history.json>) · [原始失败](<H:/ecra-accept-20261128/evidence/r14-full-suite/022.xml>) · [逐项重跑](<H:/ecra-accept-20261128/evidence/r14-protocol-compatibility-verified.json>)

## I37 两个只读工作台会互相阻止资料读取和任务派发

在 R14 最终包的并行使用中，一项真实复核请求在 CLI 派发前返回 400，日志指向全工具共用的 review-material-lock。独立重放以一个真实读取进程占用读取区间，同时由界面打开资料、由另一进程冻结资料，两者都遇到同一锁错误。整个过程中没有编辑者。已保存材料及原扫描保持原状。[真实未派发记录](<H:/ecra-accept-20261128/evidence/R14B-local-small-answer/ECRA-review-lwwhca0m/result.json>) · [可重复的旧版失败](<H:/ecra-accept-20261128/evidence/R15-material-readers-before/receipt.json>)

ecra/studio/review_materials.py 的 describe 与 stage 原来都申请独占文件锁。R15 将这两个操作改为共享读锁，任务仍只写自己的快照。save 保留独占锁、原始版本比对和备份。读者可以同时打开资料、创建复核任务。正在写入或确实需要等候时，保留未保存草稿，可在原界面重试。源码及交付包分别取证，结论以其收据为准。

## I38 Windows 构建路径测试以盘符拼写判断实际归属

R14 全套测试第 30 组在没有可用 8.3 短名的中文安装目录中，取得了临时的 ASCII 盘符 G。原断言要求其父路径字符串等于原工具的 workspace/a。自 91ab1f2 起，进程可以持有指向同一目录的临时盘符，以支持构建程序；Junction 和真实数据仍属于原工作区。测试现用 Windows 文件身份同时核实父目录、管理目录下登记的同名 Junction 和最终目录。生产路径逻辑没有改动。[原始失败](<H:/ecra-accept-20261128/evidence/r14-full-suite/030.xml>)

### 限制清理与可用性整改补充（诊断、并发及路径归属）

|原限制|受阻场景|实际保护目标|调整方式|用户现在怎样操作|实测证据|
|---|---|---|---|---|---|
|缺项测试工作目录必须位于验证程序自身数据区|另一工具副本、非空目录、中文安装|故障注入仅触及测试副本|每次创建独占子目录，单独停放、恢复和核对一个文件|直接指定可写工作目录|I35 的源码与 Portable 真实诊断|
|打开资料也占用全工具独占锁|多个工作台同时看资料或启动复核|两个输入文件保持一致，编辑冲突不能覆盖他人|读取和任务冻结使用共享锁，实际保存继续独占和核对版本|正常打开资料或启动任务；遇到实际写入冲突可原位重试|I37 的冻结内容、读取和界面结果|

资料并发的源码界面已重测。独立读取返回 200，任务快照退出 0；并发写入返回 400，编辑者的草稿保留。原位重试写入新版本，重开后能够再次读取，两份任务快照保留各自哈希。[R15 源码界面、截图与冻结记录](<H:/ecra-accept-20261128/evidence/R15A-material-contention/receipt.json>) · [39 项资料回归](<H:/ecra-accept-20261128/evidence/r15-material-correct-units.xml>)

I38 的六个原文件已完整重跑，测试方法和已跳过项目的身份逐项匹配。70 个测试及 64 个子用例通过。[实测文件身份、计数及原始命令](<H:/ecra-accept-20261128/evidence/r14-alias-compatibility-verified.json>)

## I39 验收汇总器不能识别模块级测试

R14 的 Git 和独立工作副本专项实测已正常结束，pytest 写入 107 个测试方法和 14 个子用例的完成记录。随后汇总程序假设每个节点都有“模块、类、方法”三段，在没有类名的测试函数上抛出 IndexError。原 pytest 日志及最初的汇总错误均保留。修改验证器，保留完整模块路径、可选类名、函数和参数身份，核对每项 XML、重复身份、子用例计数和真实退出码。[原始 JUnit](<H:/ecra-accept-20261128/evidence/r14-verify-git-ownership.xml>) · [匹配 107 个原节点及 14 个子用例](<H:/ecra-accept-20261128/evidence/r14-checked-git-suite.json>)

Windows 的物理设备已重新查询。20 项目标复测在 C 盘的发行源码上运行，临时固件位于 H；107 项 Git 复测使用同一份 C 盘源码，临时固件位于 E。C 属于 SSD，H 和 E 属于不同的机械盘。旧证据文件名中的 SSD 描述源码位置。不同负载与盘符下的墙钟时间不能直接用于宣称扫描性能变化。[磁盘与分区原始记录](<H:/ecra-accept-20261128/evidence/r15-physical-disk-map.json>)

## I40 显示缩放验收误判恢复成功

最初 Windows 桌面为 175%。旧观察器按 GetDpiForSystem 的缓存值判断恢复，退出后设置页仍选中 150%。已在 Windows 设置中恢复 175%，并用桌面窗口的 168 DPI 交叉核对。验证器现在读取设置页的真实选项，同步测量两个 Studio 窗口的 DPI、浏览器比例、普通与最大化弹窗及底部操作按钮。两个进程的收据原子发布，对 Windows 短暂的共享冲突有限次重试。R14 源码与其实际 ZIP 在 100%、125%、150% 的三轮操作均通过，最终恢复 175%。R15 单独使用其发行收据。[恢复原设置](<H:/ecra-accept-20261128/evidence/r15-display-recovery.json>) · [共享冲突现场](<H:/ecra-accept-20261128/evidence/r14-physical-controls-settings-verified.log>) · [两扇原生窗口、实测尺寸及恢复记录](<H:/ecra-accept-20261128/evidence/r14-display-results-observed.json>)

## I41 源码教学验收的默认和自选输出被拒绝

在发行源码的独立解压副本执行 README 中的 `python scripts/verify_design.py`。20 个样例已分别编译为 ARM ELF 目标文件。旧脚本随后将报告和复核工作区都指向源码目录下的 `output`。复核层拒绝写入，20 个样例均留下不完整的报告。临时固件位于测试工具的 workspace 时，其余 24 项还触发了固件和活动数据根重叠检查。脚本原来的 `--all` 使用 unittest，收集不到仓库中的 pytest 模块函数和参数化测试。[44 项原始错误及真实命令](<H:/ecra-accept-20261128/evidence/R15A-design-oracles/actual-source-command.log>) · [编译收据与源文件哈希](<H:/ecra-accept-20261128/evidence/R15A-design-oracles/receipt.json>)

改动涉及 `scripts/verify_design.py`、两个设计测试夹具及使用说明。命令在工具的专属数据槽运行，将每项完整报告交付到默认或自选目录。已有目录自动创建本次子目录。默认设计验收继续使用标准库 unittest；`--all` 通过 pytest 运行完整测试目录并保留 JUnit。已实际从无关工作目录分别运行默认命令和外部中文已有目录。两次各通过 44 项，并从导出目录重新按实际参数编译全部 20 个固件，核对词条身份、保护、覆盖、访问数、SQLite 和离线证据。无关文件的 SHA-256 未变。[两个目录、40 份目标和回读](<H:/ecra-accept-20261128/evidence/R15A-design-normal-checked/receipt.json>)

## I42 教学矩阵和导出事实与固件输入不一致

旧教学说明将 D11、D12、D15 都列为 UNKNOWN。实际 C 中 D11 的主程序和中断都递增同一对象，BASEPRI 能否遮蔽该中断尚不确定。D12 两个入口直接递增同一对象，另一个函数指针调用不消除这组已证访问。D15 的 CPU 与 UART RX DMA 访问同一缓冲区，DMA 生命周期未证实。三项均应保留 SUSPECT，其中 D11、D15 的覆盖为 PARTIAL。D14 只有地址逃逸，仍为 UNKNOWN。已经更正教学表，保留原有静态分类。[运行前预期与旧表](<H:/ecra-accept-20261128/evidence/R15A-design-oracles/before.json>)

设计测试此前给报告填入一个已解析 TU，同时导出空的 TU 明细。Windows 文本写入还把固件的 LF 转为 CRLF。夹具现在记录 Extractor 实际返回的 TU、诊断与状态，并原样保留提供的源字节。校验已确认 D01 的旧输出为 47 字节、原件为 45 字节。修复后 20 个样例的原件与交付源文件逐字节对应。[首次修复后的核对失败](<H:/ecra-accept-20261128/evidence/r15-design-correct-normal.log>) · [原始 C、实际命令、TU 身份及最终分类](<H:/ecra-accept-20261128/evidence/R15A-design-normal-checked/receipt.json>)

### 限制清理与可用性整改补充

|原限制|受阻场景|实际保护目标|调整方式|用户现在怎样操作|实测证据|
|---|---|---|---|---|---|
|教学报告的外部目录也必须是工具的活动数据根|默认命令、自选目录、保存到已有中文目录|内部复核状态隔离，原文件不被覆盖|隔离每次任务，结果单独导出，明确打印本次目录|使用默认命令或指定 --out；可在已有目录连续运行|I41 的两个真实运行和外部文件校验|

## I43 两个 TU 的原生测量被固定磁盘余量终止

原生性能测量在启动子进程后对所有固件强制保留 8 GiB。现场卷有 7,385,038,848 字节可用，两个 TU 仍在 1.94 秒内被终止。此次终止早于生成输出描述，原来的恢复入口随后只报文件缺失。修改源码辅助入口 `scripts/measure_native_golden.py`。默认以实际写入能力为准，显式 `--reserve-free-mib` 可以保留用户指定空间。保护进程内存的预算继续单独测量。提前中断时指出适用的重新测量步骤。[修复前的原生进程及剩余字节](<H:/ecra-accept-20261128/evidence/R15A-native-space-checked-before/receipt.json>)

修复后在同一卷剩余 7,381,725,184 字节时运行 24.52 秒，读取到两个 PARSED TU 和唯一变量 shared 的 SAFE_PROVEN 分类。发布状态为 STATIC_VALIDATED，静态库及固件源字节均已核对。在非空记录目录中每次建立独立子目录。首次冷测接受新建或预建的空数据槽，用排他文件确定所有者。已有实质数据会改变缓存和磁盘测量基线，可使用另一空槽或按恢复入口继续原测量。11 个测试及 3 个子用例通过，包含显式保留量触发时保留原有文件并记录真实停止原因。[完整出版物及逐 TU 记录](<H:/ecra-accept-20261128/evidence/R15A-native-space-checked-verified/receipt.json>) · [原生测量回归](<H:/ecra-accept-20261128/evidence/r15-native-observer-regression.xml>)

## I44 四个界面验收脚本以活动图标和固定等待代替业务完成条件

真实固件工程保存后，界面会继续读取后台进度。Git 选择器、任务表单及覆盖详情的检查曾因 5 秒内还有活动图标而退出。旧归档第二次迁移在核验完 34 项前也触发了观察器的总时限。改用工程保存操作的响应和持久化的工程身份、目标路由及其已加载内容，迁移检查同时观测实际阶段、进展和最终结果，再校对原文件摘要。保留有界的停滞与总时限。[Git 选择器现场](<H:/ecra-accept-20261128/evidence/R15A-current-git-picker.log>) · [任务表单现场](<H:/ecra-accept-20261128/evidence/R15A-current-task-form.log>) · [覆盖页面现场](<H:/ecra-accept-20261128/evidence/R15A-coverage-inspection/receipt.json>) · [迁移现场](<H:/ecra-accept-20261128/evidence/R15A-current-degraded.log>)

同一发行源码上已经实际重开保存的 Git 基准与工程，发起真实编译扫描并读回诊断 ZIP，打开覆盖详情后核对具体变量，连续导入和迁移同一旧归档两次。修改位于验收脚本，Studio 的业务行为和归档内容照旧。[Git 基准与重开](<H:/ecra-accept-20261128/evidence/R15A-git-picker-retry/receipt.json>) · [正式任务和诊断](<H:/ecra-accept-20261128/evidence/R15A-task-form-retry/receipt.json>) · [覆盖详情](<H:/ecra-accept-20261128/evidence/R15A-coverage-inspection-retry/receipt.json>) · [旧归档重复迁移](<H:/ecra-accept-20261128/evidence/R15A-degraded-retry/acceptance.json>)

### R16 界面观察和隔离环境复测

|观察到的失败|定位与调整|实测结果|
|---|---|---|
|普通令牌运行时，保存人工判定后仍有后台活动图标。早期浏览器检查提前退出。|核对选中变量的保存响应、已归档事件和重开后的来源。|本机 Windows 中等完整性令牌完成全流程，SID 为 S-1-16-8192。[复测记录](<H:/ecra-accept-20261128/evidence/R16A-medium-user-retry/receipt.json>)|
|恢复上次位置时，页面仍在读取，检查脚本已判失败。|等待真实的已保存定位响应，再核对页面显示的变量。|重新进入结果页后定位到 g_counter。[保存位置与重开](<H:/ecra-accept-20261128/evidence/R16A-result-cards-retry/receipt.json>)|
|1,000 个对象逐项判定时，第 88 次搜索在默认的 5 秒内还未显示。|检查当前检索词对应的真实请求及返回身份，然后核对同一变量的详情和写入事件。续跑前逐一核对已签署对象和静态库摘要。|隔离库中找回了连续的前 87 条真实记录，从第 88 个对象继续。最终进度在[逐项持久化记录](<H:/ecra-accept-20261128/evidence/R16A-many-resumed/receipt.json>)。|
|Windows 拒绝为专用测试 VHD 自动分配盘符。|检查真实卷、映射盘和本登录会话的盘符。只有通过新镜像、磁盘及分区身份检查后，才分配空闲盘符。|本次使用 B 盘写至内核返回空间不足，恢复后核对归档，再卸载该镜像。[原失败](<H:/ecra-accept-20261128/evidence/user-disk-full-a-r16/lifecycle.json>) · [测试卷与卸载](<H:/ecra-accept-20261128/evidence/user-disk-full-a-r16-letters/lifecycle.json>) · [界面、原件和重试](<H:/ecra-accept-20261128/evidence/user-disk-full-a-r16-letters/evidence/acceptance.json>)|
|打开后台任务详情时，资源预算场景在上一任务仍运行时尝试编辑。|先核实同一真实任务已结束，编辑时交付已收到的真实详情响应。|草稿继续显示手动 9 GiB，折叠状态和输入值均保留。[控件和快照](<H:/ecra-accept-20261128/evidence/R16A-completed-task-budget/receipt.json>)|

## I45 源码解压后无法沿使用说明找到历史验证和 F4 目标配置

原 README 有三个链接指向提交中不存在的外部验证目录。修订后，H747、F103 链接指向随源码提供的历史记录，H745 链接直接指向可运行的双核验证。F4 目标说明在工作树中存在，但原重建源码清单未收录 `docs/fixes`，用户解压后无法阅读配置及自动识别说明。修正 `scripts/export_rebuild_source.py` 收录该目录的 Markdown 指南。真实源码目录中的 76 处本地引用均已逐项解析。源码 ZIP 导出时再次对归档成员解析这 76 处引用，同时核对 F4 自动选择的二级指南。[原始缺失位置](<H:/ecra-accept-20261128/evidence/r15-user-guide-links-before.json>) · [工作树逐链接回读](<H:/ecra-accept-20261128/evidence/r15-user-guide-links-after.json>) · [F4 配置和下一层指南回归](<H:/ecra-accept-20261128/evidence/r15-guide-regression.xml>) · [重建源码包核对](<H:/ecra-accept-20261128/evidence/r15-corrected-rebuild-source.json>)

|原限制|阻碍的用户场景|实际保护目标|调整方式|用户现在怎样操作|实测证据|
|---|---|---|---|---|---|
|原生测量强制保留 8 GiB，要求记录目录不存在|小工程测量、外部已有诊断目录|避免写满盘、隔离冷启动数据和已有证据|按实际余量和可选保留值处理，在所选目录创建专属记录|为 `--work` 选择已有文件夹，给冷测指定工具内的空数据槽|I43 的两次实测及回归|
|源码 ZIP 排除 F4 配置指南|迁移后不清楚何时自动识别目标，何时显式指定|只交付构建输入、使用说明与教学资产|随源码提供相关 Markdown 指南，排除测试输出|解压后从 README 直接打开 F4 配置和自动选择说明|I45 的工作树和源码 ZIP 路径核查|

## I46 任务日志中文跨页损坏，启动信息出现在编译输出尾部

在已完成的 F407 批次中，磁盘日志为 13,471 字节，原文没有替换字符。旧接口按 255 字节读取 53 页，拼接后出现 24 个替换字符。同一文件一次读取能完整还原。任务头部位于文件偏移 13,339。[原文件、头部位置和失败收据](<H:/ecra-accept-20261128/evidence/native-log-api-before/receipt.json>)

任务服务原先分别解码每个字节页。父进程启动工作进程前没有刷新头部缓冲。修正 ecra/studio/tasks.py 后，解码器读取前一页最多三个先行字节，完整字符在其终止字节所在页面显示。新任务先刷新头部再启动工作进程。原有字节游标继续有效，损坏输入和运行中的尾部分别处理。

修正前后读取的原件 SHA-256 都是 e29b5e60af3b858424453ceb77765233533aefe8415e9eef0c0abfe3ed33c9e5。新版的 53 页拼接与原字节相同，替换字符数为 0。另测四字节字符、单字节分页、无效字节和运行中追加写入。[修正后逐页回读](<H:/ecra-accept-20261128/evidence/native-log-api-after/receipt.json>) · [任务日志回归](<H:/ecra-accept-20261128/evidence/r16-log-page-regression.xml>)

修正源码默认分页实测使用 830 个真实 ARM TU，日志 234,231 字节、4 页。原文与界面拼接分别含 0 和 0 个替换字符。[页面、哈希和重载证据](<H:/ecra-accept-20261128/evidence/R16A-actual-native-long-log/receipt.json>)

关闭实际服务、从另一工作目录重新打开后，再次逐页读取同一任务并核对原件摘要。[服务重开与双向回读](<H:/ecra-accept-20261128/evidence/R16A-reopened-utf8/receipt.json>)

## I47 全量测试长期占用已经删除的临时构建目录盘符

复现时，一个旧版全量 pytest 进程仍持有 15 个指向已删除测试目录的 Windows 盘符，同一登录会话的另一项真实构建路径测试无法获得兼容路径。现场核对了进程创建时间、父进程、源码树和原目标。在它没有执行中的编译器或 Git 子进程时结束该历史测试，系统释放了 15 个过期映射，系统卷、其他已有盘符和独立大工程参考进程仍在原位。历史测试保留原退出状态。[进程、盘符与释放后核对](<H:/ecra-accept-20261128/evidence/r16-retired-duplicate-design-suite.json>)

根因是测试用例会在同一解释器中反复创建并删除私有 ECRA_PATH_ALIAS_ROOT，运行时的兼容路径句柄按进程寿命持有。日常扫描默认使用持续存在的工具目录。修正后的 pytest 清理钩子只关闭本用例取得、位于工具别名区的已删除临时目录句柄。仍存在的路径、其他进程持有的句柄和用户映射保持原有生命周期。交付位置为验收代码 tests/conftest.py。

在同一 Windows 进程中连续执行两项测试。修改前，目录已删除但盘符仍指向旧目标。修改后，已删除映射释放，仍有效的另一映射及系统盘映射均经实际查询核对。另行重跑进程共享、崩溃释放和外部卷保护原用例，通过 1 项。[独立前后对照、命令和 JUnit](<H:/ecra-accept-20261128/evidence/R16A-test-alias-lifetime/receipt.json>) · [原有共享行为](<H:/ecra-accept-20261128/evidence/r16-recovered-drive-lifetime.xml>)

## I48 至 I52 的问题闭环

|编号|操作与影响|根因、修复和行为差异|修复前|修复后|
|---|---|---|---|---|
|I48|重新复核失败后重开，无法从复核中心查看上次签署的答案。|ReviewCenter 只显示本次回答。现按历史收据显示原结论及来源，当前技术失败继续计为失败。|[原始证据](<H:/ecra-accept-20261128/evidence/R16A-history-after-retry.json>)|[回归证据](<H:/ecra-accept-20261128/evidence/R19A-history-after-retry-checked.json>)|
|I49|证据页前端回归出现异步引用错误。|studio/tests/evidence-interaction.test.mjs 没有装配真实页面已有的请求代次和错误状态，补入后复测用户选择的页签。|[原始证据](<H:/ecra-accept-20261128/evidence/r17-ui-regression.log>)|[回归证据](<H:/ecra-accept-20261128/evidence/migration-navigation-studio-regression.log>)|
|I50|Windows 下重开工具，验收脚本偶尔无法读取会话文件。|scripts/validate_opencode_project.py 现在在原有截止期限内重读临时缺失或占用的文件，子进程退出和损坏 JSON 保留相应错误。|[原始证据](<H:/ecra-accept-20261128/evidence/r17-before-session-readiness-repair.json>)|[回归证据](<H:/ecra-accept-20261128/evidence/R17A-history-after-retry-checked.json>)|
|I51|F103 已完成交叉编译和链接，Clang 在 6/20 个 TU 后因短暂共享拒绝中止。|ecra/resource_control.py 把写诊断花费的时间算作已用完的重试机会。现分别限制退避时间和真实读取次数。持续占用、损坏与取消继续产生对应状态。|[原始证据](<H:/ecra-accept-20261128/evidence/R17A-family-f103/receipt.json>)|[回归证据](<H:/ecra-accept-20261128/evidence/resource-final-read-attempts.xml>)|
|I52|51 条真实迁移记录中，用户翻到最后一条，较早的刷新响应将列表改回前 50 条。|MigrationCenter.vue 仅采用最新请求的结果和错误，后台刷新保留目标页。随包前端已重建，迁移服务排序和数据库格式保持一致。|[原始证据](<H:/ecra-accept-20261128/evidence/R19A-migration-order-native-before/receipt.json>)|[回归证据](<H:/ecra-accept-20261128/evidence/R20A-migration-order/receipt.json>)|

I51 的真实 F103 复测解析全部 20 个 TU，保留 58 个稳定对象。[真实编译、提取与归档](<H:/ecra-accept-20261128/evidence/R19A-f103-business.json>) · [独占句柄复现](<H:/ecra-accept-20261128/evidence/resource-lock-before.xml>)。

## 限制清理与可用性整改的补充验证

|原限制与用户场景|实际保护目标|自动处理与当前操作|实测依据|
|---|---|---|---|
|复核失败后界面隐藏历史答复|区分当前失败与原签署|可在复核中心查看两次状态、签名和原文|[失败后重开](<H:/ecra-accept-20261128/evidence/R19A-history-after-retry-checked.json>)|
|瞬时占用和慢诊断迫使用户重跑整批|真实读取全部 TU 的控制信息|自动重读可恢复占用，持续异常保留原因|[恢复、取消与持续占用](<H:/ecra-accept-20261128/evidence/resource-final-read-attempts.xml>)|
|迟到刷新迫使用户再次翻页|保持选定页和记录身份一致|正常点击上一页、下一页，早先的响应返回后仍保留选定记录|[原始 51 条历史](<H:/ecra-accept-20261128/evidence/R20A-migration-order/receipt.json>)|

## 低磁盘容量的隔离复测

R26 的两组测试在系统盘临时剩余空间过低时有九项失败，实际报错来自快照或编译冻结的余量保护。原始结果和高余量卷对同一九项的重跑分别保留。[原 060 组](<H:/ecra-accept-20261128/evidence/r26-ssd-groups/060.json>) [原 061 组](<H:/ecra-accept-20261128/evidence/r26-ssd-groups/061.json>)

## I61 复制文件失败后失去恢复入口

原版实际复制时最后一个测试文件被独占。后台记录了失败和可恢复日志，界面轮询又遇到任务元数据短暂不可读，后续一直显示“复制记录无法读取”。再次用 Windows 独占同一条真实台账，释放后 15 秒内没有任何重新读取请求。[实际复制失败现场](<H:/ecra-accept-20261128/evidence/R27A-true-transfer-resume/receipt.json>) [同一条台账的受控重放](<H:/ecra-accept-20261128/evidence/R27A-transfer-refresh-before/receipt.json>)

DataRootTransfer.vue 原来只轮询运行态，第一次得到 UNREADABLE 就永久停在临时状态。当前组件最多自动复查三次；仍被占用时允许点击“重新读取复制记录”。所有复查均读取原 ID，只有后台读出可恢复日志才显示恢复按钮。过期的请求无权替换当前所选记录。[39 项前端交互测试](<H:/ecra-accept-20261128/evidence/r28-front-end-tests.log>)

A 独占 NTFS 记录后两种重读均显示原失败状态。原先已复制 194/195 个文件，重启后复用 194 个，最终签署记录和静态库均与原件一致。[任务、文件摘要、GUI 与恢复结果](<H:/ecra-accept-20261128/evidence/R28A-original-transfer-recovery/receipt.json>)

## QA11 大型扫描安全停止后的验收器

早期 H743 投入运行 20,108 秒，388 个 TU 全部完成提取。在整机提交额度只剩 1.98 GiB 时，任务按资源策略中断，未发布有效结果。旧界面验收器漏认 INTERRUPTED，会继续等候。验收器现记录终态、原错误和任务身份。[任务、检查点和真实中断的回放](<H:/ecra-accept-20261128/evidence/r27-large-actual-interruption-and-watcher.json>)

升级隔离的原源码安装时，逐个核对旧版 1,026 个文件和升级版 1,027 个文件，保留原工作区。输入闭包、目标检查点、任务和配置库的摘要在升级前后相同。[原位升级的前后摘要](<H:/ecra-accept-20261128/evidence/r27-upgrade-retained-large.json>) [原任务按钮发起的重试](<H:/ecra-accept-20261128/evidence/R27A-large-scan/receipt.json>)

## QA12 覆盖证据的精确跳转验收

在 F407 的归档中，早期验收翻完三页后，固定五秒断言在详情标题出现前退出，当时没有采集目标请求的结果。当前验收从同一个按钮发起，等待该归档和 symbol_id 的单项及精确列表请求，检查 HTTP 成功、两个返回身份一致、列表只有一项，并验证标题及恢复位置。[原失败及当时页面](<H:/ecra-accept-20261128/evidence/R27A-coverage-drill/receipt.json>)

源码版逐条读回 150 个关联身份。两次从点击到正确标题分别用时 1.047 和 1.406 秒。重启后保留原覆盖记录，两份原生静态库摘要相同。[逐次响应时间、身份与重开结果](<H:/ecra-accept-20261128/evidence/R28A-coverage-request-times/receipt.json>)

给浏览器延迟交付原生 HTTP 200 的同一份结果后，原观察器再次在固定五秒处失败。新版等待两个真实读取完成后核对全部业务结果，两次原始响应字节摘要相同。[前后观察器、时长和原始字节摘要](<H:/ecra-accept-20261128/evidence/r28-coverage-observer-replay.json>)
