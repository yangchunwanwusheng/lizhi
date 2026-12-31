"""当场核对：面试里说了一句跑一遍就知道对不对的话，检查员在后台真跑，面试不停。

先从回答里挑出这样一句，分清说的是原来的代码还是题目里改过的那一版，原话抄不到就不要。再交给当场对质的小组去核，结论照旧
由执行记录算出来。站得住的说一声；站不住的，先请人看看是真说错了还是在抠字眼，真说错了才把跑出来的情形摆给他，请他自己
找是哪一步。没有结论的、大意说对了的，都不提。
"""

from __future__ import annotations

import ast
import asyncio
import copy
import json
import logging
import re
from collections import Counter
from types import SimpleNamespace
from uuid import uuid4

import httpx
from fastapi import HTTPException
from mindiff import claims
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, delete, select

from proofpilot.core.config import get_settings
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import Base, db_manager
from proofpilot.domain import beliefs, duel, guide, mind, mind_sources, mind_words, relay, turn_rules
from proofpilot.domain.interview_agenda import TECHNICAL
from proofpilot.domain.interview_catalog import scans_of
from proofpilot.domain.interview_revisit import plain
from proofpilot.domain.models import Record
from proofpilot.domain.workbench_repository import lock_mission_write

MOST, TRIES = 2, 4  # 一场里最多主动说出几次，最多去跑几句。多出来的写进复盘
LATE = 4  # 说过之后又答了几问就不再回头提，只写进复盘
SHAKY = {"fails", "partial"}
HEARD = TECHNICAL | {"resume", "intro"}  # 自我介绍里也会顺着项目问到代码
SHORTEST, PATIENCE, LONGEST = 8, 30, 120  # 太短的回答不去听；上一段代码还在执行时最多等几秒；念出来最长多少字
BUSY = (3, 6, 12)  # 对质的位子都占着时，隔几秒再去排一次
NEARBY, SHOWN, CODE = 8, 2400, 8000  # 他没点名时，最多拿几个函数去认，每个最多给多长；把关时最多给多长的代码
WAITING, AFTER, CATCH_UP = 1, 3, 40  # 上一句还在跑时后面最多排几句；面完最多补跑几句，讲评最多为它等几秒
_tasks: dict[tuple[str, str], asyncio.Task] = {}  # 哪一场的哪一轮正在听、在跑或在排队
_queued: dict[tuple[str, str], dict] = {}  # 其中还在排队的
_left: dict[str, dict[str, dict]] = {}  # 各场没轮到跑的那几轮，面完再补
_SAYS_NOTHING = re.compile(r"(?:async )?def |class |[@#\"']")  # 函数头、注释和说明文字，看不出是哪一步在管


class LiveCheck(Base):
    """一句正在核或核过的话。结论在对质记录里，这里只记它出自哪一答、在哪一轮说出来、他后来怎么解释。"""

    __tablename__ = "proofpilot_live_checks"
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    session_id = Column(String(32), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    duel_id = Column(String(32), ForeignKey("proofpilot_duels.id", ondelete="CASCADE"), nullable=False, index=True)
    turn_id = Column(String(32), nullable=False)
    entry = Column(String(200), nullable=False)
    altered = Column(Boolean, nullable=False, default=False)
    quote = Column(Text, nullable=False)
    claim = Column(Text, nullable=False)
    scene = Column(Text, nullable=False, default="")  # 说成人话的情形和结果，空着就用执行记录的原句
    outcome = Column(Text, nullable=False, default="")
    fair = Column(String(8), nullable=False, default="")  # 说他不对之前先看一眼：wrong真说错了，edge是他没提到的特殊情形，same其实一致，unsure看不准，或者结果是替身造成的，空着是还没看
    told_turn = Column(String(32), nullable=False, default="")
    question_id = Column(String(32), nullable=False, default="")  # 请他找原因的那一问
    answer_turn = Column(String(32), nullable=False, default="")
    verdict = Column(String(8), nullable=False, default="")
    said = Column(Text, nullable=False, default="")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


def altered(source: str, probe: dict) -> str:
    """把题目里改过的那一版放回它所在的代码。对不上就返回空串，只核原来的。"""
    try:
        tree, before, after = (ast.parse(t) for t in (source, probe["before_code"], probe["after_code"]))
    except (SyntaxError, ValueError, KeyError, TypeError):
        return ""
    if len(before.body) != 1 or len(after.body) != 1 or ast.dump(before) == ast.dump(after):
        return ""
    mark, spots = ast.dump(before.body[0]), []
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        spots += [(body, i) for i, x in enumerate(body) if ast.dump(x) == mark] if isinstance(body, list) else []
    if len(spots) != 1:
        return ""
    body, i = spots[0]
    body[i] = copy.deepcopy(after.body[0])
    return ast.unparse(ast.fix_missing_locations(tree)) + "\n"


def _leaf(name: str) -> str:
    return (name or "").rsplit(".", 1)[-1]


def _called(name: str, text: str) -> bool:
    """话里点到了这个项目。“重试库”就是“Python重试库 retry”，名字长的说一截也算。"""
    runs = re.findall(r"[一-鿿]{3,}", re.sub(r"[（(].*", "", name or ""))
    return any(run in text or len(run) > 4 and any(run[i:i + 4] in text for i in range(len(run) - 3)) for run in runs)


def _by_project(functions: list[dict], named: dict[str, str], question: str, answer: str) -> dict | None:
    """没点函数、只点了项目，而那个项目能跑的代码做的是同一件事，说的就是它。先看他自己说的，再看题里问的；点到两个项目就不猜。"""
    hit = next((found for text in (answer, question) if (found := [scan for scan, name in named.items() if _called(name, text)])), [])
    rows = [f for f in functions if f.get("scan_id") in hit]
    return mind_sources.same_work(rows) if len(hit) == 1 and rows else None


def nearby(functions: list[dict], stage: dict, question: str, answer: str, named: dict[str, str], projects: list[str]) -> list[dict]:
    """他没点名时，可能在说的那几个函数：他点到的那个项目的，没点项目就是这个环节在聊的项目的。投递里只有一个项目时，单独传上来的代码就是它的。

    对不上是哪个项目的，一个也不给。"""
    if stage.get("probe"):
        return []
    owner = {scan: name or (projects[0] if len(projects) == 1 else "") for scan, name in named.items()}
    about = next((hit for text in (answer, question) if (hit := [p for p in projects if _called(p, text)])), [stage.get("project_name") or ""])
    scans = [scan for scan, name in owner.items() if name in about] if any(about) else list(owner)
    return [f for f in functions if f.get("scan_id") in scans][:NEARBY] if len(scans) == 1 else []


def subject(functions: list[dict], stage: dict, question: str, answer: str = "", named: dict[str, str] | None = None, *, scan_id=None) -> dict | None:
    """这一问在说哪个函数。明确点名的优先，没点名才看屏幕，其余环节要问答里提到过它。提到的只是一层壳时，跑的是壳和它里面真正干活的那个。

    named是各份代码属于哪个项目。"""
    if probe := stage.get("probe"):
        scan_id = probe.get("scan_id") or scan_id
        name = _leaf(probe.get("symbol"))
        here = [f for f in functions if f["path"] == probe.get("path") and name and name in {_leaf(f.get(k)) for k in ("entry", "inner")}]
        bound = [f for f in here if not scan_id or f.get("scan_id") == scan_id]
        candidates = [f for f in bound if _leaf(f["entry"]) == name] or bound
        found = mind_sources.same_work(candidates) if candidates and len({f.get("scan_id") for f in bound}) == 1 else None
        explicit = mind_sources.named_functions(functions, answer)
        if any(f in here for f in explicit):
            if not found:
                return None
            explicit = [f for f in explicit if f not in here or f in bound]
        if explicit:
            target = mind_sources.same_work(explicit)
            if target is None:
                return None
            if found not in explicit:
                # 屏幕上的改动只属于原题，不能套在他另问的函数上。
                return {**target, "altered": "", "after": ""}
        return found and {**found, "altered": altered(found["source"], probe), "after": probe.get("after_code") or ""}
    found = mind_sources.spoken(functions, question, answer) or _by_project(functions, named or {}, question, answer)
    return found and {**found, "altered": "", "after": ""}


def _meant(functions: list[dict], one: dict, every: list[dict] | None = None) -> dict | None:
    """这一答在说哪个函数。答应跑之前已经认出来的，就是那一个。"""
    if about := one.get("about"):
        found = next((f for f in functions if all(f.get(k) == v for k, v in about.items())), None)
        return found and {**found, "altered": "", "after": ""}
    source = every if every is not None and one["stage"].get("probe") else functions
    target = subject(source, one["stage"], one["question"], one["answer"], scans_of(one["material"]), scan_id=one["material"].get("scan_id"))
    return target if target and any(_place(item) == _place(target) for item in functions) else None


async def point(question: str, answer: str, among: list[dict]) -> dict | None:
    """他问自己说得对不对，又没点名是哪个函数，请人认一认。他那句话和管这件事的那行代码都要抄得到原文，抄不到就当没认出来。"""
    settings, shown = get_settings(), [f["source"][:SHOWN] for f in among]
    try:
        async with relay._client() as client:
            reply = await client.post(settings.jiuwen_url + "/live-which", timeout=8, headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"},
                                      json={"question": question[:1200], "answer": answer[:4000], "functions": shown})
            reply.raise_for_status()
            found = reply.json()
    except (httpx.HTTPError, ValueError) as exc:
        logging.getLogger(__name__).warning("没认出说的是哪个函数 (%s)", type(exc).__name__)
        return None
    n, line = found.get("n"), " ".join(str(found.get("line", "")).split())
    if not turn_rules.quoted(str(found.get("quote", "")), [answer]) or len(line) < 6 or _SAYS_NOTHING.match(line):
        return None
    if [i for i, code in enumerate(shown, 1) if line in " ".join(code.split())] != [n]:
        return None  # 几个函数里都有这一行，说明不了是哪个
    return {k: among[n - 1][k] for k in ("scan_id", "path", "entry")}


async def _scanned(db, mission_id: str, material: dict) -> list[dict]:
    rows = await db.scalars(select(Record).where(Record.mission_id == mission_id, Record.kind == "studio_scan", Record.id.in_(scans_of(material))))
    return [{**item, "scan_id": row.id} for row in rows for item in mind_sources.from_scan(row.data)]


async def _scope(db, mission_id: str, material: dict) -> tuple[list[dict], list[dict]]:
    """先在开场时绑定的版本里认名字，再按当前授权决定能否运行。停用一段代码不能把它的名字转给另一段。"""
    from proofpilot.domain import casefile

    every = await _scanned(db, mission_id, material)
    return every, await casefile.runnable(db, mission_id, material, every)


async def _functions(db, mission_id: str, material: dict) -> list[dict]:
    return (await _scope(db, mission_id, material))[1]


def _place(function: dict) -> tuple:
    return tuple(function[k] for k in ("scan_id", "path", "entry"))


async def available(db, mission_id: str, material: dict) -> bool:
    return get_settings().jiuwen_configured and bool(await _functions(db, mission_id, material))


_CHECKING = re.compile(
    r"[，,。；;\s]+(?:你看|你觉得|你说|请问)?(?:我|这)?(?:这样|这么|刚才|上面)?(?:理解|说|讲|记|想|认为)?(?:得|的)?"
    r"(?:对不对|对吗|对吧|对么|没错吧|没说错吧|没记错吧|是吗|是吧|是这样吗|是这样吧|可以吗)[？?。]*$")


def _said(answer: str) -> str:
    """去掉末尾那句“我这样理解对吗”。它只是请人核对前面说的，留着容易让整段话被当成反问，一句也挑不出来。"""
    kept = _CHECKING.sub("", answer)
    return kept if len(kept) >= SHORTEST else answer


async def spot(question: str, answer: str, item: dict) -> dict | None:
    """请旁听的人挑一句。原话核不到、听写拿不准的都不要。"""
    settings = get_settings()
    async with relay._client() as client:
        reply = await client.post(
            settings.jiuwen_url + "/live-claim", timeout=20, headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"},
            json={"question": question[:1200], "answer": _said(answer)[:4000], "code": item["source"][:6000], "changed": item["after"][:3000] if item["altered"] else ""})
        reply.raise_for_status()
        found = reply.json()
    quote, claim = str(found.get("quote", "")).strip(), str(found.get("claim", "")).strip(" 。")
    if len(claim) < 4 or not turn_rules.quoted(quote, [answer]):
        return None
    if found.get("changed") and not item["altered"]:
        return None  # 说的是改过的那一版，可这一版没法单独跑，拿原来的去核会冤枉人
    return {"quote": quote[:300], "claim": claim[:200], "altered": bool(found.get("changed"))}


_WOULD = re.compile(
    r"你(?:会|要|想|得|该|应该|打算|准备|觉得(?:应)?该)(?:先|再|去|来)?(?:怎么|如何|怎样)"
    r"|(?:怎么|如何|怎样)(?:去|来)?(?:改|优化|改进)(?![^，。？?]{0,4}[的过])"
    r"|你(?:会|打算|准备)[^，。？?]{0,10}(?:改|加|换|补|用|做)(?:什么|哪|成)"
    r"|(?:该|要|得|应该)(?:改|加|换|补)(?:什么|哪)")


def proposing(question: str) -> bool:
    """题目问的是他打算怎么改、怎么做。他答的是还没写出来的代码，拿现在这份去跑，说得再对也会被说成“不一样”。"""
    return any(_WOULD.search(s) for s in re.findall(r"[^。！？!?\n]*[？?]", question or ""))


def worth(plan: dict, stage: dict, body, data: dict) -> bool:
    """这一答要不要去听。只听作答，不听提问、更正和场控。"""
    if not plan.get("live") or stage["id"] not in HEARD or len(body.answer.strip()) < SHORTEST:
        return False
    if body.source_check or body.boundary_choice or body.board or data.get("control") or data.get("next_action") == "wait":
        return False
    return (data.get("decision") or {}).get("intent") not in {"rephrase", "dispute"}


def _running(session_id: str) -> list[asyncio.Task]:
    return [t for (sid, _), t in _tasks.items() if sid == session_id and not t.done()]


def _let_go(turns: set[str]) -> None:
    """这几轮的话不算数了，还没跑完的不再跑。"""
    for key in [k for k in _tasks if k[1] in turns]:
        _queued.pop(key, None)
        _tasks.pop(key).cancel()
    for left in _left.values():
        for turn_id in turns & left.keys():
            del left[turn_id]


def _leave(one: dict) -> None:
    """面试里轮不到它了，留到面完再补。"""
    _left.setdefault(one["session_id"], {})[one["turn_id"]] = one
    while len(_left) > 200:  # 一直没去复盘的场次不能越攒越多
        _left.pop(next(iter(_left)))


def follow(*, user_id: int, mission_id: str, session_id: str, turn_id: str, stage: dict, material: dict, question: str, body, asked: str = "",
           about: dict | None = None) -> None:
    """答案存好之后再去听，不让他多等。上一句还在跑就排在后面，排不下的面完再补。他把那句接着说完了就从头听。

    asked是他开口问对不对的那段话。答应过跑给他看，没问过的都给它让位，也不受一场几句的限制。about是替他认出来的那个函数。"""
    if body.continues:
        _let_go({body.continues})
    one = {"user_id": user_id, "mission_id": mission_id, "session_id": session_id, "turn_id": turn_id, "stage": stage, "material": material, "question": question,
           "answer": asked or body.answer, "unsure": tuple(body.speech_uncertain_words), "owed": bool(asked), "about": about}
    waiting = [k for k in _queued if k[0] == session_id and not _queued[k]["owed"]]
    if asked:
        for key in waiting:
            _leave(_queued.pop(key))
            _tasks.pop(key).cancel()
    elif len(waiting) >= WAITING:
        return _leave(one)
    ahead = _running(session_id)
    _start(one, ahead[-1] if ahead else None)


def _start(one: dict, before: asyncio.Task | None = None, *, spare: bool = False) -> None:
    key = one["session_id"], one["turn_id"]
    if before:
        _queued[key] = one
    else:
        _queued.pop(key, None)
    task = asyncio.create_task(_follow(one, before, spare))
    _tasks.pop(key, None)  # 同一轮再来一次的，按新的先后排
    _tasks[key] = task

    def done(t: asyncio.Task) -> None:
        if _tasks.get(key) is t:
            _tasks.pop(key, None)
        if _queued.get(key) is one:
            _queued.pop(key, None)

    task.add_done_callback(done)


async def _board(user_id: int, item: dict, mission_id: str, altered: bool) -> duel.Board:
    """先跑出这个函数的情形，核实来源以后再保存。"""
    body = SimpleNamespace(sample=None, scan_id=item["scan_id"], mission_id=mission_id, entry=item["entry"], path=item["path"], source="", lang="zh",
                           title=_leaf(item["entry"]) + ("（题目里改过的一版）" if altered else ""))
    for left in reversed(range(PATIENCE)):
        if not left or user_id not in mind.building and not relay.crowded():
            try:
                async with db_manager.get_async_session_context() as db:
                    return await duel.prepare_board(db, user_id, body, altered=item["altered"] if altered else "", live=True)
            except HTTPException as error:
                if error.status_code != 429 or not left:
                    raise
        await asyncio.sleep(1)


async def _wanted(db, one: dict) -> dict | None:
    """轮到它了，再看一眼那一答还算不算数、那段代码还让不让用。停用的留到面完，他再打开就补上；撤回和改过口的不跑了。"""
    from proofpilot.domain import casefile

    state, text = casefile.ruling(await casefile.choices_for(db, one["mission_id"]), one["turn_id"])
    if state == "muted":
        _leave(one)
    if state != "on" or text:
        return None
    every, functions = await _scope(db, one["mission_id"], one["material"])
    return _meant(functions, one, every)


async def _follow(one: dict, before: asyncio.Task | None = None, spare: bool = False) -> None:
    """spare是面完再补的，不受一场几句的限制。"""
    user_id, mission_id, session_id, turn_id, question, answer = (one[k] for k in ("user_id", "mission_id", "session_id", "turn_id", "question", "answer"))
    try:
        if before:
            try:
                await asyncio.wait({before})
            finally:
                key = session_id, turn_id
                if _queued.get(key) is one:
                    _queued.pop(key, None)
        async with db_manager.get_async_session_context() as db:
            if one["owed"] or spare:
                if any(c.turn_id == turn_id for c, _ in await _rows(db, session_id)):
                    return
            elif not await _room(db, session_id):
                return _leave(one)
            item = await _wanted(db, one)
        heard = await spot(question, answer, item) if item else None
        if heard is None or any(w in heard["quote"] for w in one["unsure"]):
            return
        async with db_manager.get_async_session_context() as db:
            if await _wanted(db, one) is None:  # 听的这会儿他改了主意
                return
        prepared = await _board(user_id, item, mission_id, heard["altered"])
        async with db_manager.get_async_session_context() as db:
            await lock_mission_write(db, mission_id, user_id)
            turn = await db.get(Record, turn_id)
            if not turn or turn.mission_id != mission_id or turn.data.get("session_id") != session_id:
                return
            current = await _wanted(db, one)
            if not current or _place(current) != _place(item):
                return
            board = await duel.save_board(db, prepared)
            row = await duel.say(db, board, SimpleNamespace(request_id=uuid4().hex, text=heard["claim"], bet="", previous_id=None))
            await db.flush()
            db.add(LiveCheck(session_id=session_id, user_id=user_id, mission_id=mission_id, duel_id=row.id, turn_id=turn_id, entry=item["entry"], **heard))
            await db.commit()
            key = row.id
        await _check(key)
        await _word(key, owed=one["owed"])
    except Exception as exc:  # noqa: BLE001 没听出来或跑不起来，面试照常。只记类别，原话和源码不进日志
        detail = getattr(exc, "detail", None)
        logging.getLogger(__name__).warning("当场核对没有做成 (%s %s)", type(exc).__name__, detail.get("code", "") if isinstance(detail, dict) else "")


async def _check(key: str) -> None:
    """交给对质小组。位子都占着就等一会儿再去，他没在等这个结果。"""
    for pause in (*BUSY, None):
        async with db_manager.get_async_session_context() as db:
            row = await db.scalar(select(duel.Duel).where(duel.Duel.id == key, duel.visible()))
            if row is None:
                return
            board = await db.get(duel.Board, row.board_id)
            row.state, row.why = "running", ""
            await db.commit()
            duel.launch(row, board)
        await asyncio.wait({relay.jobs[key]})
        async with db_manager.get_async_session_context() as db:
            row = await db.get(duel.Duel, key)
            if pause is None or row is None or row.why != "busy":
                return
        await asyncio.sleep(pause)


_TIMES = re.compile(r"(重试|再试|重发|重来)[了过]?(?:最多)?\s*([0-9]+|[一二两三四五六七八九十])\s*[次遍回]")
_DIGITS = {c: n for n, c in enumerate("一二三四五六七八九十", 1)} | {"两": 2}


def _same_count(claim: str, proof: dict) -> bool:
    """他说重试三次，跑出来一共请求了三次或四次：第一次算不算在内，各人说法不同，不是他说错了。"""
    said = _TIMES.search(claim)
    calls = Counter(re.findall(r"调用`([^`]+)`", proof["text"])).most_common(1)
    if not said or not calls or "……" in proof["text"]:
        return False
    times = int(said[2]) if said[2].isdigit() else _DIGITS[said[2]]
    return calls[0][1] - times in (0, 1)


def _plainest(part: dict) -> dict:
    """几组都能推翻他那句话时，先拿不是数法不同的、看过的人最认的，再拿条件最少、结果最短的，念出来才听得懂。"""
    def order(proof):
        votes = proof.get("votes") or {}
        return _same_count(part["text"], proof), -votes.get("breaks", 0), len(proof["conditions"]), len(proof["text"])

    return min(part["proof"], key=order)


def _kept(bench, scenario: int) -> list[str]:
    """别的情形里会变、这一次没变的状态。记录里要写明没变，不然看不出和他说的差在哪。"""
    moved = {k for row in bench.scenarios for k in bench.outcomes[row["base"]].get("changed") or ()}
    return sorted(moved - set(bench.outcomes[bench.scenarios[scenario]["base"]].get("changed") or ()))


def _endless(text: str) -> str:
    """停不下来的，记录里数到第几轮只是试跑时在哪里掐断的，念出来像是真的只有那么多次。"""
    return re.sub(r"（这样重复\d+轮）(?:、[^，。]*)?，(?:然后)?一直循环", "，就这样一直循环", text)


_PRECONDITION = re.compile(
    r"(?:(?P<name>[a-zA-Z_]\w*|上限|下限|阈值|限制)\s*(?:已经|还是|改成|改为|设成|设为|变成|达到|到了?|等于|为|是|=)+"
    r"|(?:已经|就|才)(?:到了?|达到|变成))\s*(?P<value>-?\d+(?:\.\d+)?|True|False|None|\[\]|\{\}|''|\"\")"
    r"(?=\s*(?:了|的?话|的?时|后|[，,。；;]|$))", re.ASCII)
_BOUND = {"上限": r"max(?:imum)?|limit|cap", "限制": r"limit", "下限": r"min(?:imum)?", "阈值": r"threshold"}


def premises(turn, quote):
    """核对后半句时也带上前面说的条件，不能只看摘出来的结论。"""
    answer = turn.get("answer") or quote
    before, _, _ = answer.partition(quote) if quote else (answer, "", "")
    clause = re.split(r"[，,。；;]|(?<=的话)|(?<=的时候)", quote)
    context = "，".join((turn.get("question") or "", before, *clause[:-1])).replace("`", "")
    return {(m["name"] or "", m["value"]) for m in _PRECONDITION.finditer(context)}


def _missing_input(turn, quote, proof) -> str:
    """只看实参和末次调用前的状态，不能拿返回值或别的参数凑数。"""
    required = premises(turn, quote)
    if not required:
        return ""
    inputs, prior = {}, {}
    for facts, values in ((proof["conditions"], inputs), ((proof.get("view") or {}).get("before", ()), prior)):
        for line in facts:
            match = re.fullmatch(r"(?:这时)?([\w.]+?)(?:一开始)?(?:是|为|=)(.+)", plain(line).replace(" ", ""))
            if not match:
                continue
            name, value = match.groups()
            # 只有一个对象时，它的数值才可以认到本人说的那个对象上。
            if single := re.fullmatch(r"\{[^,{}:]+:(-?\d+(?:\.\d+)?)\}", value):
                value = single[1]
            values[name.casefold()] = value
    actual = {**inputs, **prior}
    for name, expected in sorted(required):
        if not name:
            if not any(prior.get(key.casefold()) == expected for key, _ in required if key) and list(prior.values()) != [expected]:
                return f"上一次调用后状态是{expected}"
        elif name in _BOUND:
            matches = [v for key, v in actual.items() if key == name or re.search(rf"(?:^|_)(?:{_BOUND[name]})(?:_|$)", key)]
            if matches != [expected]:
                return f"{name}是{expected}"
        elif actual.get(name.casefold()) != expected:
            return f"{name}是{expected}"
    return ""


def _grounded(text: str, facts: str) -> bool:
    """念出来的数字和英文词都要在记录或他的话里出现过。"""
    return all(re.search(rf"(?<![A-Za-z0-9_.]){re.escape(t)}(?![A-Za-z0-9_])", facts) for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?", text))


async def _word(duel_id: str, *, owed: bool = False) -> None:
    """说他不对之前先请人看是不是抠字眼，再把情形和结果说成人话，说清和他那句差在哪。走了样就不用，照旧念执行记录。"""
    async with db_manager.get_async_session_context() as db:
        pair = (await db.execute(select(LiveCheck, duel.Duel).join(duel.Duel, duel.Duel.id == LiveCheck.duel_id)
                                 .where(duel.Duel.id == duel_id, duel.visible()))).first()
        found = pair and settled(*pair, mixed=owed)
        if not found or found["kind"] == "holds":
            return
        row, said = pair
        part = found["part_id"]
        chosen = _plainest(said.log["results"][part])
        scenario, alike = chosen["scenario"], _same_count(said.log["results"][part]["text"], chosen)
        bench = await duel.bench_for(db, await db.get(duel.Board, said.board_id), duel_id, part)
        turn = await db.get(Record, row.turn_id)
    if turn and _missing_input(turn.data, row.quote, chosen):
        return
    real = claims.example(bench, scenario, kept=_kept(bench, scenario))
    asked = {"claim": found["text"][:300], "head": mind_words.signature(bench.function_text, bench.entry), "conditions": real["conditions"][:20], "observed": _endless(real["text"])[:3000],
             "quote": row.quote, "question": ((turn and turn.data.get("question")) or "")[-600:]}
    code = bench.text if len(bench.text) <= CODE else bench.function_text[:CODE]  # 对着代码看这个结果是不是替身造成的。尽量连它调用的几个函数一起给
    settings = get_settings()
    async with relay._client() as client:
        reply = await client.post(settings.jiuwen_url + "/live-words", timeout=80, headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"}, json={**asked, "code": code})
        reply.raise_for_status()
        words = reply.json()
    scene, outcome = (re.sub(r"他(?=说|讲|以为|认为)", "你", str(words.get(k, ""))).strip(" 。，") for k in ("scene", "outcome"))  # 是当面对他说的
    usable = scene and outcome and _grounded(scene + outcome, json.dumps(asked, ensure_ascii=False))
    fair = str(words.get("fair", ""))[:8]
    async with db_manager.get_async_session_context() as db:
        await lock_mission_write(db, row.mission_id, row.user_id)
        current = await db.scalar(select(LiveCheck).join(duel.Duel, duel.Duel.id == LiveCheck.duel_id)
                                  .where(LiveCheck.id == row.id, duel.visible()))
        if current:
            current.fair = "edge" if alike and fair == "wrong" else fair
            if usable:
                current.scene, current.outcome = scene, outcome
            await db.commit()


async def catch_up(session_id: str, turns: set[str]) -> None:
    """讲评开始前，等正在跑的跑完，再把面试里没轮到的补跑一遍，先补屏幕上摆着代码的。到时限还没跑完的，照旧算没核对过。

    turns是还算数的各轮，撤回和改过口的不补。"""
    left = [one for turn_id, one in _left.pop(session_id, {}).items() if turn_id in turns]
    if left:
        async with db_manager.get_async_session_context() as db:
            every, functions = await _scope(db, left[0]["mission_id"], left[0]["material"])
        can = [one for one in left if _meant(functions, one, every)]
        for one in sorted(can, key=lambda o: not o["stage"].get("probe"))[:AFTER]:
            _start(one, spare=True)
    if running := _running(session_id):
        await asyncio.wait(running, timeout=CATCH_UP)


async def release() -> None:
    tasks = list(_tasks.values())
    _left.clear()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def _rows(db, session_id: str) -> list[tuple[LiveCheck, duel.Duel]]:
    found = await db.execute(select(LiveCheck, duel.Duel).join(duel.Duel, duel.Duel.id == LiveCheck.duel_id)
                             .where(LiveCheck.session_id == session_id, duel.visible()).order_by(LiveCheck.created_at))
    rows = [tuple(r) for r in found]
    for _, said in rows:
        relay.settle_stale(said)  # 服务重启时没跑完的不会再有结果，别一直等它
    return rows


async def _room(db, session_id: str) -> bool:
    """一次只跑一句，一场最多跑几句。前一句还没说出来也照样接，说不完的写进复盘。"""
    rows = await _rows(db, session_id)
    return len(rows) < TRIES and all(d.state != "running" for _, d in rows)


def brief(row: LiveCheck, said: duel.Duel, *, owed: bool = False, turn=None) -> dict | None:
    """能拿出来说的结论。说他不对的要先有人看过：真说错了照说，他没提到的特殊情形说成“大体是这样”，抠字眼、看不准、没看过的都不说。

    看过的人认定就在他说的那种情形里是反的，就不再说“大体是这样”，哪怕取证那边给的是大体对。"""
    found = settled(row, said, mixed=owed or bool(row.told_turn))
    if not found or found["kind"] == "holds":
        return found
    if found.get("quote") and _missing_input(turn or {}, found["quote"], _plainest(said.log["results"][found["part_id"]])):
        return None
    if row.fair == "wrong":
        return {**found, "kind": "fails"}
    return {**found, "kind": "partial"} if row.fair == "edge" else None


# 只有肯定地说次数、没有附带结果，才可能只是把初次请求也算了进去。
_COUNT_ONLY = re.compile(
    r"(?:(?:只要|如果|每当)?(?:请求|调用|连接|接口)?(?:失败|超时|出错|报错|异常)(?:了|时|后|的时候)?[，,]?)?"
    r"(?:就|都)?(?:会)?(?:自动|默认)?(?:最多)?(?:重试|再试|重发|重来)(?:了|过)?(?:最多)?(?:[0-9]+|[一二两三四五六七八九十])(?:次|遍|回)[。！!]?"
)


def agreement(row: LiveCheck, said: duel.Duel) -> dict | None:
    """复核说大意一致时，每一分句都得有记录支持。允许有正例的混合情形，或只差在第一次算不算重试。"""
    if row.fair != "same" or not (found := settled(row, said, mixed=True)):
        return None
    for part in said.log["results"].values():
        if part["kind"] in {"opinion", "holds"}:
            continue
        proof = part.get("proof")
        if part["kind"] == "ask" and proof and part.get("fits", 0) > 0:
            continue
        # 次数相合不能证明“没重试”或“重试后返回空”这样的另一层断言。
        if (part["kind"] in SHAKY and proof and _COUNT_ONLY.fullmatch("".join(part["text"].split()))
                and all(_same_count(part["text"], p) for p in proof)):
            continue
        return None
    return {**found, "kind": "holds", "text": plain(row.claim).rstrip("。"), "when": [], "observed": "", "scene": "", "outcome": ""}


def _moment(scene: str) -> str:
    """把情形收成“……的时候”。模型常写短成“的时”，念出来像漏了字。“每次都超时”里的时不是时候。"""
    scene = re.sub(r"的时$", "的时候", scene.replace("时侯", "时候"))
    return scene if not scene or re.search(r"(?:时候|[下中里后前内])$|(?<![超延定计限同])时$", scene) else scene.rstrip("的") + "的时候"


_BLANK = re.compile(r"(?:返回|产出)`?[\[({]*(?:(?:function|method|partial|coroutine|generator|async_generator|builtin_function_or_method|_lru_cache_wrapper)(?![\w.])|(?!None\b|True\b|False\b)[A-Z]\w*[a-z]\w*(?![\w.(]))")


def _unreadable(result: dict) -> bool:
    """记录里交回的是函数、类、生成器这类东西，看不出它会做什么。引擎那边已经不收这种记录，这里再把一道，存下来的旧结论也拦得住。"""
    texts = [p.get("text", "") for p in result.get("proof") or ()] + [r["text"] for c in result.get("records") or () for r in c["rows"] if r["real"]]
    return any(_BLANK.search(t) for t in texts)


def settled(row: LiveCheck, said: duel.Duel, *, mixed: bool = False) -> dict | None:
    """跑出来的结论。拆成几句时，有一句站不住就说那一句，全都站得住才算站得住。没有结论、或者结果看不出行为时返回None。

    mixed是他开口问过对不对的：有的情形和他说的一样、有的不一样，也算有结论。没问过的不拿这种去说他。"""
    found = {k: r for k, r in ((said.log or {}).get("results") or {}).items() if r["kind"] != "opinion"} if said.state == "done" else {}
    if mixed:
        found = {k: {**r, "kind": "partial"} if r["kind"] == "ask" and r.get("fits") and r.get("proof") else r for k, r in found.items()}
    bad = next((k for k, r in found.items() if r["kind"] in SHAKY and r.get("proof")), None)
    if not found or any(_unreadable(r) for r in found.values()) or not bad and any(r["kind"] != "holds" for r in found.values()):
        return None
    out = {"id": row.id, "type": "check", "duel_id": said.id, "board_id": said.board_id, "part_id": bad or next(iter(found)), "entry": row.entry,
           "altered": row.altered, "quote": row.quote, "turn_id": row.turn_id, "text": plain(row.claim).rstrip("。"), "scene": "", "outcome": ""}
    if bad is None:
        return {**out, "kind": "holds", "when": [], "observed": ""}
    proof = _plainest(found[bad])
    return {**out, "kind": found[bad]["kind"], **({"text": plain(found[bad]["text"]).rstrip("。")} if len(found) > 1 else {}),
            "when": [plain(c).rstrip("。") for c in proof["conditions"]], "observed": plain(_endless(proof["text"])).rstrip("。"),
            "scene": _moment(plain(row.scene)), "outcome": plain(row.outcome).replace("时侯", "时候").rstrip("。")}


_FAILING = re.compile(r"报错|出错|抛|异常|[A-Z]\w*(?:Error|Exception)")
_EMPTY = {"''": "空字符串", '""': "空字符串", "[]": "空列表", "{}": "空字典", "()": "空元组"}


def _plainly(found: dict) -> str:
    """照执行记录念。空的值念成字。他说会报错、其实没报错的，先把这一点说出来，不然听到最后才知道差在哪。"""
    when, seen = "，并且".join(found["when"]), found["observed"]
    if _FAILING.search(found["text"]) and not _FAILING.search(seen):
        seen = "没有报错，" + seen
    return re.sub(r"(是|返回)(''|\"\"|\[\]|\{\}|\(\))(?=[时，。、；]|$)", lambda m: m[1] + _EMPTY[m[2]], f"{when + '时，' if when else ''}{seen}")


def _seen(found: dict) -> str:
    middle = "大体是这样，不过有一种情形不一样：" if found["kind"] == "partial" else ""
    return middle + (f"{found['scene']}，{found['outcome']}" if found["outcome"] else _plainly(found))


_STAND_IN = re.compile(r"[a-z]_(?:result|item)\d*(?![A-Za-z0-9_])|返回'?[a-z_]+\d'?$")  # css_result1、order1这类替身的代号


def sayable(found: dict) -> bool:
    """念得出口才当面说。执行记录太长、带着替身的代号，又没有说成人话的，只写进复盘。"""
    return found["kind"] == "holds" or bool(found["outcome"]) or len(line := _plainly(found)) <= LONGEST and not _STAND_IN.search(line)


def simpler(found: dict, said=()) -> str:
    """那句核对结果他没听懂。先只摆情形和结果，问到具体哪一行；还没听懂，请他照着代码一步步走。照执行记录说，不交给模型改写。"""
    which = "看题目里改过的那一版，" if found["altered"] else ""
    case = f"{found['scene']}，{found['outcome']}" if found["outcome"] else _plainly(found)
    line = f"我说简单点，{which}就看这一种情形：{case}。这是代码里哪一行造成的？"
    return line if line not in said else f"那这样，{which}你从函数第一行往下走一遍，边走边说。还是刚才那种情形，走到哪一行结果就定了？"


NOW_ASKED = "再说你现在问的，"  # 先回他前面问的那句，再接着答他这会儿问的


def line_for(found: dict, *, asks: bool = True) -> str:
    """面试官说出口的话。对的只说一声，不对的只摆情形和结果，不说原因。asks为假时没工夫细聊，不请他找是哪一步。"""
    which = "把改过的那一版" if found["altered"] else ""
    if found["kind"] == "unsure":
        return f"你说的“{found['text']}”，{found['why']}，没跑出结论，先不算对，也不算错。"
    if found["kind"] == "holds":
        return (f"你刚才问“{found['text']}”对不对，我{which}真跑了一下，在试过的输入上确实是这样。" if found.get("asked")
                else f"刚才你说“{found['text']}”，我{which}跑了一下，在试过的输入上确实是这样。")
    opening = f"你刚才问“{found['text']}”对不对。" if found.get("asked") else f"回头说一句，刚才你说“{found['text']}”。"
    return f"{opening}我{which}真跑了一下，{_seen(found)}。" + ("你看看是哪一步让它这样的？" if asks else "")


def at_once(found: dict) -> str:
    """他问的那句之前已经跑过，当场就能回答。"""
    which = "把改过的那一版" if found["altered"] else ""
    return f"这句我{which}跑过了，在试过的输入上确实是这样。" if found["kind"] == "holds" else f"这句我{which}跑过了，和你说的不一样：{_seen(found)}。"


async def can_run(db, mission_id: str, material: dict, stage: dict, question: str, answer: str, projects: list[str], first: str = "") -> dict | None:
    """他说的这段话有没有能真跑一遍的代码。projects是投递里的各个项目。first是最初那道原题：提示、换说法、缩小之后的问句
    会带上“你会怎么做”，是在带他想，问的还是原题那件事。

    听得出是哪个函数就允许核对，另点名的原版用about绑定。听不出，把候选放在among里。没有就返回None。"""
    if stage["id"] not in HEARD or proposing(first or question):
        return None
    every, functions = await _scope(db, mission_id, material)
    scans = scans_of(material)
    if target := subject(every if stage.get("probe") else functions, stage, question, answer, scans, scan_id=material.get("scan_id")):
        if not any(_place(item) == _place(target) for item in functions):
            return None
        if stage.get("probe") and not target["altered"] and not target["after"]:
            # 排队期间目标若被停用，不再退回到屏幕上另一个函数。
            return {"about": {k: target[k] for k in ("scan_id", "path", "entry")}}
        return {}
    among = nearby(functions, stage, question, answer, scans, projects)
    return {"among": among} if among else None


def _unsettled(row, said, turn) -> str:
    """只说执行记录能确认的缺口，不把试跑的条件当成他说的。"""
    if not row:
        return "我这边没拿到这次调用的执行记录"
    if said.state != "done":
        return {"timeout": "核对超时了", "busy": "这次没排上", "connect": "核对时连接断了",
                "stopped": "核对中断了"}.get(getattr(said, "why", ""), "我这边没拿到完整的执行记录")
    for part in ((said.log or {}).get("results") or {}).values():
        if part["kind"] in {"opinion", "holds"}:
            continue
        if _unreadable(part):
            return "只拿到了返回的对象，看不出它接下来会做什么"
        if part.get("proof"):
            proof = _plainest(part)
            if missing := _missing_input(turn, row.quote, proof):
                return f"我这边缺{missing}时的执行记录"
            if proof["conditions"]:
                return f"只看“{plain(proof['conditions'][0])[:48]}”这组记录还不够"
    return f"我这边缺能验证这句话的{row.entry}调用记录"


def _reply_to(turn_id: str, rows: list[tuple], busy: bool, turn=None) -> dict | None:
    """他开口问过对不对的那句。还在跑就先等着，跑完一定给回话：站得住、站不住，或者直说没跑出结论。"""
    row, said = next(((c, d) for c, d in rows if c.turn_id == turn_id), (None, None))
    if busy or said is not None and said.state == "running":
        return None
    found = (brief(row, said, owed=True, turn=turn) or agreement(row, said)) if row else None
    if not found or not sayable(found):
        answer = (turn or {}).get("answer") or (turn or {}).get("control_text") or ""
        quote = row.quote if row and row.quote and row.quote in answer else next(reversed(guide.sentences(_said(answer))), "")
        text = plain(quote).strip(" 。")
        found = {"id": row.id if row else "", "type": "check", "kind": "unsure", "turn_id": turn_id, "altered": False,
                 "text": text if len(text) <= 52 else text[:51] + "…", "why": _unsettled(row, said, turn or {})}
    return {**found, "asked": True}


async def known(db, session_id: str, turn: dict) -> dict | None:
    """他现在问的那句已经有结论的话，直接拿来回答。改过口的，旧说法的结论不算。"""
    turn_id = turn["turn_id"]
    rows = [(c, d) for c, d in await _rows(db, session_id) if stands(c, {turn_id: turn})]
    found = _reply_to(turn_id, rows, (session_id, turn_id) in _tasks, turn)
    return found if found and found["kind"] != "unsure" else None


def _run(found: dict) -> tuple:
    """说的是哪一种情形、跑出来什么。"""
    return found["entry"], found["altered"], tuple(found["when"]), found["observed"]


async def _usable(db, rows, turns: dict[str, dict], owed, mission_id: str, material: dict) -> tuple[set[str], list[str]]:
    """还能拿出来说的核对，和还欠着他回话的那几轮。那一答停用、撤回、改过口，或者那段代码停用、撤回了，都不再提。"""
    good, debts = {c.id for c, _ in rows if stands(c, turns)}, [t for t in owed if t in turns and not turns[t].get("muted")]
    if good or debts:
        every, functions = await _scope(db, mission_id, material)
        left = {_place(f) for f in functions}
        if len(left) < len({_place(f) for f in every}):
            boards = {b.id: b for b in await db.scalars(select(duel.Board).where(duel.Board.id.in_({d.board_id for _, d in rows})))}
            good &= {c.id for c, d in rows if (b := boards.get(d.board_id)) and ((b.origin.get("refs") or [""])[0], b.origin.get("path"), c.entry) in left}
            # 还没跑就停用了的，看他说的是不是那段代码。
            asked = {t: subject(every, {"id": turns[t].get("stage_id")}, turns[t].get("question") or "", turns[t].get("answer") or "", scans_of(material)) for t in debts}
            debts = [t for t in debts if asked[t] is None or _place(asked[t]) in left]
    ran = {c.turn_id: c.id in good for c, _ in rows}
    return good, [t for t in debts if ran.get(t, "first_said" not in turns[t])]


async def standing(db, session_id: str, heard: list[dict], asking: set[str], replacing: str | None = None, owed: list[str] = (), *,
                   mission_id: str, material: dict) -> dict:
    """本轮用得上的：已有结论还没说的一句，和正等他找原因的一句。他改了口或撤回的不算，隔太久的不再回头提。

    heard是还算数的各轮，按先后排，叠过他在案卷里的选择。asking是现在这一问的题号，要过提示的话还有最初那一问的。
    owed是他问过对不对、还没回话的那几轮，先答这些。material是开场时冻结的那一份。"""
    turns = {t["turn_id"]: t for t in heard}
    order = list(turns)
    rows = [(c, d) for c, d in await _rows(db, session_id) if c.turn_id in turns]
    good, debts = await _usable(db, rows, turns, owed, mission_id, material)
    told = sum(bool(c.told_turn) and c.told_turn != replacing for c, _ in rows)
    late = {c.id for c, _ in rows if len(order) - 1 - order.index(c.turn_id) > LATE}
    # 同一种情形当面说过结果了，他之前还有一句也错在这儿，不再拿出来说第二遍，复盘里照写。
    known = {_run(b) for c, d in rows if c.told_turn and c.told_turn != replacing and (b := brief(c, d)) and b["when"]}
    ready = _reply_to(debts[0], rows, (session_id, debts[0]) in _tasks, turns[debts[0]]) if debts else None
    ready = ready or (None if told >= MOST else next((b for c, d in rows if c.id in good and (not c.told_turn or c.told_turn == replacing) and c.id not in late
                                                               and c.turn_id not in debts and (b := brief(c, d, turn=turns[c.turn_id])) and sayable(b) and _run(b) not in known), None))
    asked = next((b for c, d in rows if c.id in good and c.question_id and c.question_id in asking and c.told_turn != replacing
                  and (not c.answer_turn or c.answer_turn == replacing) and (b := brief(c, d, turn=turns[c.turn_id]))), None)
    if asked:
        board = await db.get(duel.Board, next(d.board_id for c, d in rows if c.id == asked["id"]))
        asked["code"] = (board.bench or {}).get("text", "") if board else ""
    return {"ready": ready, "asked": asked}


JUDGE = """面试官把候选人说的那段代码真的跑了一遍，结果和他说的不一样，请他找出是哪一步造成的。判断他这次说的原因。
right：他指出的那一步或那种写法确实能解释跑出来的结果，和代码一致。
wrong：他说的原因和代码不符，或者还坚持原来的说法。
unclear：没说原因、只说知道了、说不知道、答的是别的事。拿不准一律选unclear。
quote必须从他的回答里原样抄一段最能支持你判断的话，不改一个字。"""


def facts_for(found: dict) -> str:
    return "\n".join([f"他原来说：{found['text']}", f"跑出来的：{'，并且'.join(found['when'])}时，{found['observed']}", f"代码：\n{found.get('code', '')[:3000]}"])


async def commit(db, session_id: str, effects: dict, *, turn_id: str, next_question_id: str, replacing: str | None = None) -> None:
    """和本轮记录同一事务写回。调用方提交。"""
    rows = {c.id: c for c in await db.scalars(select(LiveCheck).where(LiveCheck.session_id == session_id).with_for_update())}
    for row in rows.values() if replacing else ():
        if row.turn_id == replacing:
            await _drop(db, [row])  # 只听了半句，按说完整的话重新听
        if row.told_turn == replacing:
            row.told_turn = row.question_id = ""
        if row.answer_turn == replacing:
            row.answer_turn = row.verdict = row.said = ""
    if (mark := effects.get("judged")) and mark["type"] == "check" and (row := rows.get(mark["id"])):
        row.answer_turn, row.verdict, row.said = turn_id, mark["verdict"], mark["quote"]
    if (mark := effects.get("told")) and (row := rows.get(mark["id"])):
        row.told_turn, row.question_id = turn_id, next_question_id if mark["asks"] else ""


async def asking(db, session_id: str, question_id: str) -> bool:
    return bool(question_id) and await db.scalar(select(LiveCheck.id).where(LiveCheck.session_id == session_id, LiveCheck.question_id == question_id)) is not None


async def view(db, user_id: int, mission_id: str, session_id: str) -> dict:
    """面试间旁边那一小行：正在跑哪一句。结论由面试官说出来之后才给。"""
    from proofpilot.domain import casefile

    out, choices = [], await casefile.choices_for(db, mission_id)
    for row, said in await _rows(db, session_id):
        if row.user_id != user_id or row.mission_id != mission_id or row.fair == "plan" and not row.told_turn:
            continue  # 后来看出他说的是打算怎么改，跑出什么都说明不了，不当成“没跑出结论”摆出来
        state, text = casefile.ruling(choices, row.turn_id)
        if state != "on" or text and row.quote not in text:
            continue  # 那一答他收回了，或者改过以后没有这句了
        found = brief(row, said)
        weighing = not found and not row.fair and (session_id, row.turn_id) in _tasks and settled(row, said) is not None  # 正看是不是抠字眼
        state = "told" if row.told_turn else "running" if said.state == "running" or weighing else "done" if found else "quiet"
        out.append({"id": row.id, "text": plain(row.claim), "entry": row.entry, "altered": row.altered, "turn_id": row.turn_id, "state": state,
                    **({k: found[k] for k in ("kind", "when", "observed", "scene", "outcome", "duel_id", "board_id")} if state == "told" and found else {})})
    return {"items": out, "listening": bool(_running(session_id)), "most": MOST}


def reason(row: LiveCheck, turns: dict[str, dict]) -> dict:
    """他后来怎么解释的。解释原因的那一答停用、撤回，或者更正以后没有那句了，就当没解释过。"""
    turn = turns.get(row.answer_turn) or {}
    kept = turn and not turn.get("muted") and ("first_said" not in turn or bool(row.said) and row.said in turn["answer"])
    if not kept:
        return {"answer_turn": "", "verdict": "", "said": "", "assisted": False}
    return {"answer_turn": row.answer_turn, "verdict": row.verdict, "said": row.said,
            "assisted": bool(turn.get("assisted") or (turn.get("review") or {}).get("hint"))}


def review_line(found: dict) -> str:
    """案卷和笔记都跟着被核对的那一答写，找原因时给的提示另算。"""
    head = f"当场跑过{'（题目里改过的那一版）' if found['altered'] else ''}：他说“{found['text']}”，实际"
    if found["kind"] == "holds":
        return head + "试过的输入都与这句话相符。"
    when = "，并且".join(found["when"])
    where = f"{found['scene']}，{found['outcome']}" if found["outcome"] else f"{when + '时，' if when else ''}{found['observed']}"
    where = where if len(where) <= 400 else where[:400] + "……"
    line = f"{head}{'大体是这样，有一种情形不一样' if found['kind'] == 'partial' else '不是这样'}：{where}。"
    if found["verdict"] == "right":
        line += "他在提示后指对了是哪一步。" if found["assisted"] else "他后来自己指对了是哪一步。"
    return line


def stands(row: LiveCheck, turns: dict[str, dict]) -> bool:
    """核对的那句他还认不认。那一答停用、撤回了，或者更正以后没有这句了，就不再拿来说。turns按编号查，由casefile.spoken叠过他的选择。"""
    turn = turns.get(row.turn_id) or {}
    return not turn.get("muted") and ("first_said" not in turn or row.quote in turn["answer"])


async def report(db, session_id: str, turns: list[dict], *, outdated: bool = False, for_review: bool = False) -> list[dict]:
    """复盘里的一节。面试里没来得及说的也列出来，本人定过范围的按最新结论。跑的那段代码停用、撤回了，这一条也不留。

    outdated是给他自己看的：他改过口、按旧说法跑的也列，写明来历。
    for_review给讲评取依据，不用旧说法，补上大意一致和没跑出结论的记录。"""
    from proofpilot.domain import casefile

    out, extra = [], []
    by_id, rows = {t["turn_id"]: t for t in turns}, await _rows(db, session_id)
    as_said = {key: {k: v for k, v in t.items() if k != "first_said"} for key, t in by_id.items()}
    plan = await db.scalar(select(Record.data).where(Record.kind == "interview_plan", Record.mission_id == rows[0][0].mission_id,
                                                     Record.data["session_id"].as_string() == session_id)) if rows else None
    good = (await _usable(db, rows, as_said, (), rows[0][0].mission_id, plan["material"]))[0] if plan else {c.id for c, _ in rows}
    for row, said in rows:
        old = not stands(row, by_id)
        if row.id not in good or not stands(row, as_said) or old and (for_review or not outdated):
            continue
        if found := brief(row, said, turn=by_id.get(row.turn_id)) or (outdated and agreement(row, said)):
            out.append({**{k: v for k, v in found.items() if k != "type"},
                        "told": bool(row.told_turn), **reason(row, by_id), **({"basis_note": casefile.OLD_WORDS} if old else {})})
        elif for_review and said.state != "running":
            extra.append({"id": row.id, "turn_id": row.turn_id, "quote": row.quote, "kind": "holds" if agreement(row, said) else "unsure"})
    return out + extra


async def _drop(db, rows: list[LiveCheck]) -> None:
    """核对是从回答里来的，回答不算数了，它在对质里留下的那句也一起删。"""
    duels = [r.duel_id for r in rows]
    await db.execute(delete(beliefs.Belief).where(beliefs.Belief.duel_id.in_(duels)))
    await db.execute(delete(LiveCheck).where(LiveCheck.id.in_([r.id for r in rows])))
    await db.execute(delete(duel.Duel).where(duel.Duel.id.in_(duels)))


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """回答删掉或材料撤回之后，由它引出的核对一起删，还没跑的也不再跑。"""
    _let_go(refs)
    rows = list(await db.execute(select(LiveCheck, duel.Board.origin).outerjoin(duel.Duel, duel.Duel.id == LiveCheck.duel_id)
                                 .outerjoin(duel.Board, duel.Board.id == duel.Duel.board_id).where(LiveCheck.mission_id == mission_id)))
    gone = [c for c, origin in rows if c.turn_id in refs or set((origin or {}).get("refs", ())) & refs]
    if gone:
        await _drop(db, gone)
    return len(gone)
