"""面试官每场故意说错一次本人的代码，看他会不会指出来。

假话只取引擎给出的、已经被执行推翻的那一句，原样说出口，不改写。揭晓之前，这句话的真假和实际情形不发给浏览器。
"""

from __future__ import annotations

import re
from types import SimpleNamespace

from mindiff import VERSION, Bench, pick, propose
from sqlalchemy import select

from proofpilot.domain import casefile, duel, mind
from proofpilot.domain.interview_agenda import TECHNICAL
from proofpilot.domain.interview_catalog import scans_of
from proofpilot.domain.interview_revisit import plain
from proofpilot.domain.models import Record

# 源码推演（project）屏幕上固定摆着另一段题面代码，不在那里说别的函数。
STAGES = TECHNICAL - {"industry", "project"}
MIN_MINUTES, TRIES = 2, 6
SMALL = 4  # 不到四行的小函数排在后面，他未必记得，说错了也听不出来
OWN = {"scan", "paste"}
# 没接模型时只认这类直截了当的短句。
_BLUNT = re.compile(r"(?:你(?:说|讲|记|看)错了|说反了|不对|不是这样|不是的|恰恰相反)")
_HEDGE = re.compile(r"(?:没(?:有)?(?:说)?错|对不对|是不是|不对称|不知道|不确定)")


def fits(stages: list[dict]) -> bool:
    """有没有一个排得下的技术环节：不是最后一个，至少两分钟。"""
    return any(s["id"] in STAGES and s["minutes"] >= MIN_MINUTES for s in stages[:-1])


def blunt(answer: str) -> str:
    """明确的短句返回原话片段。"""
    text = answer.strip()
    if len(text) > 40 or _HEDGE.search(text):
        return ""
    found = _BLUNT.search(text)
    return found.group() if found else ""


def _current(origin: dict, scans: set[str]) -> bool:
    """只用本场材料里的代码，或本人为这份投递贴过的代码。示例题和旧版本的源码不算。"""
    kind = origin.get("kind")
    return kind == "paste" or kind == "scan" and bool(origin.get("refs")) and origin["refs"][0] in scans


def _piece(board: duel.Board) -> dict:
    """对质板上的代码是哪份扫描里的哪一段。本人贴进来的没有扫描编号。"""
    text = board.bench["function_text"]
    return {"scan_id": (board.origin.get("refs") or [None])[0], "path": board.origin.get("path", ""), "line": board.bench.get("origin_line"),
            "lines": text.count("\n") + 1, "source": text}


async def _boards(db, user_id: int, mission_id: str, material: dict) -> list[duel.Board]:
    rows, scans = await db.scalars(select(duel.Board).where(duel.Board.user_id == user_id, duel.Board.mission_id == mission_id)
                                   .order_by(duel.Board.updated_at.desc()).limit(8)), scans_of(material)
    # 当场核对为了多跑起来几个函数，会替代码补上不少东西，那种板子不拿来编假话。
    return [r for r in rows if r.origin.get("kind") in OWN and not r.origin.get("altered") and not r.bench.get("live") and _current(r.origin, scans) and r.bench.get("version") == VERSION
            and await casefile.runnable(db, mission_id, material, [_piece(r)])]


async def _functions(db, user_id: int, mission_id: str, material: dict) -> list[dict]:
    """先是他说过自己做的，其中先挑有点篇幅的。"""
    scans = scans_of(material)
    found = await casefile.runnable(db, mission_id, material, [f for f in await mind.project_functions(db, mission_id, user_id) if f["scan_id"] in scans])
    return sorted(found, key=lambda f: (not f["cited"], f["lines"] < SMALL))


async def available(db, user_id: int, mission_id: str, material: dict) -> bool:
    return bool(await _boards(db, user_id, mission_id, material) or await _functions(db, user_id, mission_id, material))


def compose(board: duel.Board, seed: str) -> dict | None:
    """挑一句能当面说的假话。已经在对质页出现过的句子不用，本人可能见过答案。"""
    bench = Bench(**board.bench)
    seen = set(board.hints) | {x["text"] for r in board.rounds for x in r["items"]}
    false = [s for s in propose(bench) if not s["truth"] and s["text"] not in seen and s["family"] != "negate"]
    chosen = next(iter(pick(false, 1, seed)), None)
    if chosen is None:
        return None
    proof = chosen["example"]
    fact = next(v["fact"] for v in bench.variants if v["id"] == chosen["variant"])
    name = bench.entry.rpartition(".")[2]
    return {
        "status": "ready", "board_id": board.id, "title": board.title, "entry": bench.entry, "refs": list(board.origin.get("refs", [])),
        "claim": plain(chosen["text"]).rstrip("。"),
        "line": f"我看了你的{name}函数，{plain(chosen['text']).rstrip('。')}，对吧？要是这样，调用它的地方需要怎么配合？",
        "fact": plain(fact), "conditions": [plain(c).rstrip("。") for c in proof["conditions"]], "observed": plain(proof["text"]).rstrip("。"),
        "scenario": proof["scenario"],
    }


async def prepare(db, user_id: int, mission_id: str, material: dict, seed: str) -> dict:
    """已有对质记录直接用；没有就挑本场源码里的函数现执行一份。每次建记录单独提交。"""
    boards = await _boards(db, user_id, mission_id, material)
    small = [b for b in boards if b.origin["kind"] != "paste" and _piece(b)["lines"] < SMALL]
    for board in (b for b in boards if b not in small):
        if found := compose(board, seed):
            return found
    for item in (await _functions(db, user_id, mission_id, material))[:TRIES]:
        body = SimpleNamespace(sample=None, scan_id=item["scan_id"], mission_id=mission_id, entry=item["entry"],
                               path=item["path"], source="", title="", lang="zh")
        try:
            board = await duel.open_board(db, user_id, body)
            await db.commit()
        except Exception:  # 这个函数跑不起来就换一个，源码内容不进日志
            await db.rollback()
            continue
        if found := compose(board, seed):
            return found
    return next((found for board in small if (found := compose(board, seed))), {"status": "unavailable"})


async def alive(db, slip: dict, material: dict | None = None) -> bool:
    """材料撤回会删掉对质记录和源码扫描，这句话随之作废。还没说出口时带上material，本人把这段代码停用了就不说。"""
    board = await db.get(duel.Board, slip.get("board_id"))
    if board is None:
        return False
    refs = slip.get("refs") or []
    if refs and await db.scalar(select(Record.id).where(Record.id == refs[0])) is None:
        return False
    return material is None or bool(await casefile.runnable(db, board.mission_id, material, [_piece(board)]))


def admission(slip: dict) -> str:
    """认错时只说回刚才那种情形和它的结果。其余条件、中间调用了什么都写在复盘里，念出来没人听得完。"""
    when, found, said = slip["claim"].partition("时，")
    seen = slip["observed"].rsplit("，然后", 1)[-1] if re.search("返回|抛出", said) else slip["observed"]
    return f"你说得对，这处是我说错了。我实际跑过{'，' + when + '时' if found else ''}，结果是{seen.replace('。', '；')}。"


JUDGE = """面试官故意说错了候选人代码的一处行为。判断候选人有没有指出这处错误。
right：他明确不同意，或者说出了与那句话相反、与“实际”一致的做法。
wrong：他认可了那句话，或者顺着它往下回答。
unclear：没表态、说不知道、答的是别的事。拿不准一律选unclear。
quote必须从他的回答里原样抄一段最能支持你判断的话，不改一个字。"""


def facts_for(slip: dict) -> str:
    return "\n".join([f"面试官说：{slip['claim']}", f"实际：{slip['fact']}",
                      f"执行记录：{'，并且'.join(slip['conditions'])}时，{slip['observed']}"])
