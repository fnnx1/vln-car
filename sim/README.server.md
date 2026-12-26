# 仿真网页服务端

[项目结构](../README.md#项目结构) · [手动仿真](README.md) · [导航 Agent](../agent/README.md)

[server.py](server.py) 在开发机提供网页和 `POST /step` 接口，管理浏览器会话、原生控制器及导航进程。实车通过[板端 floor](../native/README.md) 的 8765 端口通信，独立于仿真服务。

## 启动自动导航

1. 按[手动仿真](README.md#手动仿真)准备开发环境并安装前端依赖。使用统一代理时，先配置 [DA3 环境和模型路由](../agent/README.da3.md)。
2. 在仓库根目录运行 `python3 -m sim.server --agent`。服务端构建电机程序、桌面版 floor 和 Agent。配置本机代理后，服务端还会启动代理并检查其进程号。
3. 打开[导航页面](http://127.0.0.1:8796/)。默认使用官方 DeepSeek Flash 执行和复核，开启 DA3 几何分析，关闭专家规划。云端导航会上传图像并产生费用。

`VLN_SIM_PORT` 可修改 Agent 模式的网页端口。服务端在启动时读取模型列表，增删模型后需重启服务并刷新页面。

## 帧处理与会话

浏览器提交会话标识、JPEG 图像和控制请求。服务端检查来源和会话归属，将倒置的 JPEG 和命令通过标准输入传给 [floor --room](../native/src/sim.rs)，从标准输出读取状态。控制器复用张量版 CPU 参考实现、双向 LK 跟踪、局部规划和运动授权。`motor --floor-guarded` 向伪串口写入 006–009 轮指令，服务端读回后随状态返回浏览器。

自动导航期间，[bridge.py](../agent/bridge.py) 启动 `vln-agent --sim` 并转交消息。窗口失焦时自动导航继续。页面隐藏或断流时撤销运动并暂停。在同一会话恢复任务后，Agent 丢弃待执行动作，停车获取新图。Stop 和人工取消会结束任务。

## 故障排查

- `/step` 返回 HTTP 409 时，关闭占用同一服务的其他控制窗口。
- 代理启动失败时，查看 `runs/logs/proxy.log`，检查 8798 端口占用和 DA3 环境。模型列表不完整时，核对配置中的模型名和代理状态。
- 模型已回复但小车未执行动作时，按图号检查 `runs/experiments/navigation/room-rust-*/history.jsonl` 中的动作、校验错误和控制事件。

在仓库根目录运行 `python3 -m unittest agent.test_mission agent.test_da3_proxy`，可用本地模拟请求检查任务流程和代理接口。
