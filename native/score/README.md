# Z1 地面角点加速实测

原 [分项计时](../../vision/results/point-profile-20261222.md) 的静止帧单核 CPU 均值为角点 51.22 ms，双向 LK 28.84 ms，JPEG 9.58 ms，拟合 0.62 ms。原生 [track](../vision.cpp) 先用局部掩膜，失败时换扩区掩膜再次调用 goodFeaturesToTrack。掩膜限制选点，输入仍是整帧。两次可以共享同一张响应图。LK 需要按点迭代、亚像素插值和反向验证，优先保留在 ARM。小批离散点积的[独立实验](../../compute/README.md)已显示搬运成本较高。

## 结果

同一 Z1，100 MHz PL、HP0 64 位、OpenCV 单线程。39 张录像 JPEG 逐张解码，预热一轮后轮换路径顺序测三轮，每条路径 117 次。墙钟从 320×240 灰度图开始，含拷贝、XRT 同步、DMA 轮询和相应 ARM 后处理，不含解码、一次性初始化与参考验证。下表是累计 P50 / P95 毫秒。加速比用 P50 之比。

| 完成阶段 | OpenCV | 裁剪滑窗 ARM | 融合 PL + ARM | 相对裁剪 ARM |
|---|---:|---:|---:|---:|
| 浮点评分图就绪 | — | 7.011 / 7.440 | 1.503 / 2.055 | 4.67× |
| 局部角点列表 | 48.662 / 50.853 | 8.805 / 9.448 | 3.550 / 4.250 | 2.48× |
| 局部和扩区两套列表 | 97.839 / 103.288 | 10.874 / 11.376 | 5.492 / 6.311 | 1.98× |

[第一轮](../corners-board.log)同区域张量 ARM 4.058 ms，PL 2.592 ms。加上 ARM 评分和局部筛选，8.687 → 7.081 ms，仅 1.23×。[第二轮](board.log)将相邻窗口的 Sobel、梯度外积、3×3 和、最小特征值串接，输入从 113920 降到 28480 字节，输出从 322320 降到 107440 字节。日志 path 0/1/2 为 OpenCV、裁剪 ARM、PL。tensor_us 在第二轮 path 2 表示得到定点评分的时间（P50 1.021 ms），不可与 ARM 纯张量直接对比。score_us 两者都包括转成相同尺寸浮点图。ARM 继续负责阈值、NMS、排序和距离筛选。两侧评分精度不同，裁剪 ARM 使用浮点开方，未手写 NEON。

完整 track 含扩区、双向 LK 和拟合，38 对录像、2 对合成，录像中局部成功 11、扩区成功 1、失败 26。非连续帧且失配后保留上次参考图，不能推算实车成功率。第二轮 backend=2 同轮 OpenCV 136.196 ms，融合版 62.331 ms，均值加速 2.18×。[单独运行的裁剪 ARM](cpu.log) 68.834 ms，同轮 OpenCV 141.128 ms。跨轮约 1.10×，参考本身有波动，增益仅供估计。backend=1 在 board.log 是全帧 Sobel 整数模型，在 cpu.log 是裁剪滑窗。backend=3 含逐项验证，不作性能对照。未测实车帧率。

## 正确性和硬件

输入 y=152..239 加镜像行 238，每字四像素。每个有效中心输出 64(A+C) − floor(64√((A−C)²+4B²))，A、B、C 分别为 Gxx、Gxy、Gyy。32 级开方，全流水线支持停顿。除以 128 得最小特征值，理想实数误差小于 1/128。随机停顿仿真 53720 项，板端 39×26860 个分数逐项匹配定点模型。两种掩膜的角点集合与 OpenCV 一致，937、944、946、957 的局部列表次序不同。40 对跟踪模式、内点数和目标坐标无差异。临界阈值和同分排序仍可能影响其他场景。

Vivado 2018.3 布线后 WNS +0.191 ns、WHS +0.025 ns，含 DMA 用 5827 LUT、5676 FF、2 RAMB36、11 DSP48。独立 overlay，未替换 floor。两轮退出都恢复 base.bin。

## 复现

按[原生版](../README.md)准备工具、板端库、录像和上板前检查。仓库根目录依次运行 native/score/build.sh、native/score/package.sh、native/score/cpu.sh。将包和 target/score/cpu-replay 放入板端独立新目录，解包校验后运行 sudo ./board.sh score 和普通用户 ./cpu-replay [0-9]*.jpg。记录标准输出及错误。原张量版本使用 native/pl/build.sh、native/package.sh 和 sudo ./board.sh verify。两种包分目录使用。执行 node native/stats.cjs native/score/board.log 或 node native/stats.cjs native/corners-board.log 复算分位数。第一轮标准错误插入了两条计时行，脚本先移除诊断文字再校验完整样本键。

## 实车启动

通过 score 独立验证后，运行 `native/score/floor.sh target/score/bundle.XXXXXXXX`，参数为已解包并通过验证的评分包目录。生成的新包内含启用 fused-score 的 floor 和 motor。按原生版上板前检查，在新的独立目录校验包，转发本机回环 8765 后执行 `sudo ./board.sh floor-score`。启动会重新对拍并核验相机首帧，默认待命。用户按住 H 或执行按钮才授权运动。松手停车，无自动避障。普通 floor 仍使用原张量包。
