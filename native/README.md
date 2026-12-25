# PYNQ-Z1 实机控制与地面跟踪

[项目结构](../README.md#项目结构) · [实车电机与串口](../ZMotor370B.md)

原生 `floor` 服务使用固定地面标定，通过 V4L2 采集图像，经 C 接口调用 OpenCV，并支持 FPGA 加速。网页和标定文件在编译时嵌入，运行时无需 Python。手动标定与预览仍由 [point.sh](../point.sh) 和 [point/](../point/) 提供。

## 板端进程与控制权限

- [floor](src/) 通过 [vision.rs](src/vision.rs) 和 [flow.rs](src/flow.rs) 处理图像与运动估计，[control.rs](src/control.rs) 执行局部控制。跟踪失效、运动授权撤销或到期时，控制器停车。
- [motor](../src/) 独占电机串口。[guarded.rs](../src/guarded.rs) 处理运动授权，[lib.rs](../src/lib.rs) 定义轮序和串口帧。
- 启用自动导航时，[vln-agent](../agent/README.md) 通过 `127.0.0.1:8765` 访问 [floor 接口](src/http.rs)。`/frame` 返回相机图像和状态，`/agent-state` 只返回状态。

顺时针环视由 Agent 组织。实车默认关闭环视，启用前须标定当前采集模式的水平视场。板端当前采集分辨率为 640×480。切换到 640×360 MJPEG 时，须重新验证取景、[实车地面标定](../point/tile-50cm.json)和跟踪。

独立 floor 服务没有自动避障功能。板卡没有硬件看门狗，现场应备好断电手段。SSH 断开后须现场确认车轮已停。

## 离线检查

在仓库根目录执行。交叉编译目标为 `armv7-unknown-linux-musleabihf`。

```sh
cargo test --locked
cargo board
cargo test --locked --manifest-path native/Cargo.toml
```

[vision/](../vision/) 保存采集工具和共享 Vivado 脚本。部署前核对原生工程使用的 FPGA 配置与驱动版本。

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

## 地面点选跟踪

原生 floor 与三维模拟器共用标定、匹配和规划器。车头横向偏差绝对值达到 2.5 cm 时优先对准，小于此值后直行。转向阶段按横向速度预估制动，停车稳定后允许同向微调。已开始直行的分段不反复切回转向。通常在估计距离 4 cm 内报告到达，预留 1 cm 估计误差。前向剩余不超过 3.5 cm 且总距不超过 5 cm 时停止，不追逐横向余差。

在 320×240 灰度图上，偏点优先用 LK maxLevel=3，近中线优先用 1。先局部再扩区，失配后交换尺度，最后用 23×23 窗口和 maxLevel=2 重试。各次共用角点响应图。近中线若出现至少 1.5 cm 的单帧横向跳变，会比较其他搜索结果的内点数。全部失败则停车，保留上次可信帧。连续完全相同的失败灰度图不重复计算，仍计入失配上限。重试增加的 ARM 时延需要上板实测。

直行时，用可信帧之间的视觉速度和本次帧间隔预测前进位移，限制在 0–6 cm。预测达到 0.8 cm、间隔 15–350 ms 且地面区域平均绝对灰度差大于 2 时，用地面单应矩阵分别初始化正向和反向搜索。带预测的结果至少需要 12 个内点。预测不直接更新位置，支持不足时继续无预测的匹配。保留双向误差、地面刚体拟合及空间分布约束。

通过 HTTP 状态的 `ground_flow` 导出当前选点动作中已接受 LK/RANSAC 地面变换的累计结果，并保留最初选点的图像像素与标定地面坐标。变换从上一可信帧映射到当前车身坐标系，Rust 复合常数大小的旋转和平移，给出车头前缘中点相对动作起点的右/前位移及顺时针转角。内点数与失配数供模型判断可信度。恢复匹配会跨过失配帧，未估到的最后一段不会补算。没有可靠匹配时位移和转角为 null。它是短时视觉相对估计，不是轮速、绝对位姿或独立角度传感器。旋转专用控制不运行该跟踪，因此明确缺测。该字段不增加光流遍数，仍需量测完整控制与上传链路性能。
