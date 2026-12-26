# PYNQ-Z1 单目导航

小车根据单目相机画面和自然语言指令导航。实车和仿真共用 Rust 导航程序与地面跟踪代码。初次使用可先运行[手动仿真](sim/README.md)，再启动[自动导航](sim/README.server.md)。实车操作前请阅读[硬件与操作约束](AGENTS.md)。

## 项目结构

| 模块 | 运行位置 | 主要职责 |
| --- | --- | --- |
| [实机板卡](native/README.md) | PYNQ-Z1 | 采集图像、跟踪地面点、执行运动指令并停车 |
| [导航 Agent](agent/README.md) | 实车在板端，仿真在电脑 | 保存任务与观测，调用模型，校验动作和完成条件 |
| [三维模拟器](sim/README.md) | 浏览器 | 渲染车载画面，模拟底盘运动和碰撞 |
| [网页服务端](sim/README.server.md) | 开发机 | 管理仿真会话，在浏览器、控制器和 Agent 之间传递数据 |
| [DA3 转发层](agent/README.da3.md) | 开发机 | 按模型名转发请求，可附加车身两侧的障碍余量估计 |

实车上，`floor` 从 UVC 摄像头采集图像，向 Agent 提供画面和运动状态。Agent 选择动作，`floor` 负责局部跟踪和运动授权，`motor` 通过 ZLink 控制车轮。等待模型响应时，小车保持停车。

仿真时，浏览器提供相机画面，网页服务端将画面送入 `floor --room`，再从伪串口读回电机指令，交给浏览器更新底盘位置。场景坐标只用于渲染、物理模拟和评估。

启用统一代理后，Agent 通过电脑访问云端模型。运行记录、本机配置和模型文件保存在 Git 忽略的 `runs/` 目录中。[复测记录](RESULTS.md)列出了测试条件和结果。

## 本地运行目录

从仓库根目录启动时，按以下位置查找记录。Rust Agent 和桌面运行器使用启动时的工作目录作为相对路径基准。

- `runs/experiments/navigation/` 保存逐次导航。Rust 使用 `room-rust-*`，Python 对照使用 `room-<随机串>`。每次任务的原图、环视、历史和用量放在一起。
- `runs/experiments/runtime/` 保存桌面合成场景。新记录使用 `runtime-*`，旧记录沿用 `tmp*`。
- `runs/experiments/studies/<日期>-<主题>/` 保存专项实验。复测时新建子目录，记录代码版本、输入来源、运行命令、条件和结论。旧实验保留原目录名。
- `runs/logs/` 保存服务日志，`runs/tmp/` 存放临时文件，`runs/archive/` 存放归档资料，`runs/review/` 留给个人复盘。

代理继续读取 `runs/proxy-config.json`。格式化工具、Qwen Drive 和几何模型分别沿用 `runs/format/`、`runs/drive/`、`runs/geometry/`。与模型环境混放的历史测评仍在原处。旧路径可查本机迁移清单 `runs/archive/paths.tsv`。

## 代码格式化

在仓库根目录运行。需要 Git、GNU Make、带 venv 的 Python 3、Node.js 和 npm、带 rustfmt 的 Rust，以及 PATH 中的 `verible-verilog-format`。CI 使用的版本见[格式检查工作流](.github/workflows/format.yml)。

```sh
make fmt-install  # 首次使用或工具版本更新时安装到 runs/format/
make fmt          # 就地格式化工作区源码
make fmt-check    # 只检查，发现差异时返回非零状态
```

[格式化脚本](tools/format/check.py)按 Git 跟踪的 Cargo 清单运行 rustfmt，按跟踪文件列表对 Python 使用 Ruff，对 JavaScript、HTML 和 Shell 使用 Prettier，对 C/C++ 使用 clang-format。Verilog 使用 Verible。由于条件编译跨越语句块，[`vision.v`](native/pl/vision.v) 只用 clang-format 处理模块接口之后的代码，保留 Vivado 接口属性。

新文件加入 Git 索引后再检查。命令读取工作区内容，格式化后需重新暂存相关改动。GitHub Actions 在推送和拉取请求时运行 `make fmt-check`。后续维护事项见[代码质量待办](TODO.md)。

## 三维寝室仿真

默认任务是从蓝绿色寝室出门，沿走廊找到隔壁的橙黄色寝室，整车进入后在室内过道停车。手动模式使用[本地模拟器](http://127.0.0.1:8787/)，自动导航使用[带 Agent 的页面](http://127.0.0.1:8796/)。两种模式均使用伪串口。

## 桌面导航 Agent 模拟

需要 Python 3 和 Pillow。在仓库根目录运行以下命令。

```sh
python3 -m agent.runtime                 # 离线脚本，默认弱纹理
python3 -m agent.runtime --clear         # 离线正常通道
python3 -m agent.runtime --cloud         # InferMesh，可加 --executor qwen 或 --clear
```

[运行器](agent/runtime.py) 仅在 --cloud 时发送合成图与模拟上下文，使用 INFERMESH_API_KEY 或交互隐藏输入。最多 10 轮，每轮格式或权限错误可重试一次。每次在 `runs/experiments/runtime/` 下新建目录，按编号保存图片和追加式 history.jsonl，裁剪仅影响后续请求。ask_user 暂停并结束本次模拟。

每次决策后，history.jsonl 记录原始 usage 和单次 metrics，usage.json 更新累计统计（包括重试）。elapsed_ms 为决策调用耗时，缓存命中率按累计命中与未命中 Token 计算。InferMesh 费用以供应商账单为准，estimated_usd_range 保留为 null。

云端请求按固定提示词、任务、逐条事件及对应图片、当前状态与权限排列。裁剪或召回早期记录会改变后续前缀。

模拟任务为接近白标箱，箱宽达到画宽 40% 即可报告完成。模拟器按动作类型推进场景，不模拟真实运动学或检验点选精度。连续三次纹理不足后允许 WASD 微动，单次最多 300 ms，全程最多三次。模拟器假定一次微动即可恢复纹理。与实车控制完全隔离。

## Rust 麦轮遥控

电机调试前请参阅 [ZMotor370B 串口测速与闭环备忘](ZMotor370B.md)。

Linux 开发机上使用 Rust stable。板端为 ARMv7 hard-float 静态 musl 程序，只依赖内核接口。点选服务使用 Python 和 OpenCV，运动控制由 Rust 执行。

```sh
rustup target add armv7-unknown-linux-musleabihf
cargo test --locked
cargo build --locked
cargo run --locked
```

最后一行在电脑上预览帧。按 x 退出。

## 通过 SSH 操作

在工程目录运行 ./car.sh deploy 交叉编译并上传到板端 ~/vln/vln-car，先运行无串口自检再替换旧版本。脚本使用交接目录 work/hosts 和有线地址别名校验主机，可设置 VLN_HOSTS 指向同一份可信文件。按 SSH 提示在本机终端认证。运行 ./car.sh preview 在板上预览。

确认四轮悬空、可立即断开电机电源、/dev/ttyUSB0 确为 ZLink 且无其他程序占用后，运行 ./car.sh drive。串口为 115200 8N1。先逐轮记录轮位和正转方向。

每次先轻按空格再单独按一个动作键。静止时空格解锁一次，运动时空格或 0 提前停车。WSAD 或数字 1–4 满幅点动 500 ms，单轮和组合点动为幅度 150、250 ms。重复动作键不会续期。按 x 退出停车。请勿粘贴或积压按键，SSH 延迟可能使指令晚到。

| 按键 | 预期动作 |
|---|---|
| 6 至 9 | 对应 ID 单轮正向点动 |
| w / s 或 1 / 2 | 前进 / 后退 |
| a / d 或 3 / 4 | 华科左转 / 右转，实车方向待核实 |
| q / e | 右侧 / 左侧两轮前进指令 |
| z / c | 左侧 / 右侧两轮后退指令 |

基础动作和停车帧采用 [华科 PKE car_control](https://gitee.com/hustos/riscv-pke/blob/lab5_1_poll/user/user_lib.c)，通过 ZLink 每次写入 60 字节。众灵 STM32 例程 z_motor.c 展示 GPIO 电机驱动，未据此推断总线轮序。已知 006、008 在左侧，009 在右后，007 据此推定在右前。左侧前后顺序和滚轮安装方向尚未核实。按前进极性推导的右转需要左侧前进、右侧后退，按 006–009 顺序是四个正值，与旧 d 同号。左转反之。q/e/z/c 保留旧输出，不保证斜移。

板上本地计时，启动与解锁时不发帧，运动结束时发送一次停车。已写入停车帧时跳过重复请求，写入失败时退出前再尝试。无硬件看门狗，系统挂死、强杀、串口断开或写失败时可能持续转动。首次测试保持悬空，异常立即物理断电。

## 固定相机地面点选（实验）

在开发机执行 `./point.sh deploy`，再运行 `./point.sh preview`。SSH 转发成功后打开 [本地界面](http://127.0.0.1:8765)。服务在板端以普通用户、video 组运行，不对局域网开放。预览不启动电机。Ctrl+C 退出。预览自动加载 point/ipad-35cm.json（假设平板居中、近边 35 cm），可点框外地面测距，超过前方 200 cm 或越过投影地平线时拒绝。相机安装改变后该配置失效。手动标定模式 live 须重新标定，floor 沿用固定标定。

固定相机，确保旋转后的画面能看到前方水平地面。放一个边缘与车身平行的已知矩形，建议用胶带在有纹理的地面标四角和两条对角线交点。填左右宽度、前后长度、近边到车头前缘的纵向距离和中心相对车头中点的横向偏移，单位 cm，向右为正。定格后按近左、近右、远右、远左、中心的顺序点击。中心点不参与拟合，用于校验。仅在矩形内选点。手机表面有高度差，仅供近似验证。任一边小于 20 cm 或投影面积小于 6000 px² 的矩形只测坐标。

**后续实车采集目标为 640×360 MJPEG**，直接选择摄像头的 360p 模式以保留两侧视野。缩放现有 480p 画面无法恢复已裁掉的区域。切换前需适配跟踪和坐标映射并重新标定，详见[取景复测](RESULTS.md)。

板端 V4L2 取 640×480 MJPEG，OpenCV 降采样灰度解码并旋转 180°，在 320×240 上执行双向 LK 跟踪。用地面单应矩阵映射特征点，通过 RANSAC 估计相对旋转和平移，逐帧更新车头坐标系内目标。网页只显示原始 JPEG（旋转后）和板端状态，发送标定、目标和按住授权。当前未做畸变校正、绝对重定位或避障。目标离开可见区后依靠短期里程计，估计可能漂移。

确认 w 前进、路径无障碍且可随时切断电源后，可用 `./point.sh live` 手动标定。相机固定且地面纹理充足，移走参照物后再选地面目标。按住执行，松手取消。live 和 floor 都只接受横偏小于 6 cm 的直行目标。直行段偏差超过 12 cm 时停车，车头前缘距目标估计不超过 5 cm 时停止。需要起点横移或末段横移时停车并提示重新选点。原分段规划的横移逻辑仅用于模拟测试。Rust 的 `--smooth` 和 `--point` 都拒绝旧横移命令，独立遥控按键不变。

Rust 子进程在行驶期间保持串口打开，每 30 ms 每轮加速最多增加 3，减速最多降低 7。前进幅度 60，近处 42。授权过期、跟踪不可靠或未见所需方向进度时取消。无硬件看门狗，网络延迟时停车可能滞后，串口或系统故障可能无法停车。当前低幅度不保证克服静摩擦。首次实车测试需有人监护。

### 手动转向与环视采集（方向待实车验证）

1. `./point.sh preview` 可试拍、下载，电机禁用。floor 和 live 支持手动转向。首次测试先悬空核对左右轮滚动方向，落地后用外部固定参照观察车头转向和底盘中心漂移。
2. 保存起始视角。选择左转或右转会清除点选目标，选择本身不发运动帧。确认页面方向后按住 H 或执行按钮，松手停车。左转 l 和右转 r 分别渐增至四轮 −40 和 +40。转向依靠按住授权和新鲜画面，不依赖地面跟踪，不能检测空转、卡住或转角。
3. 停车请求后至少等待半秒，目视确认停稳，再保存板端最新画面。保持相邻视角重叠，人工判断是否回到起始方向。半秒延时不能证明车身已静止。
4. 单次服务在内存中保留最多 24 张。清空或退出前下载 `views.zip`，内含旋转 180° 校正的 JPEG 和 `views.json`。每条记录包含 file、seq、monotonic_s（板端单调时钟秒数）、yaw_deg（未测量，值为 null）。无自动扫描、覆盖度判断、拼接或上传。


### 已校验地面上的固定标定实车模式

保持本次相机角度、高度与底盘状态不变时可用 `./point.sh floor`。此模式加载 ipad-35cm.json，启动时独占检查串口后释放，不写指令。刷新页面确认“实车模式”。绿色区域表示光流跟踪范围，目标只允许在该区域内的前方 35–60 cm、横偏小于 6 cm。先点正前方平地，再按住执行。无固定步数上限，松手取消，不能保证一次走到。若显示进度不足或方向不符，检查实际运动、轮序、地砖纹理及标定。没有避障和硬件看门狗，需人工监护。相机安装改变后请改用重新标定的 live 模式。

可按住执行按钮或在页面有焦点时按住 H 键。按钮显示板端确认次数，状态栏显示发送给控制进程的更新次数。松开、切出页面或画面超时会请求停车。
同方向进度达到 0.35 cm 后重置计时。累计反向超过 0.6 cm 或 0.85 秒（起步前 10 次更新为 1.25 秒）仍不足则停止。floor 模式在局部特征不足时扩到画面下部更宽的区域，保留双向光流、内点分布和几何一致性校验。失配时停车，从上次可信画面重试。Rust 控制进程 240 ms 未收到新指令会停车退出。以上均为软件保护。
直行接近目标时根据最近地面位移、帧龄和 180 ms 余速预估提前停车。制动后至少等待 280 ms，且连续 3 帧估计目标相对速度低于 2 cm/s，再按新坐标判断是否继续直行。1.8 秒内无法确认停稳时取消目标。估计值依赖地面纹理和固定标定。

### Rust 导航 Agent

[Agent](agent/src/main.rs) 独立进程同时支持模拟器和板端。模拟器由 [Python 桥](agent/bridge.py) 转发摄像头和控制器状态。旧版 agent/room.py 保留作离线对照。两端共用决策状态机、完整图像历史、复核、重试、运动反馈和动作校验。电机和跟踪继续由原生 floor 管理。执行和复核使用同一个选定模型，专家规划可选。

```sh
cargo test --locked --manifest-path agent/Cargo.toml
cargo board --manifest-path agent/Cargo.toml
python3 -m sim.server --agent
```

板端二进制位于 `agent/target/armv7-unknown-linux-musleabihf/release/vln-agent`。张量和融合评分的 floor 打包脚本都包含它。按 [原生服务说明](native/README.md) 启动同版本 floor，在板端另一普通用户终端运行 Agent。需要可写工作目录，云端模式另需 curl、有效 CA、网络及对应密钥，会上传任务及相机图像并产生费用。

- `./vln-agent --preview "任务原文"` 只取一帧供决策，打印建议后退出，不请求运动。
- `./vln-agent --live "任务原文"` 会驱动实车。仅在已授权、通道安全、有人可立即断电时使用。用 floor 网页 Cancel / Stop 中止任务。不要并行手动操作。任务没有轮次上限。没有硬件看门狗。

Agent 通过 127.0.0.1:8765 读取 /frame 和 /agent-state，复用 floor 的 target、turn、hold、stop。等待云端期间不续运动授权。手动停车改变 cancel_epoch，在途旧指令失效。模型返回时检查控制器 ID，运动前对比缩略图，明显变化则结束任务。该检查无法保证检测到运动障碍。板端选点纵向范围和车身边缘参考由当前地面标定投影生成，最终用 floor 复验。模拟器单独使用 90 度相机配置。长任务保留完整历史，图片按需读盘，curl 从临时文件上传请求，磁盘空间和 API 上下文仍有限。

### InferMesh 寝室导航

模拟网页的 **Pause** 保留当前任务和历史，**Resume** 在停稳后继续。窗口失焦但页面仍在渲染时自动导航照常运行，手动驾驶失焦停车。隐藏标签页或通信中断超过一秒会停车并暂停，回到同一页面后点击 Resume。Stop、空格、重置、刷新后由新会话接管或服务退出都会结束原任务。已结束的任务不能恢复。

模拟器 `POST /step` 在原会话和相机帧上附加一次 `pauseAgent: true` 或 `resumeAgent: true`，状态为 `Paused` 或 `Resuming`。恢复可能等待正在进行的云端调用返回，该调用仍可能计费。旧动作作废，导航用新图重新判断。单独环视从新的起始朝向重扫，单独规划不会转为执行。仅限桌面模拟，实车控制协议未变。

在仓库根目录运行 `python3 -m sim.server --agent`，打开[本机页面](http://127.0.0.1:8796/)。用 `VLN_SIM_PORT=8797` 可换端口。若更新过服务端代码，请重新启动服务并刷新页面。官方使用 `DEEPSEEK_API_KEY`。InferMesh 密钥可从 `INFERMESH_API_KEY` 读取，也可在终端用 `--prompt-key` 隐藏输入，或在页面首次导航前输入。网页服务在内存中保留该密钥直到退出。两家执行服务分别缓存密钥，页面切换服务时清空输入框，不自动切换供应商。网页默认关闭一次专家规划。配置 Astra 路由或 `LUCIFERAI_API_KEY` 后可手动勾选，Plan only 仍可单独使用。请求只发往各自的固定地址，禁止自动重定向。

| 角色 | 服务与模型 | 用法 |
| --- | --- | --- |
| 一次规划 | [LuciferAI](https://direct.luciferai.cc) 的 `gpt-6.3-astra` | 可选，Plan once with GPT-6.3-Astra |
| 网页默认执行 | [DeepSeek 官方](https://api.deepseek.com/chat/completions) 的 `deepseek-flash` | 板端显式选择 `VLN_EXECUTOR=official` |
| 板端默认执行 | [InferMesh](https://infermesh-api.jinan.opencomputing.cn/v1) 的 `DeepSeek/DeepSeek-V4.1-Flash` | 页面选择 DeepSeek V4.1 Flash，板端 `VLN_EXECUTOR=deepseek` |
| 备选执行 | 同一 InferMesh 服务的 `Qwen/Qwen4-35B-A3B` | 页面选择 Qwen4 35B A3B，板端 `VLN_EXECUTOR=qwen` |

- **Scan offline** 只在当前位置执行顺时针环视并显示过程图，点击可放大和翻页。无需密钥，不请求任何模型。
- **Plan only** 仅用专家密钥生成一次规划。勾选 Scan clockwise before planning 时会先转一圈，规划后不执行路径。该操作是独立任务，再点 Start navigation 会新建任务，若仍勾选专家则再次计费。
- **Start navigation** 按勾选项环视、规划和执行。执行模型在下拉框中二选一，不自动切换。专家使用[独立提示词](agent/expert.txt)，只接收任务、车体示意、所选格式的环视图（如有）、当前编号图和观测信息，仅可返回 task_model、plan、assessment。专家超时、出错、额外输出动作或格式不符时停车结束。执行模型必须核对暂定规划、显式更新 current_state 和 localized。后续调整、同图纠错与独立复核不再调用专家。禁用专家时由执行模型建初始规划。
- 默认寝室任务勾选 **Require travel before finish**。须至少一段 move_to 的光流末次拟合有效且起始坐标系前向估计超过 5 cm 才开放 finish。该门槛仅拦截无位移的提前结束，不能证明到达。纯观察任务可取消勾选。

**环视的证据与限制**

启用环视的 Rust 导航要求在最终停车位置完成一次完整环视。finish_scan_required 为 true 时不开放 finish。模型须先确认整圈余量，无法安全旋转时保持停车，申请分析或求助。完整回环后，finish_scan_image_id 指向环视后停稳的编号图。结束时 reference_ids 必须包含该编号，observation 应结合侧后方证据与原始任务核对最终位置、朝向和完成条件。原地转向须更新朝向，但可复用同一位置的环视。任何 move_to 都会使结束证据失效。部分环视不算完成。原有行驶要求独立生效。未配置环视的板端沿用既有结束校验。

启用环视时，finish 的 action.status 为 confirmed 或 probable。前者须有充分正面证据。后者须已定位、原有证据充分且环视未发现反证，action 同时给出 prior_evidence、uncertainty 和 contradiction=false，reference_ids 同时引用早于环视的编号图及环视后停稳图。证据不足或矛盾且无法安全获取新证据时，ask_user 结束为 unresolved，不能算成功。故障和取消单独报告。程序校验字段与编号，视觉判断仍由模型负责。

每次环视后同一位置最多一次独立分析、六次单独转向，后续运动须在 observation 说明要获取的新证据。这个上限限制原地重复旋转，不能用移动来刻意重置。位置变化依据光流估计，不能识别绕行后回到同一位置。

起步扫描由操作者确认整圈旋转空间，整个车身和车尾均需留出余量。途中模型也能在能力列表允许时请求 `{"type":"scan_clockwise"}`，并在动作外提供 observation、turn_clearance.sides 和 turn_clearance.rear。仅当光流末次拟合有效且前向位移估计超过 5 cm 才重新开放环视。转动调用原生右转和逐帧授权，期间不请求云端。视觉跟踪使用水平角度重采样和相邻帧彩色条带匹配。累计位移用于采样及触发起点搜索，约每 45° 视觉位移留一帧，最多 12 张。停车后至少等 600 ms 再用新图核对起点。反向、1.25 s 无进展、24 s 总期限、停车后起点复核失败等情况仍中止任务。重复场景、相机离轴、运动模糊和打滑都可能导致误差。

若转动中相邻帧匹配失败，保留最后可靠帧，不续发 hold，不累计角度，不重置进展计时。连续 3 个新帧失配或失配期间距上次可靠匹配达到 250 ms 时，在下一次状态处理时请求停车。此前若能直接与可靠帧匹配，才恢复采样。原生运动授权仍独立到期。失配帧序号范围记录在 unmatched_seq_ranges 中。

仅这种失配中断可交回部分结果。确认停车、等待至少 600 ms 并收到新图后，保存 partial.json（complete=false）。无论所选格式如何，云端导航与规划均使用已保存的独立过程原图，不标角度、不拼全景。Scan offline 不上传。执行器使用新的编号停车图重新定位，本轮禁用前进、完成和再次环视，仅允许有余量依据的短转、可用的分析或求助。取消、失联、控制权变化或停车未确认均不能触发这条恢复路径。

[环视模块](agent/src/scan.rs) 将顺时针过程图保存到每次任务的 `scan-NNNN/`，NNNN 是随后决策图号。完整闭环复核成功后生成 `scan.json`。每张图的 `bearing_deg` 是相对于扫描开始方向的顺时针视觉估计，以首尾重合归一到一圈，不能当作精确转角。环视图不占 image_id，首张停车决策图仍为 1。只能在最新编号原图上选点。环视结束不证明有位移、已通过地标或周围无碰撞。

网页 **Scan format** 控制本次任务的全部环视，包括途中主动环视。板端对应 `VLN_SCAN_FORMAT`。

| 页面选项 | 参数 | 专家 | 执行与独立复核 |
| --- | --- | --- | --- |
| Auto（默认） | `auto` | 各张原图 | 编号缩略图网格 overview.jpg |
| 360 panorama | `panorama` | 一张连续全景 | 同一张全景 |
| Separate frames | `frames` | 带近似方位的各张原图 | 同一组原图 |

选择 **360 panorama** 后点 **Scan offline**，待停车和拼接完成后打开 **View 360 panorama**。点击长图定位、拖动下方视野或用方向键环绕，Home 回到正前，Save JPEG 保存原图。左右边缘在车后相接。只浏览全景不会控制小车。

[全景拼接](agent/src/scan/panorama.rs) 在停车后独立线程执行。将相邻画面按相机内参和累计视觉位移投到同一圆柱，重叠区逐行寻找颜色差异小且避开物体边缘的接缝，窄带融合，末帧与首帧同样处理。输出 `panorama.jpg`，模拟器为 2048×288，横向从左至右依次为后、左、前、右、后。只取各幅共同覆盖的纵向区域。相机偏离旋转中心，近物轮廓和地砖线可能错位。重叠不足或拼接失败时保持停车，结束任务。全景与原图的[配对实测](RESULTS.md#连续全景与离散原图对照)及[离线评分工具](agent/compare_scan.py)可用于复查。

板端在任务文本之后可加 `--expert`、`--plan-only`、`--require-travel`。仅在已获实车运动授权并确认现场安全时才能使用 `--live` 加 `--scan-first` 或 `--scan-only`。仅环视无需密钥。实车默认不开放环视，须先实测当前采集模式的水平视场，以度为单位设置 `VLN_SCAN_HFOV_DEG`，当前支持 75–110°，假定主点居中。实车仍是 640×480，切勿照用模拟器的 90°。预览拒绝启动扫描。该实现只做过桌面模拟与 ARM 交叉编译。

#### 重大决策前的车身位置报告

Rust 执行器在转向、环视、结束，以及首次规划、要求更新状态或主动提交 current_state 时的 move_to 中，要求顶层 `body_position`。它描述动作前的位置，含 camera、center、rear、supporting_evidence、uncertainty 五项非空英文 ASCII 字符串。前三项使用同一固定地标，后两项说明观测和误差。缺少量测时明确写 unknown。普通行驶、静止求助和请求分析无需此字段。报告不代替 localized、turn_clearance 或到达证据，字段齐全也不保证视觉判断正确。见[提示原文](agent/body_position.txt)。

模拟网页在开始导航前可勾选 **Agent width guides (experimental)**，对应 `widthGuides: true`，默认关闭。只有导航执行器最新编号图的副本会显示两条青色直行车身外沿，保存在当次运行目录的 `NNNN.guide.jpg`。历史编号图恢复原图，专家、独立复核、环视、跟踪和实车不使用叠线。两线提供同一行的车宽参照，不表示可选点范围。配套[提示词](agent/width_guides.txt)要求以候选点为中心核对左右余量。图示不覆盖转向扫尾、盲区或安全余量，不能代替通行检查。见[回放记录](RESULTS.md#以候选点为中心复核车宽)。

首轮任务和独立复核都在首张车载图前放置车体参考图。仿真分别发送[镜头位置](agent/vehicle_camera.png)、[俯视相对位置](agent/vehicle_top.png)、[近地盲区](agent/vehicle_side.png)三张独立 PNG，每张都附有 vehicle_reference 标签。板端保留单张[无尺寸渲染图](agent/vehicle.png)。每张参考图在每份请求中只出现一次，随历史重发并计入图片用量。渲染图取自模拟器同一车模，蓝色镜头标识车头，不参与图像编号或地面标定。模拟相机光心在车头前 1.3 cm，车身中心和车尾分别在光心后 14.3 cm 和 27.3 cm。地面标定从车头算起。这些尺寸只用于本地计算，模型收到的参考图保留相对关系。改动相机或车模后同步更新 agent/sim_geometry.json 和 agent/draw_vehicle.py，运行 `python3 agent/draw_vehicle.py` 重绘。模拟相机的图像下沿在水平地面上投影到车头前约 25.6 cm，实车近处盲区和视场角待测。

**定位不确定时如何处理**

遇到岔路、改变路线或准备结束任务时，先比较固定地标、相对朝向、可见变化和车尾余量。地标离开画面或局部点到达，均不足以证明已经通过。如果不确定刚经过了什么、自己在哪一侧或是否正沿原路回看，暂停前进。在轮侧和车尾有足够空间时朝已知地标短转，每次停车后比较重叠画面，确认地标次序、位置和朝向。只有下一个视角能提供新证据时才继续转动。若无法确认旋转空间，保持停车并申请分析或求助。当前位置明确、只是前方目标尚未出现时，仍可沿已确认安全的路线短移。

**回复与校验**

- [主提示词](agent/room.txt)、[每轮提醒](agent/recall.txt)和[独立评估](agent/review.txt)共用车载视图编号。请求中的 `reply_guide` 按阶段提供[回复要求](agent/reply_guides.json)。合成测试使用单独的动作协议。
- 未启用专家时首轮提交 `task_model`、`plan`、`localized`、`observation`、`decision_summary` 和 `action`。普通轮没有重要变化时可只提交 `action`。后续通过 `plan_update` 按字段覆盖，省略项继承。仍支持完整 `plan`，两种写法互斥。
- 每次提交 `current_state` 时，必须同时提交顶层布尔值 `localized`。为 `false` 时只接受转向、`request_analysis` 或 `ask_user`。若这样的回复校验失败，同图重试进入 `recovery_only`，移除前进、结束和原地刷新能力。被拒回复不写入规划。
- 转向时用 `observation` 说明要核对的地标，用顶层 `turn_clearance.sides` 和 `turn_clearance.rear` 分别写明两侧和车尾余量依据。短转动作只含 `type` 和 `duration_ms`，全周环视只含 `type`。若余量说明出现 [未确认等英文短语](agent/clearance_doubts.txt)，本图只保留可用的分析与求助动作。短语匹配可能误拒或漏检，无法验证视觉判断是否属实。
- 旋转后、移动返回 `STALLED` 或 `UNCONFIRMED` 后、上次定位不明或进行复核裁决时，`state_update_required` 要求最终决策显式更新 `current_state`。若 `previously_uncertain` 为真，还须在 `observation` 中说明新证据。申请分析仅提交动作和问题，不改变规划。结束时提交完成证据、最终位置、`localized=true` 和 `remaining_plan` 字符串 `"None"`。

用户任务原文保留，网页状态、操作日志和控制器事件统一为英文 ASCII。模型输出文本也执行 ASCII 校验，避免异常响应把非英文状态带进日志。

DeepSeek V4.1 Flash 全程开启思考，包括专家交接、普通轮、独立复核、裁决和同图纠错。请求同时设置 thinking.type=enabled、chat_template_kwargs.enable_thinking=true 和 reasoning_effort=high。每次最多 32768 个输出 tokens（含思考）。Rust 不设置推理总时限，仅限制建立连接为 15 秒。Python 离线对照的 DeepSeek 云调用使用 timeout=None。服务端仍可能断开。等待时保持停车，若服务不返回可以手动停止任务。取消任务不能保证服务端停止计费。导航线程的相机帧龄、控制权和运动期限保护不变。

Rust 专家和执行模型遇到常见网络中断、curl 超时、HTTP 408、429、500、502、503、504 或成功传输但响应无法解析为 JSON 时，保持停车，间隔 1 秒、3 秒重发相同请求，单次请求最多尝试 3 次。InferMesh HTTP 400 仅在明确报告内联图片上传时对象存储 500 且空间耗尽时重试，记录 image_storage_full，不保存错误正文。普通 400、401、403、413 等直接报错。模型动作校验与同图纠错仍独立执行。每次尝试计入 usage.json 调用次数，history.jsonl 记录 attempt、http_status、curl_exit、retry_after_s。服务端已处理但响应丢失时，重发可能重复计费。

Qwen 保持原配置，无专家首轮及复核裁决开启思考，4096 tokens、90 秒。专家交接、普通轮、独立复核和纠错关闭思考，2048 tokens、40 秒。Qwen 主决策超时后同图快速重试一次。Astra 仍为 4096 tokens、90 秒。

有序目标按指定参照比较候选，分别记录可见、经过和到达。选点前检查两侧轮迹与近处杂物，远处顺序未明时仍可沿清晰路线推进。观察、任务理解和规划字段均不设字数限制，按决策需要维护地标、次序、未决问题和失败经验。后续请求原样携带此结构。连续转向至少三次、疑似重见旧视角或连续两次选点停滞时，Agent 直接开启思考复核路线。自动复核距上次复核或主动分析至少三轮。后续决策可通过 request_analysis 在 observation 指明疑问和图号。主动和自动复核均先额外调用一次独立评估，仅输入用户任务、未编号车体图、全部编号车载原图、所选格式的环视图和运动事件，不提供历史对话、问题或红点图。独立报告 independent_review 无动作权限，格式错误或网络不可用时丢弃。主模型随后结合完整历史开启思考裁决。无专家的首轮和复核裁决要求返回 decision_summary，含 evidence、alternative、uncertainty、next_check。网页显示报告和摘要，history.jsonl 保存独立报告与 reply.decision_summary，不记录内部推理。分析期间保持停车，仅最终决策更新计划。模型只在新证据改变理解时提交带原因的字段级 `task_model_update`。JSON 解析或校验失败时保持停车，逐次追加本轮错误，沿用各模型的纠错预算，最多重试 3 次。帧历史按 image_id 排序，记录主机接帧单调时间、相邻间隔、动作请求、控制器事件和视觉跟踪反馈。轮指令不是轮速测量。思考内容不显示给网页，只解析最终 JSON。寝室导航在选点移动或旋转后提醒核对定位，在最近两次选点均报告累计进度不足、连续转向至少三次、疑似重见旧视角、静止刷新后或到达局部点时，按需将英文提醒写入请求末尾的 `reminders`。可在 history.jsonl 的 context 中核对触发情况。提醒只影响模型决策，不授予新动作或延长运动授权。运行 `python3 -m unittest agent.test_prompts agent.test_mission` 检查 Python 对照版及 Rust 进程级协议，测试用本地替代响应。

本地 history.jsonl 的 frame 记录每段 move_to 的选点的百分比、图像像素和标定地面坐标，以及板端 ground_flow 累计估计（动作起始坐标系下前向/横向位移、转角、有效匹配数和失配数）。百分比原点在左上，x 向右、y 向下。光流复用已有双向 LK/RANSAC 结果，不增加一次图像遍历。估计会漂移，失配后覆盖可能不完整。独立旋转和纯观察明确缺测，光流本身不能证明实际车身运动、抵达、障碍接触或打滑。稀疏观测下不要求穷尽验证，模型可依据现有证据判断是否完成，并简要说明重要的不确定性。

保持单窗口在前台，空格或 Stop 中止。页面失联超过 1 秒会清除待发指令并关闭当前 Agent，已发出的云端请求仍可能计费。任务不设调用轮次上限，持续调用会产生费用。每次请求按 user 和 assistant 交替发送本任务全部决策图片、运动事件和通过校验的模型回复。主动分析请求保留在对话中，内部思考和被拒绝的回复不进入历史。选点标记副本随结果追加，原图和已发送的对话前缀保持不变。新任务独立建档，长任务可能超出 API 请求或上下文限制，结束后可从当前位置继续新任务，或先重置场景。车载回放只保留在当前页面，刷新会丢失。逐轮 JPEG、history.jsonl 和 usage.json 保存在 `runs/experiments/navigation/room-rust-*/`。usage.json 按模型记录调用次数、耗时和可用的用量。finish 是模型的判断，需独立核对终点。

三维模拟中，Agent 将合并后的最新计划（global_plan、current_state、remaining_plan）附在下一轮请求末尾，允许根据新图自主重规划，用户任务和原始事件保持不变。可用 rotate_left / rotate_right 分步原地观察，也可在可见通路上选点换视角。旋转幅度由 VLM 通过 duration_ms 指定（整数 300–1800 毫秒），按时间限制授权，实际角度未知，每次停车复看消耗一轮决策。

对于方向和次序任务，Agent 提示模型保持原参照系，在通路清楚时短移换视点，方向不明时再转向。模型可用 reference_ids 从本轮图像中选最多 3 张关键图作为重点参照。选点后在原图副本 `*.marked.jpg` 上用红点标出控制器回报位置，缺失时采用请求位置。随图元数据关联结果图号及 REACHED、STALLED 或 UNCONFIRMED。最新图及本地原图保持干净。本地原始 motion_summary 给出光流净位移估计，缺失时为 null。failure_memory 汇集所有停滞或未确认到点的记录，不能直接推断碰撞。重试复用同一组图，成功后清空本轮错误。

[模型输入](agent/src/evidence.rs)从本地记录提取定性证据。规划、执行和复核不接收控制器的物理尺寸、标定距离、位移、转角和帧时间。图号、选点百分比、转向时长和用户原文保留。完整环视的离散图按相对方位描述，部分环视不给方位。移动结果保留源图、结果图、请求点和状态。光流只提示前后运动、横向偏移、转向趋势和跟踪可信度。提示词要求用地标、遮挡及视角变化定位，避免从动作次数、时间或路程推导位置。

DA3 的 no_data 只说明该侧缺测。可根据近期画面、环视重叠和中间运动，间接判断曾经看清的地面是否覆盖当前轮迹和尾角。用 observation 记录缺测，用 turn_clearance 说明综合证据。若仍有疑点则保持停车。详见[协议](agent/DA3_PROTOCOL.md)和[回放](RESULTS.md#定性反馈与缺测回放)。

progress 提示是否反复转向或停滞、上次选点结果和疑似重复视角。Rust Agent 比较最近一次选点请求后最多 48 张车载图的缩略图，允许水平偏移。相似提示可能受重复纹理影响，仅供模型复核，不限制转向次数，也不代表实际位移或完成一圈。

### Qwen Drive 本地离线问答

本机已部署的实验环境位于忽略目录 `runs/drive/`，不随 Git 分发。在仓库根目录可运行以下命令，问题后可附多张本地图片。仅调用官方 4B 视觉问答，无运动接口。见[配置与对照](RESULTS.md#qwen-drive-本地固定回放)。

```sh
runs/drive/env/bin/python runs/drive/ask.py 'Where is the open doorway?' runs/experiments/studies/scan-ab-20261224/0/01.jpg
```

## DA3 电脑代理

参考 [配置模板](agent/proxy-config.example.json) 配置好本机 `runs/proxy-config.json` 后，运行 `python3 -m sim.server --agent` 自动启动统一代理和[网页模拟器](http://127.0.0.1:8796/)。随导航发出的 Astra 规划、执行和复核均经代理。网页默认开启 DA3，取消勾选只关闭几何增强。开启时禁用车宽辅助线，实车尚未标定。详见[两段转发协议](agent/DA3_PROTOCOL.md)和[Astra 复测](RESULTS.md#astra-环视规划代理复测)。
