"""把候选人会说的话一句句送进“当场核对”，走产品里的真实路径：听出能核对的那一句、安排情形、真跑、下结论、说成人话。会调真实模型，会花钱。

在仓库根目录：

    uv --directory backend run --locked python ../benchmarks/live_check/run.py mine
        仓库里带的36句
    …… run.py mine --cases 清单 --repos 目录
        自己的清单，路径写全，源码从本机目录读，照产品读公开仓库的办法收进档案
    …… run.py --repos 目录 --functions
        列出每个仓库里产品会收下的函数，照着写清单用，不调模型
    …… run.py dry --offline
        不接模型，照剧本走，代码照样真跑，只看脚本通不通。要装开发依赖（加--extra dev）

一次核一句，核完就存。中断了原样再跑，只补没核的。环境变量和清单怎么写，见README。
"""

import argparse
import ast
import asyncio
import hashlib
import io
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime
from itertools import zip_longest
from pathlib import Path
from types import SimpleNamespace
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4

HERE = Path(__file__).resolve().parent
ROOT, OUT = HERE.parents[1], HERE / "out"
MODEL, PORT = os.environ.get("SIM_MODEL", "qwen3.8-flash"), int(os.environ.get("SIM_CHECK_PORT", "18974"))
WORK = Path(tempfile.mkdtemp(prefix="live-check-"))
USED = WORK / "used.jsonl"  # 工作流每调一次模型记一行
# 在引入产品代码之前设好：不读.env，数据放进临时目录。
os.environ.update(PYTHON_DOTENV_DISABLED="1", JWT_SECRET_KEY=secrets.token_hex(32), JIUWEN_URL=f"http://127.0.0.1:{PORT}",
                  JIUWEN_SERVICE_TOKEN=secrets.token_hex(32), DATABASE_URL=f"sqlite+aiosqlite:///{WORK.as_posix()}/live.db")
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "packages/mindiff/src")]

import httpx  # noqa: E402

from proofpilot.api.main import create_app  # noqa: E402
from proofpilot.core.db import db_manager  # noqa: E402
from proofpilot.domain import duel, evidence, live_check, mind_sources, relay  # noqa: E402
from proofpilot.domain.models import Record  # noqa: E402
from proofpilot.domain.repository_adapters import archive  # noqa: E402
from proofpilot.domain.repository_adapters.github import GitHubAdapter  # noqa: E402

SAMPLES = ROOT / "packages/mindiff/src/mindiff/corpus"
RESULT = {"holds": "对", "fails": "不对", "partial": "大体对"}
# 离线剧本：听到的原话、念给他听的那句、照着去核的条件和结果。空着表示没有能核对的话。
SCRIPT = {
    4: None, 8: None, 36: None,
    10: ("它会返回409", "同一个事件第二次来的时候会返回409", 'given("seen.contains") == True and given("signer.verify") == True', "result == 409"),
    14: ("小于等于零会直接报ValueError", "转账金额是零会直接报ValueError", 'given("amount") == 0', 'raised == "ValueError"'),
    33: ("现在会返回False", "改了以后余额刚好等于转账金额时会返回False", 'given("amount") == 2 and given("ledger.balance") == 2', "result == False"),
    34: ("余额刚好够的时候改完也照样能转成功", "改完以后余额刚好够也照样能转成功", 'given("amount") == 2 and given("ledger.balance") == 2', "result == True"),
}


class OnDisk(GitHubAdapter):
    """照产品读GitHub仓库的路走，选文件、挑函数都一样，只是整包从本机目录来，不联网。"""

    def __init__(self, folder, commit):
        super().__init__()
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w:gz") as pack:
            pack.add(folder, "x", filter=lambda e: None if ".git" in e.name.split("/") else e)
        self._pack, self._commit = archive.unpack(raw.getvalue()), commit

    async def head_commit(self, reader, owner, name):
        return self._commit

    async def list_tree(self, reader, owner, name, commit, terms):
        return {"tree": self._pack.tree, "truncated": self._pack.truncated}


def folder_of(repos, repo):
    """仓库可以放成“拥有者/仓库名”“拥有者__仓库名”或者只写仓库名。"""
    found = next((p for p in (repos / repo, repos / repo.replace("/", "__"), repos / repo.split("/")[-1]) if p.is_dir()), None)
    if found is None:
        raise SystemExit(f"{repos}里没有{repo}。")
    return found


def git_head(folder):
    seen = subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], capture_output=True, text=True)
    return seen.stdout.strip() if seen.returncode == 0 else ""


class Desk:
    """替候选人把代码收进档案。同一份代码只收一次。"""

    def __init__(self, app, repos):
        self.app, self.repos, self.kept = app, repos, {}

    async def take(self, case):
        key = case.get("repo") or case["sample"]
        if key not in self.kept:
            self.kept[key] = await self._take(case)
        return self.kept[key]

    async def _take(self, case):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://x/api/", timeout=120) as http:
            async def post(path, body=None):
                reply = await http.post(path, json=body)
                if reply.is_error:
                    raise SystemExit(f"{case.get('repo') or case['sample']}收不进来：{reply.text[:300]}")
                return reply.json()

            http.headers["Authorization"] = "Bearer " + (await post("auth/demo"))["access_token"]
            user = (await http.get("auth/me")).json()["id"]
            mission = (await post("proofpilot/missions", {"title": "核对", "role": "后端开发"}))["id"]
            if "repo" in case:
                folder = folder_of(self.repos, case["repo"])
                commit = case.get("commit") or (git_head(folder) if (folder / ".git").exists() else "")
                evidence.adapter_for = lambda _host: OnDisk(folder, commit or "0" * 40)
                asked = {"resume_text": case.get("work") or "我负责这个项目的后端开发，主要代码是我写的。",
                         "repo_url": "https://github.com/" + case["repo"], "model_terms": False}
            else:
                asked = {"resume_text": "我负责这个函数。", "source_file": {"name": case["sample"] + ".py", "text": (SAMPLES / f"{case['sample']}.py").read_text("utf-8")}}
            scan = (await post("studio/quickscan", {"mission_id": mission, **asked}))["scan_id"]
        async with db_manager.get_async_session_context() as db:
            functions = mind_sources.from_scan((await db.get(Record, scan)).data)
        return {"user": user, "mission": mission, "scan": scan, "functions": functions, **({"commit": commit} if "repo" in case else {})}


def on_screen(case):
    """题目屏幕上摆着的那个函数。题里改过一处的，连改过的那一版一起给。"""
    if "repo" in case:
        return {"path": case["file"], "symbol": case["function"], "before_code": "", "after_code": ""}
    tree = ast.parse((SAMPLES / f"{case['sample']}.py").read_text("utf-8"))
    fn = next(x for x in tree.body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)))
    before = after = ast.unparse(fn)
    if case.get("change"):
        after = before.replace(*[ast.unparse(ast.parse(t, mode="eval")) for t in case["change"]])
        assert after != before, case["id"]
    return {"path": case["sample"] + ".py", "symbol": fn.name, "before_code": before, "after_code": after}


def usage(start=0):
    """工作流从第start行往后记下的用量。"""
    lines = [json.loads(line) for line in USED.read_text("utf-8").splitlines()[start:]] if USED.exists() else []
    spent = {"calls": sum("asked" in x for x in lines), "metered": sum("input" in x for x in lines), "input_tokens": sum(x.get("input", 0) for x in lines), "output_tokens": sum(x.get("output", 0) for x in lines)}
    return start + len(lines), spent, any(x.get("refused") for x in lines)


async def one(desk, case, troubles):
    """核一句，返回听成什么、安排了什么情形、跑出什么、说了什么。"""
    kept, screen = await desk.take(case), on_screen(case)
    stage, row = {"id": "project", "probe": screen}, {**case, **({"commit": kept["commit"]} if "repo" in case else {})}
    if not any(f["path"] == screen["path"] and screen["symbol"] in (f["entry"], f["inner"]) for f in kept["functions"]):
        row["why"] = "这个函数没有收进档案"
    body = SimpleNamespace(answer=case["answer"], source_check=None, boundary_choice=None, board=None, continues=None, speech_uncertain_words=())
    if not live_check.worth({"live": {"kind": "full"}}, stage, body, {}) or live_check.proposing(case["question"]):
        return {**row, "result": "没去核对", "ms": 0, "why": "题目问的是打算怎么改，或者回答太短"}
    sid, turn = uuid4().hex, uuid4().hex
    async with db_manager.get_async_session_context() as db:  # 说他不对之前要看当时问的是什么，得有这一轮
        db.add(Record(id=turn, mission_id=kept["mission"], kind="counterfactual_turn", data={"session_id": sid, "question": case["question"], "answer": case["answer"]}))
        await db.commit()
    troubles.clear()
    start = time.monotonic()
    live_check.follow(user_id=kept["user"], mission_id=kept["mission"], session_id=sid, turn_id=turn, stage=stage, material={"scan_id": kept["scan"]}, question=case["question"], body=body)
    await asyncio.gather(*live_check._running(sid))
    row["ms"] = round((time.monotonic() - start) * 1000)
    if troubles:
        row["trouble"] = list(troubles)
    async with db_manager.get_async_session_context() as db:
        rows = await live_check._rows(db, sid)
        if not rows:
            return {**row, "result": "没去核对"}
        check, said = rows[0]
        found = live_check.brief(check, said)
        row.update(result=RESULT[found["kind"]] if found else "没结论", heard=check.claim, quote=check.quote, entry=check.entry, altered=check.altered, fair=check.fair,
                   state=said.state + (f"（{said.why}）" if said.why else ""), asks=[asked(s) for s in (said.log or {}).get("steps", ()) if s.get("examples")], tried=[ran(part) for part in ((said.log or {}).get("results") or {}).values()])
        if found:
            row.update(when=found["when"], seen=found["observed"], line=live_check.line_for(found), aloud=live_check.sayable(found))
        return row


def asked(step):
    """检查员每一次想安排什么，原样留着，没跑成的也留。改了引擎以后可以拿它重放。太长的产品只存前900字。"""
    return {k: step[k] for k in ("part", "examples", "why") if step.get(k)}


def ran(part):
    """一句话去核的时候安排了哪些情形，各跑出什么。只留真实代码那一行。"""
    cases = [{"when": r.get("conditions", []), "seen": next((x["text"] for x in r["rows"] if x["real"]), "")} for r in part.get("records", ())]
    return {"text": part["text"], "kind": part["kind"], "designed": part.get("designed", 0), "cases": cases}


async def no_guess(*_):
    """说错以后，产品还会去猜他脑子里的代码长什么样。那是说出结论以后的事，这里不量，也不为它花钱。"""


def scripted(cases):
    """离线：模型那几步照剧本，读仓库、跑代码、算结论、存库都是真的。剧本里没有的句子随便核一个条件，结论没有意义。"""
    sys.path.insert(0, str(ROOT / "backend"))
    from mindiff import Bench

    from tests.integration.test_duel_http import staff

    real, labs, gate = httpx.AsyncClient, {}, asyncio.Event()
    gate.set()
    script = {c["answer"]: SCRIPT.get(c["id"]) if "sample" in c else None if c["truth"] == "无" else (c["answer"][:200], c["answer"].strip(" 。")[:60], "True", 'raised == ""') for c in cases}
    claims = {s[1]: s for s in script.values() if s}

    async def handle(request):
        body = json.loads(request.content)
        if request.url.path == "/live-claim":
            s = script[body["answer"]]
            return httpx.Response(200, json={"quote": s[0], "claim": s[1], "changed": bool(body["changed"])} if s else {"quote": "", "claim": "", "changed": False})
        if request.url.path == "/live-words":
            return httpx.Response(200, json={"scene": "", "outcome": "", "fair": "wrong"})
        s = claims[(body.get("text") or body["claim"]).rstrip("。")]

        async def lines():
            async for r in staff(Bench(**body["bench"]), [s[1:]], lambda *_: None, labs, gate):
                yield (json.dumps(r, ensure_ascii=False) + "\n").encode()

        return httpx.Response(200, content=lines())

    relay._client = lambda: real(transport=httpx.MockTransport(handle))


def workflow():
    """起一个只给这次用的工作流，模型地址和密钥从环境变量取。"""
    url, key = os.environ.get("SIM_MODEL_URL", "").rstrip("/"), os.environ.get("SIM_MODEL_KEY", "")
    if not url:
        raise SystemExit("要调模型，先设SIM_MODEL_URL和SIM_MODEL_KEY。")
    home = ROOT / "services/jiuwen"
    python = Path(os.environ.get("SIM_FLOW_PYTHON") or home / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    if not python.is_file():
        raise SystemExit("工作流的依赖还没装：uv --directory services/jiuwen sync --locked")
    env = {**{k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "JIUWEN_URL")}, "BASE_URL": url, "API_KEY": key, "MODEL": MODEL, "PYTHONUTF8": "1"}
    log = WORK / "flow.log"
    with open(log, "wb") as out:
        server = subprocess.Popen([str(python), "-B", "-X", "utf8", str(HERE / "flow.py"), str(PORT), str(USED)], cwd=home, env=env, stdout=out, stderr=out)
    client, until = build_opener(ProxyHandler({})), time.time() + 180
    while time.time() < until and server.poll() is None:
        try:
            if json.load(client.open(os.environ["JIUWEN_URL"] + "/health", timeout=2)).get("status") == "ready":
                return server
        except (OSError, ValueError):
            pass
        time.sleep(1)
    server.kill()
    raise SystemExit(f"工作流没起来，看{log}")


def in_turn(cases):
    """真、假、无轮着来。钱用完提前停下时，三类都有。"""
    groups = [[c for c in cases if c["truth"] == t] for t in "真假无"]
    return [c for row in zip_longest(*groups) for c in row if c]


def cost(row, price):
    """几份意见够数了，剩下的会撤下，那几次没有用量，按这一句的平均价补上，宁可多算。"""
    known = (row["input_tokens"] * price[0] + row["output_tokens"] * price[1]) / 1e6 if price else 0.0
    return known * max(row["calls"], row["metered"]) / row["metered"] if row["metered"] else 0.0


async def run(args, cases):
    path, spent = OUT / f"{args.name}.json", 0.0
    about = {"code": git_head(ROOT), "model": "" if args.offline else MODEL, "offline": args.offline,
             "cases": hashlib.sha256(json.dumps(cases, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]}
    kept = json.loads(path.read_text("utf-8")) if path.exists() else {"about": {**about, "began": datetime.now().astimezone().isoformat(timespec="seconds")}, "rows": []}
    if any(kept["about"][k] != v for k, v in about.items()):
        raise SystemExit("这个名字下已有别的条件跑出来的结果，换一个名字。")
    rows = {r["id"]: r for r in kept["rows"]}
    only = {x for x in args.only.split(",") if x} or ({str(n) for n in SCRIPT} if args.offline and not args.cases else set())
    todo = [c for c in in_turn(cases) if c["id"] not in rows and (not only or str(c["id"]) in only)]
    print(f"共{len(cases)}句，已核{len(rows)}句，这次核{len(todo)}句", flush=True)
    troubles, desk = [], Desk(create_app(), args.repos)
    listener = logging.Handler(logging.WARNING)
    listener.emit = lambda record: troubles.append(record.getMessage()[:200])
    logging.getLogger("proofpilot").addHandler(listener)
    spent, seen = sum(r.get("cost", 0.0) for r in rows.values()), usage()[0]
    for k, case in enumerate(todo):
        most = max([r.get("cost", 0.0) for r in rows.values()] + [0.08])  # 给下一句留的，按最贵的一句算
        if args.max_cost and spent + most > args.max_cost:
            print(f"已花{spent:.3f}元，再核一句可能超过{args.max_cost}元，停下。没核的：{[c['id'] for c in todo[k:]]}", flush=True)
            break
        at = datetime.now().astimezone().isoformat(timespec="seconds")
        row = {**await one(desk, case, troubles), "at": at}
        seen, used, refused = usage(seen)
        spent += (paid := round(cost(used, args.price), 6))
        if refused:
            print(f"模型服务拒绝了请求，停下，这一句不算。没核的：{[c['id'] for c in todo[k:]]}", flush=True)
            break
        rows[case["id"]] = {**row, **used, **({"cost": paid} if args.price else {})}
        OUT.mkdir(exist_ok=True)
        path.write_text(json.dumps({**kept, "rows": [rows[c["id"]] for c in cases if c["id"] in rows]}, ensure_ascii=False, indent=1) + "\n", "utf-8")
        print(f"{case['id']} [{case['truth']}] {row['result']} {row['ms'] / 1000:.0f}秒 {row.get('heard', '')}{row.get('why', '')}" + (f"\n    {row['line']}" if row.get("line") else ""), flush=True)
    if args.price:
        print(f"共花{spent:.3f}元", flush=True)
    if rows:
        print(f"结果在{path}，数一数：python benchmarks/live_check/score.py {args.name}")


async def functions(repos):
    """产品从每个仓库里收下了哪些函数。清单只写这里面的，别的它本来就不会去核。"""
    desk = Desk(create_app(), repos)
    homes = [p for p in sorted(repos.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    names = [p.name.replace("__", "/", 1) if "__" in p.name else f"local/{p.name}" for p in homes if "__" in p.name or (p / ".git").exists()] or \
            [f"{p.name}/{q.name}" for p in homes for q in sorted(p.iterdir()) if q.is_dir()]
    for repo in names:
        for f in (await desk.take({"repo": repo}))["functions"]:
            print(json.dumps({"repo": repo, "file": f["path"], "function": f["entry"], "line": f.get("at", f["line"]), "lines": f["lines"]}, ensure_ascii=False))


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", nargs="?", default="", help="这一批叫什么，结果存到out/<名>.json")
    ap.add_argument("--cases", type=Path, help="自己的清单")
    ap.add_argument("--repos", type=Path, help="放着各个仓库源码的目录")
    ap.add_argument("--functions", action="store_true")
    ap.add_argument("--only", default="", help="逗号分隔的编号")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--price", type=float, nargs=2, metavar=("输入", "输出"), help="每百万词元多少元，给了就算每句花多少")
    ap.add_argument("--max-cost", type=float, default=0.0, help="最多花多少元，要和--price一起给")
    args = ap.parse_args()
    if not args.functions and not args.name:
        ap.error("给这一批起个名字")
    if args.max_cost and not args.price:
        ap.error("--max-cost要和--price一起给")
    cases = json.loads((args.cases or HERE / "cases.json").read_text("utf-8"))
    if odd := [c.get("id") for c in cases if c.get("truth") not in ("真", "假", "无")]:
        ap.error(f"truth只能写真、假、无，这几句不是：{odd}")
    if len({c["id"] for c in cases}) < len(cases):
        ap.error("清单里有重复的编号")
    if any("repo" in c for c in cases) and not args.repos:
        ap.error("清单里有仓库，用--repos指明源码放在哪儿")
    duel.puzzle, server = no_guess, None
    db_manager.initialize(os.environ["DATABASE_URL"])
    await db_manager.create_tables()
    try:
        if args.functions:
            return await functions(args.repos)
        if args.offline:
            scripted(cases)
        else:
            server = workflow()
        await run(args, cases)
    finally:
        await live_check.release()
        await relay.release()
        await db_manager.close()
        if server:
            server.terminate()
            server.wait(20)
        shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
