"""几个脚本共用的：路径、读写、请求、模型调用、虚拟时钟。只用标准库。"""

import json
import os
import random
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECORDS, OUT = HERE / "records", HERE / "out"  # 仓库里带的记录；自己跑出来的结果
APP_URL = os.environ.get("SIM_APP_URL", "http://127.0.0.1:18962").rstrip("/")
MODEL_URL = os.environ.get("SIM_MODEL_URL", "").rstrip("/")  # 兼容OpenAI格式的地址，写到/v1为止
CANDIDATE_MODEL = os.environ.get("SIM_CANDIDATE_MODEL", "qwen3.7-plus-2026-05-26")
JUDGE_MODEL = os.environ.get("SIM_JUDGE_MODEL", "qwen3.7-plus-2026-05-26")
EXTRA = json.loads(os.environ.get("SIM_MODEL_EXTRA", '{"enable_thinking": false}'))  # 别家接口不认这个参数时设成{}

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
used = {"calls": 0, "input_tokens": 0, "output_tokens": 0}  # 本进程自己调模型用掉的


class HttpFail(Exception):
    def __init__(self, status, body):
        super().__init__(f"{status}: {body[:300]}")
        self.status = status


def http(method, url, body=None, headers=None, timeout=90):
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with _opener.open(request, timeout=timeout) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as error:
        raise HttpFail(error.code, error.read().decode("utf-8", "replace")) from None


def chat(messages, *, model, temperature=0.7, seed=None, max_tokens=700, tries=3):
    """调模型，要求回JSON。"""
    if not MODEL_URL:
        raise SystemExit("要调模型，先设SIM_MODEL_URL和SIM_MODEL_KEY。")
    body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens,
            "response_format": {"type": "json_object"}, **EXTRA}
    last = None
    for attempt in range(tries):
        if seed is not None:
            body["seed"] = seed + attempt
        try:
            reply = http("POST", MODEL_URL + "/chat/completions", body, {"Authorization": "Bearer " + os.environ.get("SIM_MODEL_KEY", "")}, timeout=120)
            usage = reply.get("usage") or {}
            used["calls"] += 1
            used["input_tokens"] += usage.get("prompt_tokens", 0)
            used["output_tokens"] += usage.get("completion_tokens", 0)
            return json.loads(reply["choices"][0]["message"]["content"])
        except HttpFail as error:
            if error.status in (401, 402, 403):
                raise SystemExit(f"模型接口拒绝了请求，停下：{error}") from None
            last = error
        except (urllib.error.URLError, TimeoutError, ValueError) as error:
            last = error
        time.sleep(2)
    raise last


class Clock:
    """模拟候选人一瞬间就“说完”了，不拨时间，环节永远不会到点。这里往文件里写要往后拨多少秒，被测实例那边由vclock/读。"""

    def __init__(self):
        if not os.environ.get("SIM_CLOCK"):
            raise SystemExit("先设SIM_CLOCK，指向一个文件。启动砺知时也要设成同一个，见README。")
        self.path = Path(os.environ["SIM_CLOCK"])
        try:
            self.offset = float(self.path.read_text("ascii"))
        except (OSError, ValueError):
            self.offset = 0.0
        self.set(self.offset)

    def set(self, offset):
        self.offset = float(offset)
        self.path.write_text(f"{self.offset:.3f}", "ascii")

    def advance(self, seconds):
        self.set(self.offset + max(0.0, seconds))


def rng(*parts):
    return random.Random(":".join(str(p) for p in parts))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def load(path):
    return json.loads(Path(path).read_text("utf-8"))


def people():
    return {p["id"]: p for p in load(HERE / "people.json")["people"]}


def batch(name):
    """自己跑的结果优先，没有就用仓库里带的记录。"""
    for folder in (OUT / name, RECORDS / name):
        if folder.is_dir():
            return folder
    raise SystemExit(f"没有{name}这一批。仓库里带的有：{'、'.join(p.name for p in RECORDS.iterdir() if (p / 'judgments.json').exists())}")


_RESPONSE = ("answer", "followup_question", "next_action", "question_id", "next_question_id", "move_to", "control", "assisted", "engine", "model")
_DECISION = ("intent", "interaction", "explain", "help", "pace", "tempo", "tryout", "gate")


def slim(record):
    """一场只留算指标用得到的：每轮的问、答、动作、标记和用时。编号、追踪号、哈希这些都去掉。"""
    turns = []
    for t in record["turns"]:
        r = t.get("response")
        if r:
            decision, usage = r.get("decision") or {}, r.get("usage") or {}
            r = {**{k: r[k] for k in _RESPONSE if r.get(k) is not None}, "decision": {k: decision[k] for k in _DECISION if decision.get(k) is not None},
                 "usage": {k: usage[k] for k in ("mode", "model_calls", "input_tokens", "output_tokens") if usage.get(k) is not None}}
        turns.append({**{k: t.get(k) for k in ("n", "stage_id", "question", "question_id", "interviewer_said")},
                      "candidate": {k: t["candidate"].get(k) for k in ("say", "act", "topic", "level", "pause")},
                      **{k: t.get(k) for k in ("virtual_seconds", "elapsed_before", "latency_ms", "attempts")}, "response": r})
    review = record.get("review")
    if isinstance(review, dict):
        review = {"turns": [{k: e[k] for k in ("turn_id", "turn_ids", "grade", "note", "assisted", "amended_by") if e.get(k) is not None} for e in review.get("turns", [])],
                  "conclusion": review.get("conclusion")}
    closed = record["closed"]
    return {**{k: record.get(k) for k in ("person", "name", "seed", "stages", "finished_reason", "errors")}, "overall": record.get("overall") or people()[record["person"]]["overall"],
            "closed": {k: closed.get(k) for k in ("elapsed_seconds", "duration_minutes")},
            "assisted_turn_ids": record.get("assisted_turn_ids") or [t["turn_id"] for t in record.get("final_turns", ()) if t.get("assisted")],
            "review": review if isinstance(review, dict) else None, "turns": turns}
