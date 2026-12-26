# Rust 导航 Agent

[项目结构](../README.md#项目结构) · [板端运行](../README.md#rust-导航-agent) · [网页仿真](../sim/README.server.md)

`vln-agent` 在实车上运行于 PYNQ-Z1，在仿真中运行于开发机。它维护任务、观测历史和计划，每轮校验模型提出的动作，再交给本地控制器执行。云端请求在决策线程中处理，等待响应期间小车保持停车，运动授权按原期限到期。

## 导航决策

1. 获取观测。实车通过 [board.rs](src/board.rs) 访问板端 floor。仿真通过 [bridge.py](bridge.py) 与 [main.rs](src/main.rs) 的 `--sim` 入口交换消息。
2. 组织模型输入。[evidence.rs](src/evidence.rs) 将本地测量转换为定性运动和相对方位描述。[mind.rs](src/mind.rs) 组合任务、编号画面、观测历史和本轮可用动作。车体参考图不占用车载图号。
3. 请求决策。[cloud.rs](src/cloud.rs) 发送规划、执行和独立复核请求。网页默认由 DeepSeek Flash 制定计划并选择动作。手动启用 Astra 后，Astra 只在开始时提供一次总体规划。
4. 校验回复。[protocol.rs](src/protocol.rs) 检查动作和状态更新。普通前进可只返回动作。转向、环视、结束任务或更新位置的前进动作还需报告镜头、车身中心和车尾的位置。申请独立复核时保留已有计划。
5. 核对抵达条件。到达局部选点只表示本段移动完成。启用环视时，[scan.rs](src/scan.rs) 根据重叠画面和停稳图核对朝向。Agent 在当前位置完成环视后，才能依据原始任务和场景证据报告抵达。

## 提示词与运行记录

[执行提示词](room.txt) 和[每轮提醒](recall.txt) 指导导航决策。[专家规划](expert.txt)和[独立复核](review.txt)分别使用各自的提示词。[回复格式](reply_guides.json)规定各类决策需要填写的字段。Rust 在编译时嵌入这些文件，修改后重启带 Agent 的网页服务即可重新构建桌面版。

复盘时，从 `runs/experiments/navigation/room-rust-*/history.jsonl` 读取决策图号。例如，图 8 对应 `0008.jpg`，若该图摄于环视结束后，过程图保存在 `scan-0008/`。本地记录保留精确测量，模型收到定性描述。

## 离线验证

在仓库根目录运行以下命令。交叉编译需要 `armv7-unknown-linux-musleabihf` 目标。Python 对照使用 [room.py](room.py) 和 [runtime.py](runtime.py)，需要 Pillow。

```sh
cargo test --locked --manifest-path agent/Cargo.toml
cargo board --manifest-path agent/Cargo.toml
python3 -m unittest agent.test_prompts agent.test_mission agent.test_compare_scan
python3 -m agent.runtime
```

板端 `--preview` 只请求一次观测决策，云端预览会上传图像。`--live` 允许实车运动，须先取得操作授权。
