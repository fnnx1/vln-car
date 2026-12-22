# PYNQ-Z1 固定标定 floor 原生版

本目录独立于旧版 point.sh。服务使用 Rust、V4L2 C、OpenCV C++ 的 C ABI 和 Verilog，不依赖 Python。网页和标定文件在编译时嵌入。仅迁移固定 floor 模式，手动标定与预览仍保留在旧工程。电机仍由原有独立 Rust 程序在收到新指令时控制。没有避障、硬件看门狗或自动 360° 扫描。

## 复现

在仓库根目录执行。电脑需要 OpenCV 5、Icarus、Vivado/SDK 2018.3、Node、socat、unzip、Rust armv7-unknown-linux-gnueabihf 与 armv7-unknown-linux-musleabihf。交叉链接使用板端同版本文件。将板端 /usr/include 下的 opencv4 和 xrt 目录，以及 /usr/lib/arm-linux-gnueabihf 下的 libopencv_{core,imgproc,video,calib3d,imgcodecs}.so 和 /usr/lib 下的 libxrt_{core,coreutil}.so 解引用复制到本机 target/native/sys/。回放使用本机 target/record/ 下数字命名的原始相机 JPEG，未纳入 Git。

```sh
native/pl/build.sh
cargo test --manifest-path native/Cargo.toml
cargo build
cargo build --manifest-path native/Cargo.toml
node tests/hold.cjs
node native/flow.cjs
native/package.sh
```

本机模拟只绑定随机回环端口，只接受 /dev/pts/ 数字设备。上板前确认没有其他 PL 使用者，当前为 base，HP0 为 64 位，FCLK0 已启用且不超过 100 MHz。使用已校验的 SSH 将新包放进独立目录，解包后先校验 SHA256SUMS。板端 sudo ./board.sh verify 运行 CPU 对照、加载 bitstream、对照每个 DMA 输出与匹配结果、再测不含参考计算的加速路径，正常退出恢复 base.bin。verify 不打开串口和相机。必须先确认这些结果，再启动 sudo ./board.sh floor 并转发 8765 到本机回环地址。floor 会重新验证，DMA 初始化后降权，待命时不会自动运动。不要直接在未知 overlay 下运行 DMA 程序。异常断电后需重新核实 FPGA 状态。旧目录 ~/vln/point 不会被改写。

## 2026-12-22 验证范围

* RTL 仿真两帧随机背压，161160 个整数全部一致。Vivado routed 100 MHz，WNS +0.188 ns，WHS +0.028 ns。含 DMA 4371 LUT、3980 FF、2 RAMB36、6 DSP48。
* FPGA 输入 y=152..240，末行镜像，输出 316×85 个 Sobel 结构张量。ARM 计算最小特征值、阈值、非极大抑制和最小间距筛选。双向 LK 和 RANSAC 继续使用原生 OpenCV。扩区复用局部响应图。整数累加与 OpenCV 浮点路径在临界分数处可能排序不同，样本一致不能证明所有场景等价。
* 断电前 ARM 原生参考与 CPU 模型对照 38 对录像和 2 对合成样本，模式、内点数、目标坐标均无差异。跟踪平均 153.224 / 79.215 ms，含失配重试样本，不含 JPEG 解码。915 到 960 子集复现旧记录的 7 次局部成功、1 次扩区成功、10 次失配。参考为按原参数重建的 C++ OpenCV 调用，未运行旧服务逐请求对拍。
* 本地 HTTP 到 PTY 的联测验证左右旋转、两侧选点、直行、松手和授权超时停车、ZIP 及清空。后续已验证两版 PL DMA 和加载脚本，见 [板测报告](score/README.md)。Rust 板端服务、实车运动和卡顿改善仍待验证。

## 50 cm 地砖标定（原生实车）

原生服务嵌入 point/tile-50cm.json。640×480 旋正帧 10372，按俯拍估算车头前缘在横缝上、左纵缝在 x=-12 cm，车身与纵缝平行。取两条纵缝与前方 50、100 cm 两条横缝的暗线中心，用 Huber 直线拟合后求交。右近角 u=689 在画外，由两线延伸得到。砖中心 (13,75) 对应的第五点由矩阵反投影生成，只检查配置自洽。50 cm 以内为外推。独立污渍像素约 (499,319)，俯拍第二张用四个砖角换算约 (27.8,71.3) cm，车载估计约 (28.2,70.7) cm。共用车身摆位假设，无法验证绝对原点。历史录像 replay、corners 基准和旧服务保留 iPad 参数。
