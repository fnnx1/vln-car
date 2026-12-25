# DA3 与模型请求转发

[项目结构](../README.md#项目结构) · [导航 Agent](README.md) · [转发协议](DA3_PROTOCOL.md)

[da3_proxy.py](da3_proxy.py) 在电脑上按模型名选择上游服务。启用统一代理后，规划、执行和独立复核请求都经过代理。网页的 DA3 选框只控制几何分析。任务状态和运动权限由 Rust Agent 管理。

## 配置与启动

1. 按[环境说明](DA3_PROTOCOL.md#启动与范围)准备 CUDA、DA3 源码和权重。代理启动时就会加载 [Depth](da3.py)，关闭单次请求的几何分析仍需完成模型初始化。
2. 在仓库根目录创建 `runs/`。首次配置时，将[配置模板](proxy-config.example.json)复制为 `runs/proxy-config.json`，填写模型名、完整的 Chat Completions 地址和密钥。已有配置可直接编辑，其他路径可用 `VLN_PROXY_CONFIG` 指定。
3. 本机仿真由[网页服务端](../sim/README.server.md)启动和回收默认代理。若要独立运行，在配置好依赖的 Python 环境中设置 `VLN_PROXY_TOKEN`，从仓库根目录执行 `python3 agent/da3_proxy.py`。两种启动方式应避免占用同一端口。

默认监听地址为电脑的 `127.0.0.1:8798`。板端访问该服务时，先建立通往电脑的转发通道，再将 `VLN_PROXY_URL` 设为板端可访问的请求地址，并配置匹配的 `VLN_PROXY_TOKEN`。

## 请求处理

代理接收发往 `/v1/chat/completions` 的非流式 POST 请求。启用几何分析时，代理只处理最新编号原图，按直行车身外沿估计左右障碍余量。`no_data` 表示该区域缺测，Agent 需结合其他画面判断余量。当前标定 `room-v1` 仅适用于仿真。网页的 Plan only 请求跳过几何分析。

转发前，代理移除内部字段 `vln`，再将上游响应返回 Agent。代理故障时请求失败，只有未配置统一代理时才可使用原有直连模式。

## 验证

在电脑上运行 `curl http://127.0.0.1:8798/health` 检查代理进程。该接口只报告本地服务状态。运行 `python3 -m unittest agent.test_da3_proxy` 可通过本地回环和模拟推理检查协议。GPU 推理和上游鉴权需要分别实测。
