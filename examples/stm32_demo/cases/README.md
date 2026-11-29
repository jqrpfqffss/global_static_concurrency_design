# D01–D20 设计验收固件

每个目录是独立固件，各有自己的 `main` 和中断入口，不能把二十个文件一起编译。旧 Demo 的配置已排除 `cases/*`。

在工具根目录运行（使用已安装依赖的 Python）：

```powershell
python scripts/verify_design.py
python scripts/verify_design.py --all
python scripts/verify_design.py --out "D:\工程验收\本周结果"
```

第一条运行设计验收和控制流反例。第二条使用 pytest 运行整个 tests 目录，包含模块级用例和参数化用例。第三条将设计报告保存到指定位置。设计用例使用真实 libclang，离线完成，不需要模型账户或目标板。

每项验证分类、覆盖完整性、保护、访问与调用链、SQLite、两个 HTML、默认复核队列和离线证据包。默认输出目录是工具下的 `workspace/acceptance/design-acceptance/`。指定目录已存在时，程序在其中建立本次专属子目录并打印实际位置。每次运行都有自己的 `verification.log` 和 `verification.json`。在 `Dxx/.ecra/` 中打开报告，其上一级保留真实源码和编译数据库。

| 场景 | 内容 | 期望分类 / 保护 |
|---|---|---|
| D01 | 无运行期访问 | SAFE |
| D02 | 真正只读 | SAFE |
| D03 | 单 MAIN 串行访问 | SAFE |
| D04 | MAIN 读、ISR 写 | SUSPECT |
| D05 | MAIN/ISR 多写者 | SUSPECT |
| D06 | 旧快照回写 | SUSPECT |
| D07 | MAIN/ISR 共用函数 static | SUSPECT |
| D08 | PRIMASK 完整 RMW | SAFE / EFFECTIVE |
| D09 | 仅保护 READ | SUSPECT / PARTIAL |
| D10 | BASEPRI + 常量宏优先级 | SAFE / EFFECTIVE；额外反例验证 INEFFECTIVE |
| D11 | MAIN 与 TIM4 都递增 value，TIM4 优先级未知 | SUSPECT / UNRESOLVED，保护证据不完整 |
| D12 | MAIN 与 TIM4 直接递增 value，另有未解析的 hook() | SUSPECT / NOT_FOUND，直接访问证据完整 |
| D13 | 无关函数中的未知外部调用 | SAFE，不无关污染 |
| D14 | 地址逃逸外部库 | UNKNOWN |
| D15 | CPU 写 value[0]，UART RX DMA 写入同一缓冲区，生命周期未知 | SUSPECT / NOT_FOUND，覆盖不完整 |
| D16 | 已配置临界区 | SAFE / EFFECTIVE |
| D17 | 未配置 Lock 名称 | SUSPECT / NOT_FOUND |
| D18 | DMB/DSB | SUSPECT / INEFFECTIVE |
| D19 | 单写者但跨 MAIN/ISR 读取 | SUSPECT |
| D20 | 32 个访问、两条 MAIN 调用路径 | SUSPECT，全部展示 |

未知项不是测试失败；恰当保留 UNKNOWN/UNRESOLVED 本身就是验收条件。真实模型结论、目标板交错和 DMA 生命周期证明不属于这些离线测试的验证范围。
