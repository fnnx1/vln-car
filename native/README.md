# PYNQ-Z1 固定标定 floor 原生版

本目录独立于旧版 point.sh。服务使用 Rust、V4L2 C、OpenCV C++ 的 C ABI 和 Verilog，不依赖 Python。网页和标定文件在编译时嵌入。仅迁移固定 floor 模式，手动标定与预览仍保留在旧工程。电机仍由原有独立 Rust 程序在收到新指令时控制。没有避障、硬件看门狗或自动 360° 扫描。

## 复现

在仓库根目录执行。电脑需要 OpenCV 5、Icarus、Vivado/SDK 2018.3、Node、Rust armv7-unknown-linux-gnueabihf 与 armv7-unknown-linux-musleabihf。交叉链接使用板端同版本文件。将板端 /usr/include 下的 opencv4 和 xrt 目录，以及 /usr/lib/arm-linux-gnueabihf 下的 libopencv_{core,imgproc,video,calib3d,imgcodecs}.so 和 /usr/lib 下的 libxrt_{core,coreutil}.so 解引用复制到本机 target/native/sys/。回放使用本机 target/record/ 下数字命名的原始相机 JPEG，未纳入 Git。

```sh
native/pl/build.sh
cargo test --manifest-path native/Cargo.toml
cargo build
cargo build --manifest-path native/Cargo.toml
native/package.sh
```

上板前确认没有其他 PL 使用者，当前为 base，HP0 为 64 位，FCLK0 已启用且不超过 100 MHz。使用已校验的 SSH 将新包放进独立目录，解包后先校验 SHA256SUMS。板端 sudo ./board.sh verify 运行 CPU 对照、加载 bitstream、对照每个 DMA 输出与匹配结果、再测不含参考计算的加速路径，正常退出恢复 base.bin。verify 不打开串口和相机。必须先确认这些结果，再启动 sudo ./board.sh floor 并转发 8765 到本机回环地址。floor 会重新验证，DMA 初始化后降权，待命时不会自动运动。不要直接在未知 overlay 下运行 DMA 程序。异常断电后需重新核实 FPGA 状态。旧目录 ~/vln/point 不会被改写。

融合评分版使用[独立部署步骤](score/README.md)。性能与复测版本见[记录](../RESULTS.md)。

## 50 cm 地砖标定（原生实车）

原生服务嵌入 point/tile-50cm.json。640×480 旋正帧 10372，按俯拍估算车头前缘在横缝上、左纵缝在 x=-12 cm，车身与纵缝平行。取两条纵缝与前方 50、100 cm 两条横缝的暗线中心，用 Huber 直线拟合后求交。右近角 u=689 在画外，由两线延伸得到。砖中心 (13,75) 对应的第五点由矩阵反投影生成，只检查配置自洽。50 cm 以内为外推。独立污渍像素约 (499,319)，俯拍第二张用四个砖角换算约 (27.8,71.3) cm，车载估计约 (28.2,70.7) cm。共用车身摆位假设，无法验证绝对原点。历史录像 replay、corners 基准和旧服务保留 iPad 参数。

## 实车电机保护试验

原生服务使用独立的 motor --floor-guarded 路径，必须使用同一包的 floor 与 motor。直行、近目标、转向输出上限分别为 48、38、32。四轮共用幅度，每至少 30 ms 改变至多 2，首步 1，超过 110 ms 没新指令禁止继续升幅，240 ms 断流退出。稳态有新指令时约每 90 ms 重发，换方向需先结束当前进程。松手、失配、超时均立即请求中位，随后间隔 15 ms 再发两次。停车后 stderr 输出最近 128 次发送的相对毫秒、006–009 控制量和系统写入结果。写入成功不能确认各电机收到或执行。没有限流、转速测量或硬件急停。

曾出现单轮异常高速，用户已报告排除。若复发，排查前先断开动力，检查该轮的总线插头、供电、接地、机械阻力和驱动板。通电验证前固定底盘、让四轮离地、备好独立断电手段。不要用旧遥控满幅点动来复现。若再发生单轮异常，应立即断电，先核对发送日志及轮端信号。
