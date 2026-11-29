# 问题、修复与限制清理

本次全部测试使用独立数据。原工作区的有效批次和复核库仅作只读参考。本表的证据名均相对于本轮 evidence 目录，完整执行状态见验收矩阵。包内逐文件清单、构建日志、用户执行记录和源码对照属于不同的证据。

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

## 限制清理与可用性整改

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

## I45 源码解压后无法沿使用说明找到历史验证和 F4 目标配置

原 README 有三个链接指向提交中不存在的外部验证目录。修订后，H747、F103 链接指向随源码提供的历史记录，H745 链接直接指向可运行的双核验证。F4 目标说明在工作树中存在，但原重建源码清单未收录 `docs/fixes`，用户解压后无法阅读配置及自动识别说明。修正 `scripts/export_rebuild_source.py` 收录该目录的 Markdown 指南。真实源码目录中的 76 处本地引用均已逐项解析。源码 ZIP 导出时再次对归档成员解析这 76 处引用，同时核对 F4 自动选择的二级指南。[原始缺失位置](<H:/ecra-accept-20261128/evidence/r15-user-guide-links-before.json>) · [工作树逐链接回读](<H:/ecra-accept-20261128/evidence/r15-user-guide-links-after.json>) · [F4 配置和下一层指南回归](<H:/ecra-accept-20261128/evidence/r15-guide-regression.xml>) · [重建源码包核对](<H:/ecra-accept-20261128/evidence/r15-corrected-rebuild-source.json>)

|原限制|阻碍的用户场景|实际保护目标|调整方式|用户现在怎样操作|实测证据|
|---|---|---|---|---|---|
|原生测量强制保留 8 GiB，要求记录目录不存在|小工程测量、外部已有诊断目录|避免写满盘、隔离冷启动数据和已有证据|按实际余量和可选保留值处理，在所选目录创建专属记录|为 `--work` 选择已有文件夹，给冷测指定工具内的空数据槽|I43 的两次实测及回归|
|源码 ZIP 排除 F4 配置指南|迁移后不清楚何时自动识别目标，何时显式指定|只交付构建输入、使用说明与教学资产|随源码提供相关 Markdown 指南，排除测试输出|解压后从 README 直接打开 F4 配置和自动选择说明|I45 的工作树和源码 ZIP 路径核查|
