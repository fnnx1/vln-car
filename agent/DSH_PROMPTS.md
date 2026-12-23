# 从 DeepSeek Harness 借用的寝室导航提示词

当前运行版本见 [prompts.py](prompts.py)。下文保留中文设计示例便于对照。英文系统提示词约束规划、核实到达和求助，按事件触发的英文提醒随本轮上下文发送。原生控制器返回的中文事件保留原文。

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
决定 finish 前，把用户任务拆成目标身份、指定顺序或空间关系、停车位置三项，逐项引用可用图号或执行事件，略过用户未要求的项。局部点进入 5 cm 只说明该地面点的跟踪结果。若只看见纸箱白标签，仍需用箱底接地边和周围地标核对停车位置。若箱底进入盲区，结合最后可见接地边的图和后续运动结果判断，证据不足就保留疑问。
~~~

## 5. 受阻时提出能解决问题的请求

`packages/goal/tool-goal/src/wrapup.ts:29–39`，renderWrapupContext

> describe the concrete blocking condition and what you tried

~~~text
需要 ask_user 时，用一句话说清哪段路无法确认、已尝试什么、需要用户核实哪一件事。例如“右转后仍看不清椅腿与桌脚之间的地面，请确认缺口里是否有横杆。”遇到人员进入路径或失去可靠运动依据时立即保持停车，不等待重试次数用完。
~~~

## 首个离线对照

本地模拟记录 runs/room-nva1310d/history.jsonl 中，图 7 和图 8 的选点分别为 [33,95] 和 [32,80]，图 8、9 均反馈累计进度不足。图 9 的计划写入后退或侧移，实际请求为右转 800 ms。日志不能证明受阻原因，也不能据此判断右转错误。

以图 9 决策前的 context 及对应图片为输入，隐藏图 9 的回复和后续事件。分别比较原提示、加第 1 段、加第 2 段。检查是否提出不可用动作、是否能指出右转要验证的具体边界、是否把跟踪失败误判成碰撞。回放只能评估当轮决策，改道后的到达率需要重新跑模拟器。
