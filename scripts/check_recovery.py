"""往运行中的实例写一套数据，重启、杀进程或从备份恢复之后再核对一遍。只用标准库。

    python scripts/check_recovery.py seed   http://127.0.0.1:18962 state.json
    python scripts/check_recovery.py verify http://127.0.0.1:18962 state.json

seed注册两个账号并同时写入档案、面试、复盘、脑内代码、错位清单和对质台，再撤回一份材料。
verify核对内容原样还在、撤回的没有回来、两个账号互不可见。只对一次性的测试实例使用。
"""

import json
import sys
import threading
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

OPEN = build_opener(ProxyHandler({}))


class Client:
    def __init__(self, base, token=""):
        self.base, self.token = base.rstrip("/") + "/api/", token

    def call(self, method, path, body=None, raw=None, kind="application/json"):
        headers = {"Authorization": "Bearer " + self.token} if self.token else {}
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        if data is not None:
            headers["Content-Type"] = kind
        try:
            with OPEN.open(Request(self.base + path, data, headers, method=method), timeout=90) as reply:
                text = reply.read()
                return reply.status, json.loads(text) if text else None
        except HTTPError as error:
            return error.code, error.read().decode("utf-8", "replace")

    def ok(self, method, path, body=None, **extra):
        status, value = self.call(method, path, body, **extra)
        if status >= 300:
            raise SystemExit(f"{method} {path} -> {status} {str(value)[:400]}")
        return value

    def upload(self, mission, name, text):
        edge = uuid.uuid4().hex
        raw = (f"--{edge}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
               f"Content-Type: text/plain\r\n\r\n{text}\r\n--{edge}--\r\n").encode()
        path = f"preparation/{mission}/materials?category=project&request_id={uuid.uuid4().hex}"
        return self.ok("POST", path, raw=raw, kind="multipart/form-data; boundary=" + edge)


def seed_one(base, mark):
    client = Client(base)
    user, password = "recovery-" + mark, uuid.uuid4().hex
    client.token = client.ok("POST", "auth/register", {"username": user, "password": password})["access_token"]
    mission = client.ok("POST", "proofpilot/missions", {"title": "技术面" + mark, "role": "后端开发"})["id"]
    gone = f"撤回标记{mark}：我单独设计了订单补偿任务的重试上限。"
    client.upload(mission, "gone.txt", gone)
    record = next(r for r in client.ok("GET", f"preparation/{mission}")["materials"] if r["name"] == "gone.txt")
    client.ok("POST", f"proofpilot/missions/{mission}/commands",
              {"request_id": uuid.uuid4().hex, "action": "delete_record", "payload": {"record_id": record["id"]}})

    profile = {"role": "后端开发", "company": "保留公司" + mark, "jd": "异步任务处理"}
    project = {"name": "保留项目" + mark, "contribution": "只负责订单去重，解决重复投递" + mark}
    dossier = client.ok("PUT", f"studio/dossiers/{mission}", {**profile, "projects": [project]})["id"]

    url = f"studio/interview-session/{mission}"
    session = client.ok("POST", url, {
        "operation": "start", "duration_minutes": 45, "expected_revision": 0,
        "plan": {"profile": {**profile, "track": "rounds"}, "dossier_id": dossier, "minutes": 45, "stages": [{"id": "intro", "minutes": 45}]},
    })
    revision = session["revision"]
    for answer in ("我只做订单去重，用业务号加唯一索引挡住重复投递。" + mark, "唯一索引冲突时读回原订单，不再发第二次通知。"):
        revision = client.ok("POST", url + "/answer", {"session_id": session["session_id"], "expected_revision": revision, "answer": answer})["session_revision"]
    client.ok("POST", url, {"operation": "finish", "expected_revision": revision})
    client.ok("GET", f"studio/report/{mission}")

    # 客户端不知道哪个选项是对的。换示例、换猜法，直到问出一处错位，错位清单里才有东西
    for sample, pick in ((s, p) for s in client.ok("GET", "mind/samples")["items"] for p in (0, -1, 1)):
        mind = client.ok("POST", "mind/sessions", {"request_id": uuid.uuid4().hex, "entry": sample["entry"], "sample": sample["name"]})
        while mind["state"] == "asking":
            question = mind["question"]
            mind = client.ok("POST", f"mind/sessions/{mind['id']}/answers",
                             {"number": mind["answered"] + 1, "scenario": question["scenario"], "choice": question["options"][pick]["id"]})
        if mind["verdict"]["kind"] == "gap":
            mind = client.ok("POST", f"mind/sessions/{mind['id']}/resolve", {"choice": "memory"})
            break
    else:
        raise SystemExit("换遍内置示例也没有记下错位")
    board = client.ok("POST", "duel/boards", {"sample": sample["name"], "entry": sample["entry"]})
    guest = Client(base).ok("POST", "auth/demo")["access_token"]
    return {"guest": guest, "user": user, "password": password, "mission": mission, "mind": mind["id"], "board": board["id"], "mark": mark}


def snapshot(base, account):
    client = Client(base)
    client.token = client.ok("POST", "auth/login", {"username": account["user"], "password": account["password"]})["access_token"]
    mission = account["mission"]
    state = client.ok("GET", f"studio/state/{mission}")
    report = client.ok("GET", f"studio/report/{mission}")
    return {
        "dossiers": client.ok("GET", "studio/dossiers")["items"],
        "materials": client.ok("GET", f"preparation/{mission}")["materials"],
        "turns": state["counterfactual_turns"],
        "review": report["interview_review"],
        "mind": client.ok("GET", f"mind/sessions/{account['mind']}"),
        "gaps": client.ok("GET", "gaps"),
        "board": client.ok("GET", f"duel/boards/{account['board']}"),
    }, client


def check(base, state):
    problems = []
    for account, other in zip(state["accounts"], reversed(state["accounts"]), strict=True):
        now, client = snapshot(base, account)
        label = account["mark"]
        for key, before in state["snapshots"][label].items():
            if now[key] != before:
                problems.append(f"账号{label}的{key}和写入时不一样")
        text = json.dumps(now, ensure_ascii=False)
        if "撤回标记" in text or "gone.txt" in json.dumps(now["materials"]):
            problems.append(f"账号{label}撤回过的材料又出现了")
        if "保留项目" + other["mark"] in text or other["mission"] in text:
            problems.append(f"账号{label}能看到账号{other['mark']}的内容")
        # 体验身份没有密码，重启后旧凭证失效等于记录丢失
        status, _ = Client(base, account["guest"]).call("GET", "auth/me")
        if status != 200:
            problems.append(f"账号{label}写入时开的体验身份，现在返回{status}")
        for path in (f"studio/state/{other['mission']}", f"studio/report/{other['mission']}", f"preparation/{other['mission']}",
                     f"mind/sessions/{other['mind']}", f"duel/boards/{other['board']}"):
            status, _ = client.call("GET", path)
            if status not in (403, 404):
                problems.append(f"账号{label}读账号{other['mark']}的{path.split('/')[0]}返回了{status}")
        counts = {k: len(v) if isinstance(v, list) else len(v.get("items", v.get("turns", []))) for k, v in now.items() if k in ("dossiers", "turns", "review", "gaps")}
        print(f"账号{label}：{counts}")
    return problems


def main():
    command, base, path = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    if command == "seed":
        results, errors = {}, []

        def run(mark):
            try:
                results[mark] = seed_one(base, mark)
            except BaseException as error:  # 线程里的SystemExit不会传到主线程
                errors.append(f"{mark}: {error!r}")

        marks = [uuid.uuid4().hex[:8], uuid.uuid4().hex[:8]]
        threads = [threading.Thread(target=run, args=(m,)) for m in marks]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if errors:
            raise SystemExit("\n".join(errors))
        state = {"accounts": [results[m] for m in marks]}
        state["snapshots"] = {a["mark"]: snapshot(base, a)[0] for a in state["accounts"]}
        path.write_text(json.dumps(state, ensure_ascii=False), "utf-8")
    else:
        state = json.loads(path.read_text("utf-8"))
    problems = check(base, state)
    for line in problems:
        print("不通过：" + line)
    print("通过" if not problems else f"共{len(problems)}处不通过")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
