# Zynq-7020 可编程定点计算原型

独立 overlay，复用项目的 PS7、HP0 和 AXI DMA 布线。顶层沿用 vision 模块名，不能和原角点 bitstream 互换。没有改动导航调用路径。Verilog 只接收由可信 Rust 构造器生成的合法程序，未实现任意指令的硬件隔离或异常恢复。

## 编程方式

Rust 的 Program 在每个包内按行分配 128 KiB 双端口 BRAM，共 2048 行，每行 32 个 i16。只使用同一个 Program 返回的 Tile。DMA 输入为顺序命令和数据，执行中可暂停输入。输出由所有 emit 指令按顺序拼接。每个包最后一条指令必须输出，包内不需要 ARM 在两次乘法间发起 DMA。

```rust
let mut p = Program::default();
let a = p.load(32, &a_data);
let b = p.load(32, &b_data);
let c = p.load(32, &c_data);
let ab = p.matmul(a, b, 17, false);
p.matmul(ab, c, 0, true);
let (input_words, expected_output_words) = p.finish();
```

此例三个输入均为 32×32，实际计算 sat16((A B) >> 17) C。所有乘法使用有符号 INT16，48 位累加。emit 输出为移位前的值，符号扩展至 64 位，低 32 位先传。片上写回使用算术右移 0 到 31 位再饱和至 i16，负数右移向负无穷取整。需要由应用选择缩放，串联矩阵可能损失精度。

| 操作 | 语义与限制 |
|---|---|
| LOAD | 每行填零到 32 元素，低 16 位在前，16 个 AXI 字 |
| VMAC | D = A ⊙ B + D，同形状逐元素乘加，原位更新 D |
| GEMM | A[M,K] B[K,N]，1 ≤ K,N ≤ 32，M 受总缓存限制。每个 K 步广播一个 A 值，最多并行 32 列 |
| DOT | 同一坐标窗口的逐元素乘积求和，支持两个平面或自身平方 |
| SUM | 单窗口求和。与 DOT 共用跨行块对齐逻辑和逐通道累加器，最终串行归约 |

窗口宽度 1 至 32，pitch 以 32 元素为单位。image 每行向上补零，按补零后的边界检查。窗口读取相邻两个 BRAM 行块并对齐，越过有效窗口的通道被屏蔽。结果按一行分配，仅首元素有效。暂未实现片上自动回收、跨包持久化、大矩阵自动分块、浮点、迭代式 LK 或多任务调度。

每条指令三个 32 位字。字 0 的 [31:29] 为上表顺序编号 0 到 4，[28] 为 emit，[21:11] B，[10:0] A。字 1 的 [28:23] 为有效宽度，[22:11] 行数，[10:0] 目的行。字 2 的 [31:27] 为移位数，GEMM 使用 [5:0] 存 K，窗口使用 [24:20] 存横向偏移、[19:10] 和 [9:0] 存两个步长。最后一条指令的字 2 带 TLAST。输入输出不跨指令重排。

## 本地复现

从项目根目录执行。依赖 rustc、Icarus Verilog。若 target/record 有 915.jpg、918.jpg，使用 FFmpeg 增加实拍案例。上板打包还依赖 Vivado 2018.3、Node、Xilinx SDK、Rust armv7-unknown-linux-gnueabihf 和 native/README.md 所述 XRT 库。

- `compute/test.sh` 运行 Rust 参考生成器、无停顿和随机停顿 RTL 对照。
- `compute/package.sh --build` 先仿真，再综合布线、检查时序与 DMA 地址、生成 ARM 测试包。已有当前版本 bitstream 时可省略 --build。
- 详细报告在 target/compute/{build.log,timing.rpt,util.rpt,check.log}。构建产物和原始录像不进 Git。

## 2026-12-22 本地结果

含实拍共 13 包，63160 个输入字、6066 个输出字，两种时序均逐字匹配，同时校验 TLAST、TKEEP 和输出暂停时的数据稳定性。无停顿总计 103887 周期，随机停顿 114768 周期。无录像时前 12 包可独立运行。

| 无停顿用例 | 输入与输出 | 周期 | 按 100 MHz 折算 |
|---|---|---:|---:|
| 第 4 包 | 两次串行 32×32 矩阵乘法，只输出最终矩阵 | 6223 | 62.23 μs |
| 第 13 包 | 实拍图像梯度和帧差，48 个 15×15 窗口各 5 个统计量 | 53529 | 535.29 μs |

周期从上一个输出 TLAST 后计至本包输出 TLAST，含理想 AXI Stream 输入、指令、计算和输出。未模拟 Linux、DDR、DMA 启动、缓存同步和打包成本。第 13 包由 Rust 从转正的 320×240 灰度图取 y=170..229，算 Sobel 与帧差，加载三张 320×60 的 INT16 平面。窗口是固定网格。检验 ΣIx²、ΣIxIy、ΣIy²、ΣIxIt、ΣIyIt，未验证最终光流。240 个结果各占一个片上行，三张平面加结果共 2040/2048 行。后续扩展应先考虑回收结果行、减小传输和分块。

Vivado 2018.3 routed 100 MHz，WNS +0.125 ns，WHS +0.024 ns，TNS 和 THS 均为 0。含 DMA 共 14782 LUT、9050 FF、58 RAMB36、2 RAMB18、32 DSP48。计算核自身 11888 LUT、5430 FF、56 RAMB36、2 RAMB18、32 DSP48。逻辑有效数据容量与物理 BRAM 分配量不同，宽双口存储的实际映射存在额外开销。

## 上板复现

先只读确认电源、base 配置、HP0 64 位、FCLK0 已启动且不超过 100 MHz、无其他 PL 用户、无导航服务或电机活动。通过已验证 SSH 将包解到独立目录，校验 SHA256SUMS。仅在已确认 base 的板上运行包内 sudo ./board.sh。该脚本需要 FPGA Manager 和 /dev/mem，使用共享排他锁，运行结束尝试恢复 base.bin，不接触相机和串口。恢复 base 并不恢复其他自定义 overlay。首次板测结果见下文。

verify 内嵌仿真用的输入和参考输出，每包重复 21 次，逐字核对并统计含拷贝、缓存同步及 DMA 的 P50/P95。包 4 和 13 另有同输入 ARM 对照。

## PYNQ-Z1 首次上板结果

[原始记录](board-run.log)对应 c085711 计算位流，CPU 650 MHz，FCLK0 100 MHz，HP0 读写均为 64 位。独立目录 ~/vln/compute-c085711-2d46b9dc。13 个程序各 21 次，6066 × 21 = 127386 个 32 位输出字全部匹配。结束后内核确认重新加载 base.bin，FPGA Manager 为 operating。未启动导航、相机或电机。

| 任务 | ARM P50 / P95（μs） | PL 含 DMA 和拷贝 P50 / P95（μs） | 中位耗时对比 |
|---|---:|---:|---|
| 包 4，连续两次 32×32 矩阵乘，第一次右移 17 位饱和写回 | 1112.6 / 1216.7 | 146.9 / 177.0 | PL 快 7.57 倍 |
| 包 13，48 个 15×15 窗口各 5 项统计 | 425.9 / 430.1 | 1125.4 / 1288.9 | ARM 快 2.64 倍 |

ARM 对照为单线程优化编译的 Rust，i64 累加，窗口一次遍历同时计算五项，未特意手写 NEON。两端均使用同一组预生成数据，计时不含测试包解析、图像解码、梯度生成或结果校验。PL 耗时从已有指令包复制到 XRT 缓冲区开始，包含同步、DMA、硬件执行、轮询及复制回主存，不含组包。P50 和 P95 取排序后第 11 和 20 个样本。未测试完整 LK、导航帧率或行驶表现。

包 13 输入 118116 字节，输出 1920 字节。当前每窗五次独立点积，理想无停顿 RTL 即需约 535 μs，已经超过本次 ARM 中位耗时。可优先比较窗口内融合五项统计、梯度片上复用与减少输入传输。未单独测量每部分耗时。

从仓库根目录先运行 compute/test.sh，确保生成包含 13 包的实拍测试集，再在电脑上交叉编译，普通账号在板上运行 arm-cpu 即可复现 ARM 对照。

```sh
rustc --edition=2021 -O -C target-cpu=cortex-a9 -C strip=symbols --target armv7-unknown-linux-musleabihf -C linker=rust-lld compute/cpu.rs -o target/compute/arm-cpu
```
