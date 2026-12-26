"""冒充模型服务，只给run_in_workswarm.py用。

默认全部由离线替身回答，不联网。给了REAL_BASE和REAL_KEY，就把组长开头结尾、三个角色、扮演的候选人和候选人回答的整理转给真实模型，
只有组长中途的进度播报仍由替身回一句，因为那几次最费钱，又不影响面试内容。每个请求都整份存下来，方便查谁收到了什么。
真实模型一说费用到上限（402），或者组长一直不发起编排，这个进程就停下，不再转发。
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import substitute

BASE, KEY, MODEL = os.environ.get("REAL_BASE"), os.environ.get("REAL_KEY"), os.environ.get("REAL_MODEL")
REAL = os.environ.get("REAL_WHO", "leader,interviewer,checker,reviewer,actor,person,sort").split(",")  # 哪些人的请求转给真实模型
STARTS = 6  # 组长请求了这么多次还没有发起编排，就不再转发：每次约4万token，它会越找越贵
ROUNDS = 12  # 成员正常4到6条消息就交活。来回到这么多条还没交，多半是在乱用别的工具，这一次就不再转发，按没有交活处理
HANDOFF = int(os.environ.get("REAL_HANDOFF", 10**9))  # 真实模型的输入累计不到这么多token，组长最后转交报告才用真实模型
LOCK, count = threading.Lock(), {"call": 0, "tokens": 0, "start": 0}
OPENINGS = {"你是技术面试官": "interviewer", "你是核对员": "checker", "你是复盘员": "reviewer"}


def text_of(message):
    content = message.get("content")
    return content if isinstance(content, str) else "".join(p.get("text", "") for p in content or [] if isinstance(p, dict))


def look(body):
    """这次请求是谁发的，他收到的话是什么。"""
    tools = [t["function"]["name"] for t in body.get("tools") or []]
    said = "\n".join(text_of(m) for m in body["messages"] if m["role"] == "user")
    if "build_team" in tools:
        # 组长发起之前可能读过脚本，里面也有报告的标题，所以只看发起之后的内容。
        calls = [i for i, m in enumerate(body["messages"]) if any(c["function"]["name"] == "swarmflow" for c in m.get("tool_calls") or [])]
        after = "\n".join(text_of(m) for m in body["messages"][calls[-1] + 1:]) if calls else ""
        return "leader", after, "start" if not calls else "end" if "# 这场面试的报告" in after else "wait"
    for opening, role in OPENINGS.items():
        if opening in said:
            return role, said, ""
    if not tools and text_of(body["messages"][0]).startswith("你在扮演"):
        return "actor", said, ""
    if "The person replied:" in said:
        return "person", said, ""
    return "sort" if tools == ["structured_output"] else "other", said, ""


def goes_real(who, stage):
    """这次请求要不要转给真实模型。"""
    return who in REAL and (who != "leader" or stage == "start" or (stage == "end" and count["tokens"] < HANDOFF))


def used(data):
    """从回复里找用量，流式的在最后一段。"""
    found = re.findall(rb'"(prompt_tokens|completion_tokens)"\s*:\s*(\d+)', data)
    return {name.decode(): int(number) for name, number in found}


def answer(who, said, stage):
    if who in OPENINGS.values():
        return ("structured_output", substitute.reply(who, said)), ""
    if who == "sort":
        return ("structured_output", {"intent": "continue", "edit_instructions": None}), ""
    if who == "person":
        return ("structured_output", {"said": said.rsplit("The person replied:", 1)[1].split("Render their reply")[0].strip()}), ""
    if stage == "start":
        return ("swarmflow", {"script_path": os.environ["SCRIPT"], "args": os.environ["ARGS"]}), ""
    if stage == "end":
        found = re.search(r"# 这场面试的报告.*", said, re.S)
        return None, "面完了，报告在上面的运行结果里。" if found else "面完了。"
    return None, "正在进行。"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, kind, data):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        who, said, stage = look(body)
        with LOCK:
            count["call"] += 1
            real = bool(KEY) and goes_real(who, stage)
            count["start"] += real and stage == "start"
            if count["start"] > STARTS:
                print("组长请求了" + str(STARTS) + "次还没有发起编排，停下", flush=True)
                os._exit(3)
            SAVED.write(json.dumps({"who": who, "stage": stage, "real": real, "body": body}, ensure_ascii=False) + "\n")
            SAVED.flush()
            number = count["call"]
        if real and who in OPENINGS.values() and len(body["messages"]) > ROUNDS:
            print("没有转发", who, "一直没有交活", flush=True)
            with LOCK, open(os.environ["REQUESTS"] + ".used", "a", encoding="utf-8") as file:
                file.write(json.dumps({"who": who, "status": 400, "seconds": 0}) + "\n")
            return self.reply(400, "application/json", json.dumps({"error": {"message": "这个成员来回太多次，没有转发"}}, ensure_ascii=False).encode())
        if real:
            body.update(model=MODEL, max_tokens=min(body.get("max_tokens") or 2500, 2500), enable_thinking=False)
            if body.get("stream"):
                body["stream_options"] = {"include_usage": True}
            began = time.time()
            request = urllib.request.Request(BASE + "/chat/completions", json.dumps(body, ensure_ascii=False).encode(),
                                             {"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
            try:
                got = urllib.request.urlopen(request, timeout=170)
            except urllib.error.HTTPError as error:
                got = error
            data = got.read()
            print("真实模型", who, stage, got.status, data[:200] if got.status != 200 else "", flush=True)
            with LOCK, open(os.environ["REQUESTS"] + ".used", "a", encoding="utf-8") as file:
                count["tokens"] += used(data).get("prompt_tokens", 0)
                file.write(json.dumps({"who": who, "status": got.status, "seconds": round(time.time() - began, 1), **used(data)}) + "\n")
            self.reply(got.status, got.headers.get("Content-Type", "application/json"), data)
            if got.status == 402:
                print("费用到上限，停下", flush=True)
                os._exit(3)
            return None
        call, text = answer(who, said, stage)
        print("替身", who, stage, flush=True)
        message = {"role": "assistant", "content": text}
        if call:
            message["tool_calls"] = [{"index": 0, "id": f"call_{number}", "type": "function",
                                      "function": {"name": call[0], "arguments": json.dumps(call[1], ensure_ascii=False)}}]
        done, base = "tool_calls" if call else "stop", {"id": f"s{number}", "created": 1, "model": body["model"]}
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        if not body.get("stream"):
            whole = {**base, "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": done}], "usage": usage}
            return self.reply(200, "application/json", json.dumps(whole, ensure_ascii=False).encode())
        parts = [{**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": end}],
                  "usage": usage if end else None} for delta, end in ((message, None), ({}, done))]
        self.reply(200, "text/event-stream", "".join("data: " + json.dumps(p, ensure_ascii=False) + "\n\n" for p in parts).encode() + b"data: [DONE]\n\n")


if __name__ == "__main__":
    open(os.environ["REQUESTS"] + ".used", "w").close()
    SAVED = open(os.environ["REQUESTS"], "w", encoding="utf-8")
    ThreadingHTTPServer(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
