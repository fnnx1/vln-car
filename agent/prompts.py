"""Stable system instructions and observation-triggered navigation reminders."""

import json
from pathlib import Path


def _prompt(name):
    prompt = Path(__file__).with_name(name + ".txt").read_text().strip()
    for key, text in json.loads(
        Path(__file__).with_name("sim_geometry.json").read_text()
    ).items():
        prompt = prompt.replace("{" + key + "}", text)
    return prompt


ROOM = _prompt("room")
REVIEW = _prompt("review")
ROUTE_RECALL = _prompt("recall")

SYNTHETIC = """You control a stopped simulated robot. Think briefly about the visible route before choosing an action, but do not expose chain-of-thought. Output only the requested JSON. Return one JSON object with observation, action and optional context_advice containing omit_images, omit_events and recall_images arrays of IDs for future context only. All model-generated text, including observation and ask_user.message, must be in English. Model notes are hypotheses. Images follow image_ids; the last one is current.
Approximate platform geometry is 22 cm wide by 26 cm long. The fixed front-center camera is about 16.6 cm above the floor and has an approximately 90-degree field of view. These are rough estimates. Keep the full body footprint and turning clearance inside visible free space.
"Insufficient cumulative progress" is ambiguous. It may indicate contact or a bad heading, requiring a different route, or wheel slip on a clear floor, where one short retry may work. Compare the latest image, selected point and visible clearance before deciding. Never repeat a route into an apparent obstruction.
Select exactly one action from capabilities:
- {"type":"move_to","image_id":N,"point":[x,y]} with current_image_id and integer coordinates from top left (0,0) to bottom right (1000,1000). Pick visible corridor floor only, never the box. x=250..750, y=600..950.
- {"type":"rotate","degrees":30} with +30 or -30, {"type":"observe"}, or {"type":"ask_user","message":"..."}.
- On insufficient texture retry a different floor point. Only when manual_move appears in capabilities, use it immediately, e.g. {"type":"manual_move","direction":"D","duration_ms":150}. W forward, S backward, A left, D right. Respect max_duration_ms.
- In this simulation only, use {"type":"finish"} as soon as the target box spans at least 40% of image width and finish is available."""

NO_PROGRESS = "Insufficient cumulative progress"
WAYPOINT = "Within 5 cm of the selected floor point"

_EVENTS = {
    "任务开始": "Task started",
    "重新观察": "Observation refresh",
    "任务已结束": "Task finished",
    "模拟关闭": "Simulator closed",
    "已保存 24 张，请先下载并清空": "24 views saved; download and clear them first",
    "请等待新画面": "Wait for a fresh frame",
    "等待画面": "Waiting for a frame",
    "画面过期": "Frame expired",
    "画面过期，请重新选择": "Frame expired; select again",
    "请求无效": "Invalid request",
    "已选择左转": "Left turn selected",
    "已选择右转": "Right turn selected",
    "旋转授权或画面超时": "Turn authorization or frame timed out",
    "等待停稳": "Waiting for the robot to settle",
    "直行结束，等待停稳": "Straight segment ended; waiting for the robot to settle",
    "转向制动，等待停稳": "Braking from a turn; waiting for the robot to settle",
    "直行提前制动": "Braking early during straight motion",
    "跳过慢帧，等待新帧": "Skipping a slow frame; waiting for a new frame",
    "按住后先向左转，再直行": "Turn left first, then move straight",
    "按住后先向右转，再直行": "Turn right first, then move straight",
    "左转中": "Turning left",
    "右转中": "Turning right",
    "左转对准": "Aligning left",
    "右转对准": "Aligning right",
    "分段直行 w · 减速": "Straight segment w; slowing down",
    "分段直行 w": "Straight segment w",
    "等待车身停稳": "Waiting for the robot to settle",
    "请等待停车后的新画面": "Wait for a fresh frame after stopping",
    "超时，已取消": "Timed out and cancelled",
    "末段越过目标，请重新选点": "Final alignment overshot; select another point",
    "末段越过目标": "Final alignment overshot",
    "横移结束，等待停稳": "Lateral adjustment ended; waiting for the robot to settle",
    "起点横移": "Initial lateral adjustment",
    "终点横移": "Final lateral adjustment",
    "分段直行": "Straight segment",
    "退出": "Service stopped",
    "累计进度不足": "Insufficient cumulative progress",
    "已进入车头前缘 5 cm 范围": "Within 5 cm of the selected floor point",
    "旋转结束，转角待确认": "Rotation ended; heading change must be verified",
    "单步超时": "Step timeout",
    "超过局部导航范围": "Exceeded local navigation range",
    "未确认停稳": "Stable stop was not confirmed",
    "转向越过目标，请重新选点": "Turn passed the target; select a new point",
    "横向偏差过大，请重新选点": "Lateral deviation is too large; select a new point",
    "横移待标定，请重新点选正前方": "Lateral motion is uncalibrated; select a point straight ahead",
    "方向相反": "Motion direction was opposite to the target",
    "已取消": "Cancelled",
    "目标或跟踪已失效": "Target or tracking became invalid",
    "按住授权已超时": "Hold authorization timed out",
    "控制链路超时": "Control link timed out",
    "先停车并等待半秒": "Stop and wait for half a second",
    "方向无效": "Invalid direction",
    "目标未选定": "No target selected",
    "目标无效": "Invalid target",
    "跟踪中": "Tracking",
    "重匹配失败": "Re-matching failed",
    "已恢复跟踪": "Tracking recovered",
    "等待新帧": "Waiting for a new frame",
    "授权或画面超时": "Authorization or frame timed out",
    "控制进程停止或跟踪更新超时": "Control process stopped or tracking update timed out",
    "目标已失效": "Target became invalid",
    "电机通信异常": "Motor communication error",
    "视觉硬件异常": "Vision hardware error",
    "地面纹理不足": "Insufficient ground texture",
    "跟踪丢失": "Tracking lost",
    "跟踪点过于集中": "Tracking points are too concentrated",
    "实车待命 · 点选前方地面": "Real-car idle; select a floor point ahead",
    "局部": "Local search",
    "扩区": "Expanded search",
}


def model_event(event):
    """Convert board/display events to English before they enter model context."""
    if not isinstance(event, str):
        return "Unrecognized board event"
    if event in _EVENTS:
        return _EVENTS[event]
    if event.startswith("暂停重匹配 "):
        return "Re-matching paused " + event.removeprefix("暂停重匹配 ")
    if event.startswith("异常停车 · "):
        return "Emergency stop: " + event.removeprefix("异常停车 · ")
    if event.startswith("中止 · "):
        return "Aborted: " + event.removeprefix("中止 · ")
    if event.startswith("累计进度不足 · "):
        return "Insufficient cumulative progress " + event.removeprefix(
            "累计进度不足 · "
        )
    if event.startswith("方向相反 · "):
        return "Motion opposite to target " + event.removeprefix("方向相反 · ")
    if event.startswith("重匹配失败 · "):
        return "Re-matching failed: " + event.removeprefix("重匹配失败 · ")
    if event.isascii():
        return event
    return "Unrecognized board event; inspect the latest image and motion state"


def reminders(progress, event):
    notes = []
    if progress["consecutive_refreshes"] >= 2:
        notes.append(
            "Repeated refreshes cannot reveal a static blind spot. Identify what could "
            "change while waiting, or choose a safe new viewpoint or ask for help."
        )
    if progress["stalled_moves"] == 1 and model_event(event).startswith(NO_PROGRESS):
        notes.append(
            "Possible stall. Check partial movement and clearance. If localized, prefer a short clear alternative. Retry the same path only once for plausible slip with verified clearance."
        )
    if progress["stalled_moves"] >= 2:
        notes.append(
            "Compare the stalled approaches using fixed landmarks. If they targeted the same "
            "gap, changing coordinates alone is not a new route. Inspect a specific occlusion "
            "or find another clear approach. A stall does not prove collision."
        )
    if progress["consecutive_rotations"] >= 3 or progress["possible_view_revisit"]:
        notes.append(
            "Possible search loop. Carefully analyze the previous result before turning again. Similar views do not prove a pose or a full turn. "
            "Compare landmarks and stop repeating uninformative turns. Prefer a safe viewpoint "
            "change if available, or name the new evidence another turn would reveal."
        )
    if model_event(event) == WAYPOINT:
        notes.append("Local waypoint only. Check the active task stage separately.")
    return notes
