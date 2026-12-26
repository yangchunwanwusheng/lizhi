"""一条命令在真的WorkSwarm里跑一场：起一个隔离的实例，装上技能，面完，存下记录，再关掉。

用法：
  python run_in_workswarm.py --data D:/t/ws --out 记录
      角色和候选人都用离线替身，不联网，不花钱。--data请写一个短的、专用的空目录。
  另加 --base 模型地址 --model 模型名 --key-env 存密钥的环境变量名
      三个角色用真实模型。候选人也由模型扮，照--person里写的事实回答，不写就用example_person.txt。
      组长最后转交报告是最费的一次。加--handoff-under 370000，累计输入超过37万token时就改由替身转交。
"""
import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

import websockets

import substitute
from audit import at_rest, audit

HERE = Path(__file__).resolve().parent
BIN = Path(sys.executable).parent
END = ".exe" if os.name == "nt" else ""
parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--data", required=True, type=Path)
parser.add_argument("--out", required=True, type=Path)
parser.add_argument("--args", type=Path, default=HERE / "example.json")
parser.add_argument("--person", type=Path, default=HERE / "example_person.txt", help="候选人知道的事实，一段文字，以“你在扮演”开头")
parser.add_argument("--base")
parser.add_argument("--model", default="substitute")
parser.add_argument("--key-env")
parser.add_argument("--real", default="leader,interviewer,checker,reviewer,actor,person,sort", help="哪些人用真实模型，其余用替身。person是WorkSwarm对回答的转写，sort是它判断要不要改流程")
parser.add_argument("--handoff-under", type=int, default=10**9, help="真实模型的输入累计不到这么多token，最后转交报告才用真实模型，填0就不用")
parser.add_argument("--port", default="18793")
parser.add_argument("--limit", type=float, default=600, help="开始之后最多等多少秒")
opt = parser.parse_args()
DATA, OUT = opt.data.resolve(), opt.out.resolve()
KEY = os.environ.pop(opt.key_env, "") if opt.key_env else ""
SKILLS = DATA / "d/agent/workspace/skills"
SCRIPT = SKILLS / "mock-interview-swarm/scripts/workflow.py"
CASE = json.loads(opt.args.read_text("utf-8"))
env = {
    **{k: v for k, v in os.environ.items() if not k.upper().endswith("_PORT")},
    "JIUWENSWARM_DATA_DIR": str(DATA / "d"), "JIUWENSWARM_HOME": str(DATA / "h"), "HOME": str(DATA / "h"), "USERPROFILE": str(DATA / "h"),
    "PYTHONUTF8": "1", "PYTHON_DOTENV_DISABLED": "1", "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost",
    "MODEL_PROVIDER": "OpenAI", "MODEL_NAME": opt.model, "API_BASE": f"http://127.0.0.1:{opt.port}/v1", "API_KEY": "none",
}
started, talk, told = [], [], []


def start(name, command, extra):
    job = subprocess.Popen(command, env={**env, **extra}, stdout=open(OUT / f"{name}.log", "wb"), stderr=subprocess.STDOUT, start_new_session=True)
    started.append(job)


def stop():
    for job in started:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(job.pid), "/T", "/F"], capture_output=True)
        else:
            os.killpg(job.pid, 15)


def prepare():
    OUT.mkdir(parents=True, exist_ok=True)
    (DATA / "h").mkdir(parents=True, exist_ok=True)
    config = DATA / "d/config/config.yaml"
    if not config.exists():
        subprocess.run([str(BIN / f"jiuwenswarm-init{END}")], env=env, input=b"yes\nzh\nzh\n", stdout=subprocess.DEVNULL, check=True)
    text = config.read_text("utf-8")
    text = text.replace("enable_swarmflow: false", "enable_swarmflow: true").replace("swarmflow_progressive_tool: false", "swarmflow_progressive_tool: true")
    # 三个角色用不着再派子助手，关掉以后每次请求少带约九千字节的说明
    text = re.sub(r"((?:statusline-setup|general_agent|browser_agent):\n\s+enabled:) true", r"\1 false", text)
    config.write_text(text, "utf-8")


def person(question):
    if not KEY or "actor" not in opt.real.split(","):
        return substitute.reply("candidate" if any(q in question for q in substitute.QUESTIONS) else "practice", question)
    talk.append({"role": "user", "content": question})
    body = {"model": opt.model, "messages": [{"role": "system", "content": opt.person.read_text("utf-8")}, *talk], "max_tokens": 300, "enable_thinking": False}
    # 也从转发的那边走，用量和费用上限才算在一起
    request = urllib.request.Request(env["API_BASE"] + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    said = json.load(urllib.request.urlopen(request, timeout=90))["choices"][0]["message"]["content"]
    talk.append({"role": "assistant", "content": said})
    return said


async def connect():
    for _ in range(200):
        found = re.findall(r"WebChannel listening: ws://127.0.0.1:(\d+)", (OUT / "workswarm.log").read_text("utf-8", "replace"))
        if found:
            try:
                return await websockets.connect(f"ws://127.0.0.1:{found[-1]}/ws", max_size=2**26, ping_interval=None, origin=f"http://127.0.0.1:{found[-1]}")
            except OSError:
                pass
        await asyncio.sleep(2)
    raise SystemExit("WorkSwarm没有起来，看" + str(OUT / "workswarm.log"))


async def main():
    ws, replies, asks, run, idle = await connect(), {}, asyncio.Queue(), {}, asyncio.Event()
    session = "mock-" + uuid.uuid4().hex[:8]

    async def listen():
        with open(OUT / "events.jsonl", "w", encoding="utf-8") as file:
            async for raw in ws:
                frame = json.loads(raw)
                file.write(json.dumps({"at": time.strftime("%H:%M:%S"), **frame}, ensure_ascii=False) + "\n")
                file.flush()
                payload = frame.get("payload") or {}
                if frame.get("type") == "res":
                    replies[frame["id"]] = frame
                elif frame.get("event") == "chat.ask_user_question":
                    asks.put_nowait(payload)
                elif frame.get("event") == "workflow.updated":
                    run.update(payload["workflow"])
                elif frame.get("event") == "chat.processing_status" and at_rest(payload):
                    idle.set()  # 组长这一轮说完了

    async def call(method, params, wait):
        number = uuid.uuid4().hex[:10]
        await ws.send(json.dumps({"type": "req", "id": number, "method": method, "params": params}, ensure_ascii=False))
        for _ in range(wait * 5):
            if number in replies:
                return replies[number]
            await asyncio.sleep(0.2)
        return {"ok": False, "error": "超时"}

    listening = asyncio.create_task(listen())
    got = await call("skills.import_local", {"path": str(HERE / "mock-interview-swarm"), "force": True}, 300)
    print("装技能：", "好了" if got.get("ok") and got["payload"].get("success") else json.dumps(got, ensure_ascii=False)[:500], flush=True)

    async def tell(text):
        await call("chat.send", {
            "session_id": session, "content": text, "query": text, "mode": "team", "cwd": str(OUT), "project_dir": str(OUT), "trusted_dirs": [str(OUT)],
            "supports_user_interaction": True, "enable_swarmflow": True, "agent_ref": {"mode": "team", "id": "default"},
        }, 60)

    await tell("用模拟面试小组陪我面一场。swarmflow就在你现有的工具里，不用tool_search去找，请现在就直接调用它，script_path填" + str(SCRIPT) + "，args原样填下面这段JSON。"
               "材料已经齐了，不用再确认，不用先说打算，也不用先读脚本。中途不用播报，面完把report原样给我。\n" + json.dumps(CASE, ensure_ascii=False))
    end, urged = time.time() + opt.limit, 0
    while time.time() < end and run.get("status") not in ("completed", "failed", "stopped"):
        if idle.is_set() and not run:
            await asyncio.sleep(5)  # 刚发起的话，进度会晚一点到
            if not run and urged == 3:
                print("组长催过3次还是没有开始，这一场到此为止", flush=True)
                break
            if not run:
                print("组长说了要开始，却没有真的运行，催他一次", flush=True)
                urged += 1
                idle.clear()
                await tell("还没有开始。swarmflow就在你现有的工具里，不用搜索，请现在就直接调用它，运行刚才那个脚本，args不变。")
        if started[0].poll() is not None:
            print("模型那边停了（费用到上限，或者组长一直没有发起），这一场到此为止，看" + str(OUT / "model.log"), flush=True)
            break
        try:
            asked = await asyncio.wait_for(asks.get(), 2)
        except asyncio.TimeoutError:
            continue
        meta, question = asked.get("swarmflow_meta"), asked["questions"][0]["question"]
        if not meta:
            print("WorkSwarm另外问了一句：", question[:300], flush=True)
            continue
        try:
            said = await asyncio.to_thread(person, question)
        except OSError as error:
            print("候选人那边没有回答：", error, flush=True)
            await asyncio.sleep(1)
            continue
        print("问：" + question + "\n答：" + said, flush=True)
        got = await call("chat.swarmflow_reply", {"session_id": session, "run_id": meta["run_id"], "correlation_id": meta["correlation_id"], "answer": said}, 60)
        if got.get("ok"):
            told.append(said)
        else:
            print("回答没有送到：", json.dumps(got, ensure_ascii=False)[:300], flush=True)
    await asyncio.sleep(25 if run.get("status") == "completed" else 0)  # 等组长收到结果，把报告交出来
    listening.cancel()
    await ws.close()
    (OUT / "said.json").write_text(json.dumps(told, ensure_ascii=False, indent=1), "utf-8")
    (OUT / "run.json").write_text(json.dumps(run, ensure_ascii=False, indent=1), "utf-8")
    saved = DATA / "d/agent/sessions" / session / "metadata.json"
    if saved.exists():
        shutil.copy(saved, OUT / "metadata.json")
    return run


try:
    prepare()
    start("model", [sys.executable, "-X", "utf8", str(HERE / "substitute_model.py")], {
        "PORT": opt.port, "REQUESTS": str(OUT / "requests.jsonl"), "SCRIPT": str(SCRIPT), "ARGS": json.dumps(CASE, ensure_ascii=False),
        "REAL_WHO": opt.real, "REAL_HANDOFF": str(opt.handoff_under), **({"REAL_BASE": opt.base, "REAL_KEY": KEY, "REAL_MODEL": opt.model} if KEY else {}),
    })
    start("workswarm", [str(BIN / f"jiuwenswarm-start{END}"), "app"], {})
    finished = asyncio.run(main())
finally:
    stop()
print("运行状态：", finished.get("status"))
if (OUT / "metadata.json").exists():
    lines, wrong = audit(OUT / "metadata.json", OUT / "requests.jsonl")
    (OUT / "谁收到了什么.md").write_text("\n".join(lines), "utf-8", newline="\n")
    print("核对记录：", "；".join(wrong) or "全部对得上")
