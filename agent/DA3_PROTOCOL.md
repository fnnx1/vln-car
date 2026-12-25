# DA3 视觉代理协议 v1

Rust Agent 在 PYNQ-Z1 上管理任务、历史、复核、动作校验和取消。网页仿真在桌面运行同一 Rust 实现，Python 桥只搬运模拟数据。代理按请求计算，不保存会话，不接收电机命令，不接触仿真真值。只有决策线程等待推理，运动授权和停车路径独立。

## 启动与范围

参考[模板](proxy-config.example.json)填写使用的路由。有有效路由配置时，从仓库根目录运行 `python3 -m sim.server --agent`。默认读取 `runs/proxy-config.json`，可用 VLN_PROXY_CONFIG 覆盖。配置文件的 routes 对象以模型名为键，每项包含完整 HTTP 或 HTTPS Chat Completions 地址 url 和明文 api_key。真实配置留在被忽略的 runs 下。网页启动时读取模型名，代理每次转发时读取路由。

默认回环代理为 127.0.0.1:8798，模拟器自动生成或读取 VLN_PROXY_TOKEN，启动代理后通过 GET /health 核对进程号，退出时回收子进程。设置 VLN_PROXY_URL 可指定其它代理地址，外部代理需要匹配的令牌。Rust 的专家规划、执行和独立复核均通过统一代理。取消 DA3 只关闭增强，单独环视不联网。

网页导航默认勾选 DA3 geometry。在统一代理模式下，随导航发出的 Astra 初始规划与执行、复核均可增强。网页单独 Plan only 只转发。实车需要独立标定，不能使用 room-v1。

模型和环境未纳入版本管理。新机器需准备 CUDA PyTorch、NumPy、OpenCV、safetensors 及 [Depth Anything 3](https://github.com/ByteDance-Seed/Depth-Anything-3) 源码 3d835ec 与依赖。将 [DA3-SMALL](https://huggingface.co/depth-anything/DA3-SMALL) 的 config.json 和 model.safetensors 放到 runs/geometry/da.json 和 da.safetensors，权重 SHA256 为 364492e38a3a06d221ac75da7f6621ada3f2361cd24fde11ba79091e9f40efcf。可在该环境设 PYTHONPATH 指向源码 src 后直接运行 python agent/da3_proxy.py。网页自动启动优先使用本机 runs/geometry/py 封装选择环境和模块路径，缺省时使用启动网页的 Python 环境。旧装饰器在缺少 torch.jit.script 时按原函数执行。辅助 ray 分支缺少的三个输出投影复用第零组参数，其余严格加载，仅取 depth。

## 第一段 · Rust 到电脑

POST http://127.0.0.1:8798/v1/chat/completions，Authorization 为 Bearer 加独立代理令牌。Content-Type 为 application/json，需要 Content-Length，最大 48 MiB。沿用完整非流式 Chat Completions 请求，包括历史、思考、输出预算及 JSON 格式。额外顶层字段如下。

```json
{"vln":{"version":1,"profile":"room-v1","image_id":2}}
```

Rust 对 Astra 和执行、复核请求均显式发送 `stream: false`。代理将旧请求中省略的 stream 补为 false，显式 true 或非布尔值在推理和转发前返回 400。Rust 从最新编号事件与相邻原图生成图号。代理逆序跳过纯文字纠错轮次，查找 user.content 中带 image_id 和 motion_record 的 JSON 文本（兼容旧版 board_frame_seq），要求图号匹配且下一项为内联 JPEG。图号仅在当前任务内有效。原图由 Rust 保证，增强模式禁用辅助线。车体图、标记副本、环视过程图和拼图均不参与深度计算。历史图不重复增强。

## 第二段 · 电脑到所选模型

移除顶层 vln，在选中的原图后插入一个 text 项，内容是 JSON 字符串。下面仅列一行示意，实际包含 upper、middle、lower、bottom 四行及英文 interpretation。其余内容按 JSON 语义保持，图像字节不变。

```json
{"image_id":2,"da3":{"status":"estimated","slices":[{"floor_band":"middle","left":"intrusion","right":"no_data"}]}}
```

- 使用 sim/camera.json，640×360，水平视场 90°。推理缩放到 518×294，再恢复原尺寸。以底部中央区域的地面深度比中位数定尺度。有效样本不足 9000 拒绝请求，相对中位绝对偏差超过 15% 时返回 unstable_floor_scale，省略切片。遮挡仍可能造成一致的错误尺度。
- 仅在代理内部计算各行直行投影半车宽，upper、middle、lower、bottom 依次对应图像高度的 60%、70%、80%、90%。取对应光轴深度前后 5 cm、离地 4–16 cm 的点，按光轴分左右。各侧横向绝对距离中位数减半车宽，以 cm 表示，少于 20 点为 null。代理将数值转换为定性标签，移除厘米、像素和切片行号。左右描述点的位置，同一障碍可跨中线。不得据此授权移动、转向或确认整车通过。
- room-v1 模拟车宽 22 cm。余量不大于零记为 intrusion，正余量不超过半车宽记为 close，超过半车宽至一车宽记为 nearby，更大记为 farther。缺测和非有限值记为 no_data。以上分档只描述直行外沿的相对距离，不能用作制动或放行阈值。
- no_data 和 unstable_floor_scale 均不说明是否有空间。模型可引用先前看清的地面、固定边界、重叠环视和中间运动，解释为何两侧轮迹与相关尾角仍在已知空地内。直行通过、无碰撞报告或正余量均不能单独证明转向空间。出现漂移、失配或场景变化时重新核对。缺测可记入 observation，在 turn_clearance 中写综合判断依据。若综合后仍不确定，保持停车分析或求助。
- 按 model 查找本机路由，使用该项 api_key 重建 Authorization。请求方不能指定上游地址。禁止重定向。成功响应原样返回，最大 4 MiB。代理不解析动作，Rust 继续验证 finish_reason、动作及任务状态。

## 故障与验证

认证失败 401，格式或标定错误 400，长度错误 413，推理异常 500，连接异常或重定向 502，两个请求槽已满 503。GPU 串行。上游 4xx 和 5xx 保留状态码，除 InferMesh 存储耗尽的固定重试标记外丢弃错误正文。代理连接超时 15 秒，DeepSeek 连接后无读取时限，其它模型读取超时 90 秒。Rust 端 Astra 总时限仍为 90 秒。代理不重试，Rust 按原规则对临时故障间隔 1、3 秒重试，最多三次。迟到响应不能恢复已取消任务。代理只记录图号、状态及处理时间，Rust 调用日志含 da3 布尔值。

运行 python3 -m unittest agent.test_da3_proxy 验证两段边界，无需 GPU 和密钥。网页联调可用 server(Depth(), token, forward=mock) 在测试进程注入本地上游，mock 接收增强后的字典，返回 HTTP 状态和完整响应字节。不得把可配置上游地址暴露给请求方。见 [网页复测](../RESULTS.md#da3-网页代理复测)。
