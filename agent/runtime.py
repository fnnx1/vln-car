"""Desktop-only navigation loop. No hardware or board transport."""
import argparse
import time
from agent.metrics import summarize
import base64
import getpass
import json
import os
import tempfile
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw

PROMPT = """你控制模拟小车。每轮已停车，只返回一个 JSON 对象。
图片按 image_ids 顺序，最后是当前图。坐标左上(0,0)右下(1000,1000)。
只点当前画面通道内可见地面，x=250..750，y=600..950，不点箱体。
每次仅选 capabilities 中一个动作，action 格式如下：
{"type":"move_to","image_id":1,"point":[500,750]} 或
{"type":"rotate","degrees":30} (仅±30) 或 {"type":"observe"} 或
{"type":"manual_move","direction":"D","duration_ms":150} 或
{"type":"ask_user","message":"问题"} 或 {"type":"finish"}。
capabilities 缺少 manual_move 时绝对禁止微动，纹理不足时更换点位重试 move_to，连续失败3次后才会授权。获得授权立即微动，W前S后A左D右。模拟到达标准为箱体宽度达到画面宽度的40%，达到立即 finish。
输出示例 {"observation":"描述","action":{"type":"observe"},
"context_advice":{"omit_images":[],"omit_events":[],"recall_images":[]}}。
裁剪只影响后续上下文。模型描述是推测，不可改写事实。"""

def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False)

def text_part(obj):
    return {"type": "text", "text": encode(obj)}


def image_part(path):
    data = base64.b64encode(path.read_bytes()).decode()
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + data}}


def timeline(ctx, images):
    """Keep the task and unchanged event/image pairs byte-stable across turns."""
    frames = dict(zip(ctx["image_ids"], images, strict=True))
    events = {e["image_id"]: e for e in ctx["history"]}
    parts = [text_part({"task": ctx["task"]})]
    for number in sorted(events.keys() | frames.keys()):
        # An event and its image can be omitted independently.
        parts.append(text_part(events.get(number, {"image_id": number})))
        if number in frames:
            parts.append(image_part(frames[number]))
    parts.append(text_part({k: v for k, v in ctx.items() if k not in ("task", "history")}))
    return parts


def cloud(key, ctx, images, layout=timeline, system=PROMPT):
    content = layout(ctx, images)
    body = dict(model="deepseek-flash", thinking={"type":"disabled"},
                response_format={"type":"json_object"}, max_tokens=512,
                messages=[dict(role="system", content=system), dict(role="user", content=content)])
    req = urllib.request.Request("https://api.deepseek.com/chat/completions",
        encode(body).encode(), {"Authorization":"Bearer " + key, "Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.load(resp)

def capabilities(event, streak, attempts):
    caps = dict(observe=True, ask_user=True)
    if event in ("HARDWARE_ERROR", "PATH_BLOCKED"):
        return caps
    caps.update(move_to=True, rotate=True, finish=True)
    if event == "INSUFFICIENT_TEXTURE" and streak >= 3 and attempts < 3:
        caps["manual_move"] = dict(directions=list("WASD"), max_duration_ms=300,
                                   attempts_left=3-attempts)
    return caps

def validate(reply, ctx, *, percent=False):
    if not isinstance(reply, dict) or not isinstance(reply.get("action"), dict):
        raise ValueError("缺少动作")
    a = reply["action"]
    k = a.get("type")
    cap = ctx["capabilities"]
    if not isinstance(k, str) or k not in cap:
        raise ValueError("未授权动作")
    field = "point_pct" if percent else "point"
    fields = {"move_to":{"image_id",field}, "rotate":{"degrees"},
              "rotate_left":{"duration_ms"}, "rotate_right":{"duration_ms"},
              "manual_move":{"direction","duration_ms"}, "ask_user":{"message"}}
    valid = set(a) == fields.get(k, set()) | {"type"}
    if valid and k == "move_to":
        p = a[field]
        types = (int, float) if percent else (int,)
        scale = 1 if percent else 10
        valid = (type(a["image_id"]) is int and a["image_id"] == ctx["current_image_id"]
                 and isinstance(p,list) and len(p)==2 and all(type(v) in types for v in p)
                 and 25*scale<=p[0]<=75*scale and 60*scale<=p[1]<=95*scale)
    elif valid and k == "manual_move":
        valid = (a["direction"] in cap[k]["directions"] and type(a["duration_ms"]) is int
                 and 0<a["duration_ms"]<=cap[k]["max_duration_ms"])
    elif valid and k in ("rotate_left", "rotate_right"):
        valid = (type(a["duration_ms"]) is int
                 and cap[k]["min_ms"] <= a["duration_ms"] <= cap[k]["max_ms"])
    elif valid and k == "rotate":
        valid = type(a["degrees"]) is int and abs(a["degrees"]) == 30
    elif valid and k == "ask_user":
        valid = isinstance(a["message"],str) and bool(a["message"].strip())
    if not valid:
        raise ValueError("动作参数或图片编号错误")
    return a

class Simulation:
    def __init__(self, weak):
        self.weak, self.steps, self.offset = weak, 0, 0

    def capture(self, path):
        im = Image.new("RGB",(640,480),"#d6dce3")
        draw = ImageDraw.Draw(im)
        draw.rectangle((0,160,639,479),fill="#99948e")
        if not self.weak:
            for y in range(180,480,45):
                draw.line((0,y,639,y),fill="#696560")
        x = 320 + self.offset
        w = 50 + 45*self.steps
        draw.rectangle((x-w,140,x+w,140+w),fill="#b78146",outline="black")
        draw.rectangle((x-w//2,150,x+w//2,150+w//3),fill="white")
        im.save(path)

    def execute(self,a):
        k = a["type"]
        if k == "move_to":
            if self.weak:
                return "INSUFFICIENT_TEXTURE"
            self.steps += 1
            return "WAYPOINT_REACHED"
        if k == "manual_move":
            self.weak = False
            return "JOG_COMPLETED"
        if k == "rotate":
            self.offset -= a["degrees"]*4
            return "ROTATION_COMPLETED"
        return "OBSERVED"

def scripted(ctx, images):
    i = ctx["current_image_id"]
    action = dict(type="move_to",image_id=i,point=[500,750])
    if "manual_move" in ctx["capabilities"]:
        action = dict(type="manual_move",direction="D",duration_ms=150)
    elif sum(e["event"]=="WAYPOINT_REACHED" for e in ctx["history"]) >= 2:
        action = dict(type="finish")
    return encode(dict(action=action,observation="模拟通道",
        context_advice=dict(omit_images=[i-1],omit_events=[i-1] if i<=4 else [],recall_images=[1] if i==4 else [])))

def run(root, decide, weak=True, limit=10):
    root.mkdir(parents=True,exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=root))
    print(folder)
    def log(kind, **data):
        with (folder/"history.jsonl").open("a",encoding="utf8") as f:
            print(encode(dict(kind=kind,**data)), file=f)
    calls = []

    def record(kind, usage=None, **data):
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        call = dict(usage=usage if isinstance(usage, dict) else None,
                    elapsed_ms=elapsed, images=len(ids))
        calls.append(call)
        log(kind, **data, usage=call["usage"], metrics=summarize([call]))
        total = summarize(calls)
        (folder/"usage.json").write_text(encode(total) + "\n", encoding="utf8")
        if usage:
            print("累计", encode(total))

    sim = Simulation(weak)
    events, hidden, omitted = [], set(), set()
    event, streak, attempts, previous = "TASK_STARTED", 0, 0, None
    log("start", system=PROMPT, weak=weak)
    def image(i):
        return folder/f"{i:04}.png"
    for i in range(1,limit+2):
        sim.capture(image(i))
        fact = dict(event_id=i,image_id=i,event=event,previous_action=previous)
        events.append(fact)
        log("event", **fact)
        if i > limit:
            break
        ids = sorted(set(range(1,i+1))-hidden)
        ctx = dict(task="走到白色标签纸箱前", motion_state="STOPPED",
            event=event,current_image_id=i,image_ids=ids,consecutive_failures=streak,
            capabilities=capabilities(event,streak,attempts),
            history=[e for e in events if e["event_id"] not in omitted])
        print(i,event,flush=True)
        for retry in range(2):
            log("request", context=ctx)
            started = time.perf_counter()
            usage = None
            try:
                result = decide(ctx,[image(j) for j in ids])
                if isinstance(result, dict):
                    usage = result.get("usage")
                    raw = result["choices"][0]["message"]["content"]
                else:
                    raw = result
            except (OSError,ValueError,KeyError,IndexError,TypeError) as err:
                record("error",usage,error=type(err).__name__,code=getattr(err,"code",None))
                print(type(err).__name__,getattr(err,"code",None),getattr(err,"reason",""))
                return "API_ERROR"
            record("response",usage,content=raw)
            try:
                reply = json.loads(raw)
                action = validate(reply,ctx)
                break
            except (ValueError,TypeError) as err:
                ctx["validation_error"] = f"{err}，本次只允许 {list(ctx['capabilities'])}，请重新选择"
                log("rejected",reason=str(err))
        else:
            log("stop",reason="INVALID_RESPONSE")
            return "INVALID_RESPONSE"
        advice = reply.get("context_advice")
        if isinstance(advice,dict):
            def selected(key):
                values = advice.get(key)
                return {v for v in values if type(v) is int and 0<v<i} if isinstance(values,list) else set()
            hidden.update(selected("omit_images"))
            hidden.difference_update(selected("recall_images"))
            omitted.update(selected("omit_events"))
        k = action["type"]
        log("accepted",action_id=i,action=action)
        print(action)
        if k in ("finish","ask_user"):
            log("stop",reason=k)
            return k
        previous = dict(action_id=i,action=action,model_note=str(reply.get("observation",""))[:500])
        event = sim.execute(action)
        if event != "OBSERVED":
            streak = streak+1 if event=="INSUFFICIENT_TEXTURE" else 0
        attempts += k=="manual_move"
    log("stop",reason="LIMIT")
    return "LIMIT"

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cloud",action="store_true")
    parser.add_argument("--clear",action="store_true")
    args = parser.parse_args()
    decide = scripted
    if args.cloud:
        key = os.getenv("DEEPSEEK_API_KEY") or getpass.getpass("DeepSeek API key: ")
        decide = lambda ctx, images: cloud(key,ctx,images)
    print(run(Path("runs"),decide,weak=not args.clear))
