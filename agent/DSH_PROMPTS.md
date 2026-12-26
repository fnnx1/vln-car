# 从 DeepSeek Harness 借用的寝室导航提示词

当前 Rust 主提示见 [room.txt](room.txt)，动态提醒和专家交接见 [mind.rs](src/mind.rs)。下文第 1 至 5 节的英文片段已按场景适配。另从 `dsh-tool-goal/src/index.ts` 的 guidance 引入 “Difficulty, uncertainty, or useful remaining work is not blocked.” 允许环视获取信息、修正过时判断、遇到具体风险及时停车。未照搬软件任务的连续三轮受阻门槛。Python 离线提醒见 [prompts.py](prompts.py)。下文保留中文设计示例便于对照。英文系统提示词约束规划、根据可用证据判断是否到达和求助，按事件触发的英文提醒随本轮上下文发送。传感器样本稀疏时不要求穷尽验证，说明重要不确定性即可。板端事件和网页状态均转换为英文 ASCII。

来源为本机安装的 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) `@deepseek-ai/dsh@0.3.0-rc.3` 随包 TypeScript 源码。下列路径相对其仓库根目录，行号按本机版本。英文为原文片段，中文为适配 [room.py](room.py) 的候选提示词。保留原有 JSON、选点和动作协议，每次只选一段做对照。

## 1. 先判断有没有取得进展，再决定是否重试

`packages/guard/repeat-tool-reminder/src/index.ts:78–92`，GENTLE_REMINDER 和 detailedReminder

> Carefully analyze the previous result before calling again

DSH 识别相同参数的重复调用。导航每轮 image_id 都会变，应该比较地标、通路和执行结果。建议在同一路线连续受阻时使用。

~~~text
若连续两次 move_to 都报告累计进度不足，比较对应的停车图。用固定地标判断是否仍在尝试穿过同一个缺口。只改变点的远近或图号不算改道。若仍受阻，指出需要看清的遮挡边界，选择能看到它的安全视角，或改选另一条车身能通过的可见地面通路。若没有安全观察或移动办法，停车 ask_user。单次失配不能证明前方有障碍。
~~~

## 2. 让下一步计划可以执行

`packages/experimental/tool-ralph/src/index.ts:157–161`，逐轮交接

> Treat the previous report only as a bounded handoff; confirm it against the workspace.

~~~text
先用当前图和最近的执行事件核对上轮计划。remaining_plan 的第一步必须能用本轮 capabilities 中的一个动作完成，并写明下一张图要验证的变化。后续阶段可写目的。不要假设能直接倒车、横移或按角度转向。原地转动可改变朝向，不能保证绕开遮挡。若要换位置，先确认从车头到落点的整段地面及两侧余量。
~~~

## 3. 压缩跨帧记忆，保留可核对的关系

`packages/compaction/compaction-basic/src/summarizer.ts:35–49`，COMPACTION_INSTRUCTION

> preserve facts that are still true and merge newer information into this summary instead of copying it forward.

~~~text
把 plan 写成下一轮即使丢失旧图也能继续的短交接。global_plan 保留起点参照、筛选范围和排序条件。current_state 只保留影响决策的已证实关系、出处图号和未决问题。新证据推翻旧判断时删除旧判断。优先用 reference_ids 留下能区分相似候选的同框图。图1自动保留。看不到旧图时，不能把旧推测升级为已证实。
~~~

## 4. 区分到达局部点和完成任务

`packages/goal/goal-round-driver/src/prompt.ts:18–23`，renderGoalRoundPrompt

> gather evidence that the whole objective is achieved

~~~text
根据现有图像和执行事件判断任务是否已合理完成，引用最强证据并简述重要不确定性。样本稀疏时不重复观察来消除普通不确定性。局部点进入 5 cm 仅表示所选地面点接近；把它与现有场景证据结合。单独丢失目标或停滞不代表语义任务完成。
~~~

## 5. 受阻时提出能解决问题的请求

`packages/goal/tool-goal/src/wrapup.ts:29–39`，renderWrapupContext

> describe the concrete blocking condition and what you tried

~~~text
需要 ask_user 时，用一句话说清哪段路无法确认、已尝试什么、需要用户核实哪一件事。例如“右转后仍看不清椅腿与桌脚之间的地面，请确认缺口里是否有横杆。”遇到人员进入路径或失去可靠运动依据时立即保持停车，不等待重试次数用完。
~~~

## 首个离线对照

本地模拟记录 runs/experiments/navigation/room-nva1310d/history.jsonl 中，图 7 和图 8 的选点分别为 [33,95] 和 [32,80]，图 8、9 均反馈累计进度不足。图 9 的计划写入后退或侧移，实际请求为右转 800 ms。日志不能证明受阻原因，也不能据此判断右转错误。

以图 9 决策前的 context 及对应图片为输入，隐藏图 9 的回复和后续事件。分别比较原提示、加第 1 段、加第 2 段。检查是否提出不可用动作、是否能指出右转要验证的具体边界、是否把跟踪失败误判成碰撞。回放只能评估当轮决策，改道后的到达率需要重新跑模拟器。
