"""查一场跑完的面试：组长派了谁、各自什么时候干了什么、收到了什么，回执对不对得上，有没有自己去翻文件。

用法：python audit.py <metadata.json> [requests.jsonl] [输出.md]
"""
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

TITLES = {"interviewer": "面试官", "candidate": "候选人", "practice": "候选人（看过建议之后）", "checker": "核对员", "reviewer": "复盘员", "person": "候选人回答的整理",
          "leader": "组长", "actor": "扮演候选人", "sort": "判断要不要改流程"}
SHARED = {"structured_output"}
# 每个角色的请求里不该出现的东西，用这一场的材料去找。
HIDDEN = {
    "interviewer": ("code", "materials", "rubric"), "checker": ("job", "resume", "rubric"),
    "reviewer": ("job", "resume", "code", "materials", "name"), "person": ("job", "resume", "code", "materials", "rubric"),
}


def at_rest(status):
    """组长这一轮说完了没有。workswarm 0.2.11起，还在忙的时候is_complete也是true，要连is_processing一起看。"""
    return bool(status.get("is_complete")) and not status.get("is_processing")


def find_run(node):
    """在会话记录里找到最后一次模拟面试。"""
    found = None
    if isinstance(node, dict):
        if node.get("name") == "mock-interview-swarm" and node.get("phases"):
            found = node
        for value in node.values():
            found = find_run(value) or found
    elif isinstance(node, list):
        for value in node:
            found = find_run(value) or found
    return found


def needles(args, field):
    if field == "rubric":
        return [row["look_for"] for row in args.get("rubric") or [] if row.get("look_for")]
    lines = [line.strip() for line in str(args.get(field) or "").splitlines()]
    return [line for line in lines if len(line) > (1 if field == "name" else 11)]


def shorter(before, now):
    """这一次的材料。和上一次一样的部分不再重复。"""
    lines = []
    for name, value in now.items():
        old = before.get(name)
        if value == old and len(json.dumps(value, ensure_ascii=False)) > 40:
            lines.append(name + "：和上一次一样")
            continue
        same = 0
        if isinstance(value, list) and isinstance(old, list):
            while same < min(len(value), len(old)) and value[same] == old[same]:
                same += 1
        if same:
            lines.append(name + "：前" + str(same) + "条和上一次一样，新增" + str(len(value) - same) + "条")
            value = value[same:]
        else:
            lines.append(name + "：")
        rows = value if isinstance(value, list) and value else [value]
        lines += ["  " + (row if isinstance(row, str) else json.dumps(row, ensure_ascii=False)).replace("\n", "\n  ") for row in rows]
    return "\n".join(lines)


def launch(requests):
    """组长发起编排的那次调用。"""
    for row in requests:
        for message in row["body"]["messages"]:
            for call in message.get("tool_calls") or []:
                if row["who"] == "leader" and call["function"]["name"] == "swarmflow":
                    return json.loads(call["function"]["arguments"])
    return {}


def table_of_use(rows):
    """真实模型的用量，按是谁发的分开。"""
    if not rows:
        return []
    lines = ["|真实模型的请求|次数|被拒|输入token|输出token|", "|---|---|---|---|---|"]
    for who in [*dict.fromkeys(r["who"] for r in rows), None]:
        mine = [r for r in rows if who in (None, r["who"])]
        lines.append("|" + "|".join(map(str, (
            TITLES.get(who, who) if who else "合计", len(mine), sum(r["status"] != 200 for r in mine),
            sum(r.get("prompt_tokens", 0) for r in mine), sum(r.get("completion_tokens", 0) for r in mine)))) + "|")
    return [*lines, ""]


def audit(path, requests_path=None):
    run = find_run(json.loads(Path(path).read_text("utf-8")))
    if run is None:
        return ["没有找到模拟面试的记录"], ["没有记录"]
    text = run.get("result") or ""
    result = json.loads(text[text.index("{"):]) if "{" in text else {}
    receipts = [r["mark"] for r in result.get("received", [])]
    wrong = [] if result else ["这一场没有跑完，没有回执可以对"]
    members = [(phase["name"], agent) for phase in run["phases"] for agent in phase.get("agents") or []]
    lines = ["# 谁干了什么，收到了什么", "", "运行编号：" + str(run.get("id")) + "，状态：" + str(result.get("status") or run.get("status")), ""]

    if requests_path:
        requests = [json.loads(line) for line in Path(requests_path).read_text("utf-8").splitlines()]
        began = launch(requests)
        args = began.get("args") or {}
        args = json.loads(args) if isinstance(args, str) else args
        lines += ["组长（WorkSwarm里的team-leader）调用swarmflow，运行" + Path(str(began.get("script_path"))).name + "，以下成员由脚本派出。", ""]
        quoted = " ".join(c["basis"] for c in result.get("checks", []) if c["how"] == "对过项目说明")
        shared = [n for n in needles(args, "materials") if n in quoted]
        if shared:
            lines += ["核对结果里引用了项目说明的原句，复盘员会看到这几句：" + "；".join(shared), ""]
        checked = 0
        for row in requests:
            whole = json.dumps(row["body"], ensure_ascii=False)
            for field in HIDDEN.get(row["who"], ()):
                for needle in needles(args, field):
                    if row["who"] == "reviewer" and needle in shared:
                        continue
                    checked += 1
                    if json.dumps(needle, ensure_ascii=False)[1:-1] in whole or needle in whole or json.dumps(json.dumps(needle, ensure_ascii=False)[1:-1], ensure_ascii=False)[1:-1] in whole:
                        wrong.append(TITLES[row["who"]] + "的请求里出现了不该有的" + field)
        lines += ["发给模型的完整请求共" + str(len(requests)) + "个，其中真实模型" + str(sum(r["real"] for r in requests)) + "个。逐条找过不该出现的内容" + str(checked) + "次。", ""]

    spoken = Path(requests_path).with_name("said.json") if requests_path else None
    if result and spoken and spoken.exists():
        kept = [t["text"] for t in result.get("dialogue", []) if t["who"] == "候选人"] + [(result.get("practice") or {}).get("answer")]
        told = json.loads(spoken.read_text("utf-8"))
        changed = [n for n, said in enumerate(told, 1) if n > len(kept) or kept[n - 1] != said.strip()]
        lines += ["候选人一共答了" + str(len(told)) + "次，记录里一字不差的有" + str(len(told) - len(changed)) + "次。", ""]
        wrong += ["候选人第" + str(n) + "次的回答在转写时被改了" for n in changed]

    times = [str(a.get(k))[:19] for _, a in members for k in ("started_at", "completed_at") if a.get(k)]
    if times:
        took = datetime.fromisoformat(max(times)) - datetime.fromisoformat(min(times))
        lines += ["从第一个成员开始到最后一个结束，用了" + str(round(took.total_seconds())) + "秒。", ""]
    used = Path(str(requests_path) + ".used")
    if requests_path and used.exists():
        rows = [json.loads(line) for line in used.read_text("utf-8").splitlines()]
        lines += table_of_use(rows)

    lines += ["|开始|结束|环节|成员|交回|", "|---|---|---|---|---|"]
    for phase, agent in members:
        back = str(agent.get("outcome") or "").replace("\n", " ").replace("|", "／")
        lines.append("|" + "|".join((str(agent.get("started_at"))[11:19], str(agent.get("completed_at"))[11:19], phase,
                                     TITLES.get(agent["name"], agent["name"]), back[:120])) + "|")
    lines.append("")
    seen, had = {}, {}  # 每个角色固定的要求只写一遍，材料只写新的
    for _, agent in members:
        who, prompt = TITLES.get(agent["name"], agent["name"]), agent.get("prompt") or ""
        mark = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:12]
        extra = [a.get("tool_name") for a in agent.get("activity") or [] if a.get("type") == "tool_call" and a.get("tool_name") not in SHARED]
        if mark in receipts:
            receipts.remove(mark)
        elif result:
            wrong.append(who + "有一次收到的内容和回执对不上：" + mark)
        if extra:
            wrong.append(who + "用了别的工具：" + "、".join(map(str, extra)))
        fixed, start, own = prompt.partition("\n{\n")
        own, end, tail = own.rpartition("\n}\n") if start else ("", "", "")
        lines += ["## " + who + "，编号" + mark, ""]
        if end:
            rule = fixed + "\n（这里是他这一次能看到的材料）\n" + tail.strip()
            if seen.get(who) != rule:
                lines += ["每次都一样的要求：", "", "~~~text", rule.strip(), "~~~", ""]
            fresh = json.loads("{\n" + own + "\n}")
            seen[who], had[who], prompt = rule, fresh, shorter(had.get(who, {}), fresh)
        lines += ["收到：", "", "~~~text", prompt.strip(), "~~~", "", "交回：", "", "~~~text", str(agent.get("outcome") or "").strip(), "~~~", ""]
    if members and not any("用了别的工具" in w for w in wrong):
        lines += ["所有成员都没有用过别的工具，也没有自己去翻文件。", ""]
    if receipts:
        wrong.append("有" + str(len(receipts)) + "张回执找不到对应的内容")
    if result.get("report"):
        lines += ["---", "", result["report"], ""]
    return lines, wrong


if __name__ == "__main__":
    lines, wrong = audit(*sys.argv[1:3])
    if len(sys.argv) > 3:
        Path(sys.argv[3]).write_text("\n".join(lines), "utf-8", newline="\n")
    print("\n".join(wrong) or "全部对得上，没有角色用过别的工具")
    sys.exit(bool(wrong))
