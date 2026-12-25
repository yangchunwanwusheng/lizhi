"""备课：开场后趁本人自我介绍，读一遍案卷，给后面每个环节备好第一问、为什么问、接下来想弄清什么。

备课员只写草稿。依据在不在材料里、有没有替他编经历、几个环节撞没撞车，都在这里逐条核对，没过的那条照旧用原来的题面。
进环节时才定下用哪一句，定下来写进场次快照，之后不再变。材料撤回或分工更正以后，依赖它的那一条不再用。
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from time import perf_counter

from sqlalchemy import JSON, Column, DateTime, Float, ForeignKey, Integer, String, delete, select

from proofpilot.core.config import get_settings
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import Base, db_manager
from proofpilot.domain import interview_catalog, relay, turn_rules
from proofpilot.domain.interview_modules import suits
from proofpilot.domain.repository import records_for

FIXED = {"project", "code", "vibe"}  # 题面已经定死，只补为什么问和想弄清的事
UNPREPARED = {"intro", "questions"}
LONGEST, AIM = 60, 40  # 一句问话、一件想弄清的事最多多少字
ROUNDS = 2  # 写错两次就算了
# 每个环节的第一问只能从这几类材料里长出来
GROUNDS = {
    "resume": {"project"}, "knowledge": {"job"}, "design": {"job"}, "industry": {"job", "project"},
    "match": {"job", "project", "person"},
}
_tasks: dict[str, asyncio.Task] = {}

_HAN = re.compile(r"[一-鿿]")
_LATIN = re.compile(r"[A-Za-z][A-Za-z0-9_+#.]*")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_SUPPOSED = re.compile(r"如果|假如|假设|要是|万一|假定|设想")
_ASKS = re.compile(r"怎么|怎样|如何|为什么|什么|哪|多少|几[个次种步]|吗|呢|是否|有没有|是不是|谁")
_STIFF = re.compile(r"请(?:阐述|简述|描述|论述|说明|详细)|谈谈你对|如何看待|赋能|`")
_DANGLING = re.compile(r"这(?:个问题|件事|个系统|套系统|(?:个|套)?架构|套方案|种情况)")  # 第一句前面没有别的话
_PEOPLE = re.compile(r"同事|队友|同学|导师|老师|业务方|产品经理|客户")
_USUAL = re.compile(r"通常|一般|往往|常常|平时")
_PEERS = re.compile(r"同事|队友|同学|搭档")
_TOGETHER = re.compile(r"同事|队友|同学|搭档|团队|小组|组里|一起|协作|配合|合作|分工")
_DISPUTE = re.compile(r"异议|意见|分歧|不同意|不认可|坚持|反对|看法不")
_CALLED = {"业务方": "业务", "产品经理": "产品", "客户": "客户|用户", "导师": "导师|老师", "老师": "导师|老师"}  # 材料里换个叫法也算写过
_MOTIVE = re.compile(r"为什么(?:会)?(?:想|选|考虑|愿意)|想来|往这|打动|看中|动心|最想")
_BETWEEN = re.compile(r"业务方|客户|用户|老板|领导|别人|对方|(?:跟|和)[他她](?:们)?(?:聊|谈|说|商量|解释)|商量|劝")
_MARKING = re.compile(r"考[察查]|验证|是否真|真懂|排除|排查|价值观|求职动机|匹配度|契合|题面|无需")  # 理由要当面说得出口，不是打分表
_ABOUT_HIM = re.compile(r"你(?!会|觉得|打算|想|准备|更|最|怎么|如何|先|来)|当时|那次")
# 他自己说想聊、最看重的那一处
_STRESS = re.compile(
    r"最(?:想|愿意)(?:讲|说|聊|谈)|重点(?:想)?(?:讲|说|聊|介绍)|主要想(?:讲|说|聊)|想多(?:讲|说|聊)"
    r"|最(?:有成就感|自豪|满意|拿得出手|能代表|花时间|花精力|难忘)|印象最深|花(?:了)?(?:的)?(?:时间|精力|功夫)最多")


class PrepNote(Base):
    """一场的备课。只存通过核对的条目，和没用上的那几条是因为什么。"""

    __tablename__ = "proofpilot_prep_notes"
    session_id = Column(String(32), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    state = Column(String(8), nullable=False, default="running")
    notes = Column(JSON, nullable=False, default=list)
    dropped = Column(JSON, nullable=False, default=list)
    chosen = Column(JSON, nullable=False, default=dict)  # 本人开场时点选的项目
    refs = Column(JSON, nullable=False, default=list)  # 依赖的原记录
    seconds = Column(Float, nullable=False, default=0.0)  # 从开场到这一版备好用了多久
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


@dataclass(frozen=True)
class Piece:
    """一份能引用的材料。编号用案卷里的条目编号，撤回或更正后重新核对就找不到原话了。"""

    id: str
    kind: str
    title: str
    text: str
    project_id: str | None = None


@dataclass(frozen=True)
class Desk:
    """备课桌：这一场此刻还能用的材料，和每个环节能用哪几份。纯数据。"""

    pieces: tuple[Piece, ...] = ()
    stages: tuple[dict, ...] = ()
    terms: dict = field(default_factory=dict)  # 每个项目独有的词
    source: str | None = None  # 源码环节用的项目
    spare: bool = False  # 除了源码那个，还有别的项目可聊
    names: dict = field(default_factory=dict)

    def piece(self, item_id):
        return next((p for p in self.pieces if p.id == item_id), None)

    def known(self, piece) -> str:
        """问这份材料时，哪些话算有出处。问项目只认这个项目自己的材料。"""
        mine = (lambda p: p.project_id == piece.project_id or p.kind == "cv") if piece.project_id else (lambda p: p.kind != "code")
        return "\n".join(f"{p.title}\n{p.text}" for p in self.pieces if mine(p))


# ---------------------------------------------------------------- 摆材料


def lay_out(case, plan: dict, chosen: dict | None = None) -> Desk:
    """把案卷里可用的条目摆好，再按环节分配。各环节用哪个项目由这里定，不靠模型自觉。"""
    from proofpilot.domain import casefile  # 案卷要用复盘，复盘要用现场对话，现场对话要用这里

    catalog = interview_catalog.catalog_for(case.plan, case.turns, plan.get("session_id"))
    mine = {p.project_id: p for p in catalog.projects if p.ownership == "confirmed" and p.contribution.strip()}
    pieces: list[Piece] = []
    for item in case.items:
        if item.state != "on" or not item.text.strip():
            continue
        head = item.id.partition(":")[0]
        if head == "job":
            pieces.append(Piece(item.id, "job", item.title, item.text[:2000]))
        elif head == "project" and (entry := mine.get(item.project_id)):
            lines = [entry.contribution, entry.result and f"结果：{entry.result}", entry.stack and f"用到：{entry.stack}"]
            pieces.append(Piece(item.id, "project", f"你的项目「{entry.name}」", "\n".join(filter(None, lines))[:2000], item.project_id))
        elif head == "limit" and item.project_id in mine:
            pieces.append(Piece(item.id, "limit", item.title, item.text[:600], item.project_id))
        elif head == "code" and item.project_id in mine and sum(p.kind == "code" and p.project_id == item.project_id for p in pieces) < 2:
            pieces.append(Piece(item.id, "code", f"{mine[item.project_id].name}的代码 {item.title}", item.text[:700], item.project_id))
        elif head == "resume":
            pieces.append(Piece(item.id, "cv", item.title, item.text[:600]))
        elif head in {"past", "gap"} and item.say and sum(p.kind == "past" for p in pieces) < 4:
            # 往期那一问是面试官说的，不能当成他讲过的事。
            pieces.append(Piece(item.id, "past", "往期面试", item.say.split(casefile._REPLIED, 1)[-1][:400]))
        elif head in {"note", "coach"}:
            pieces.append(Piece(item.id, "person", "本人想多聊的", item.text[:300]))
        elif head == "approach":
            pieces.append(Piece(item.id, "person", "怎么面他更合适", item.text[:200]))
    planned = [s for s in plan["stages"][1:] if s["id"] not in UNPREPARED]
    source = next((s.get("project_id") for s in plan["stages"] if s["id"] == "project"), None)
    others = [key for key in mine if key != source]
    stages = []
    for stage in planned:
        key, picked = stage["id"], (chosen or {}).get(stage["id"])
        if key == "project" and (probe := stage.get("probe")):
            pieces.append(Piece("probe", "code", "源码环节的题面", f"{stage['opening']}\n{(probe.get('before_code') or '')[:900]}", stage.get("project_id")))
        if key in FIXED:
            use = [p.id for p in pieces if p.kind != "limit"]
        else:
            use = [p.id for p in pieces if p.kind in GROUNDS.get(key, ())]
        hint = ""
        if key == "resume":
            wanted = [picked] if picked in mine else others or list(mine)
            use = [i for i in use if i.removeprefix("project:") in wanted]
            hint = "源码环节也在聊这个项目，这里问代码以外的事" if source in wanted else ""
        elif others and source and key not in FIXED:
            use = [i for i in use if i != f"project:{source}"]
        # 只有一个公司名，问不出具体的事。
        if key in {"knowledge", "match", "design"} and (narrow := [i for i in use if i != "job:company"]):
            use = narrow
        if use:
            stages.append({"id": key, "title": stage["title"], "minutes": stage["minutes"], "fixed": key in FIXED, "use": use, "hint": hint})
    return Desk(tuple(pieces), tuple(stages), turn_rules.project_terms(catalog), source, bool(others),
                {key: entry.name for key, entry in mine.items()})


# ---------------------------------------------------------------- 逐条核对


def _words(text: str) -> set[str]:
    return {run[i:i + 2] for run in re.findall(r"[一-鿿]+", text) for i in range(len(run) - 1)}


def _topics(text: str) -> set[str]:
    """去掉人称和虚词，剩下的才算在说什么事。"""
    return {w for w in _words(text) if not re.search(r"[你我他她的了是在把被就都也和与那这个怎么什如果会]", w)}


def _loose(text: str, known: str) -> list[str]:
    """数字和英文名词里，材料没出现过的。"""
    folded, numbers = known.casefold(), set(_NUMBER.findall(known))
    return [w for w in _LATIN.findall(text) if w.casefold().rstrip(".") not in folded] + [n for n in _NUMBER.findall(text) if n not in numbers]


def _presumed(question: str, known: str, *, scene: bool) -> str:
    """问题里当成事实说出来、材料却没写过的那半句。假设出来的情形不算。"""
    seen = _words(known)
    for clause in re.split(r"[，,。；;：:？?！!]", question):
        if _SUPPOSED.search(clause):
            return ""  # 从这里往后都是假设
        if _USUAL.search(clause) or re.search(r"(?:时|的时候)$", clause) and not re.search(r"[了过]|当时|那次", clause):
            continue  # 说的是一般情形，不是说他经历过
        words = _topics(clause)
        if not words or _ASKS.search(clause) or scene and not _ABOUT_HIM.search(clause):
            continue
        if len(words - seen) > len(words) / 2:
            return clause
    return ""


def _about_him(line: str, known: str, supposed: bool) -> str:
    """动机与协作的第一问：问他这个人。没有真和谁共过事的材料，就问为什么想来，不设想一场争执。"""
    if _LATIN.search(line) or _NUMBER.search(line):
        return "这个环节不出现技术名词和数字"
    if supposed and re.search(r"当时|那次|当初|你(?:们)?是怎么", line):
        return "前半句是设想，后半句又当真事问。二选一"
    if who := next((w for w in _PEOPLE.findall(line) if not (_TOGETHER.search(known) if _PEERS.fullmatch(w) else re.search(_CALLED[w], known))), ""):
        return f"材料里没写过他和{who}打交道。换成材料里写了的人，或者改问他为什么想来做这件事"
    asking = next((c for c in reversed(re.split(r"[，,。；;]", line)) if _ASKS.search(c)), line)
    if not (suits("match", asking) or _BETWEEN.search(asking) or _MOTIVE.search(asking) or _DISPUTE.search(line)):
        return "没问到他这个人：为什么想来、看重什么，或者和材料里写了的那个人意见不一致时怎么沟通"
    return ""


def _new_scene(line: str) -> str:
    """系统设计的第一问：摆一个新情形，请他当场设计。"""
    if line.count("设计") > 1:
        return "“设计”说了两遍。前半句直接说谁在用、难在哪，最后问一次怎么设计"
    if re.search(r"你(?:们)?(?:的|那套|这套)(?:系统|架构|方案)", line):
        return "像在问他做过的旧系统，这里要摆一个新情形"
    if not re.search(r"怎么|怎样|如何", line):
        return "像在考概念。要请他说怎么设计"
    return ""


def check(note: dict, desk: Desk, stage: dict, taken=()) -> str:
    """这一条能不能用。能用返回空串，不能用返回说给备课员听的原因。"""
    piece = desk.piece(note["item"])
    if piece is None or piece.id not in stage["use"]:
        return "依据不在这个环节可用的材料里，只能从列出的可用编号里选"
    if len(turn_rules.flat(note["quote"])) < 4 or not turn_rules.quoted(note["quote"], [piece.text]):
        return "quote在那份材料里逐字找不到"
    if stage["fixed"]:
        return ""
    line, known = note["question"], desk.known(piece)
    supposed = bool(_SUPPOSED.search(line))
    if len(_HAN.findall(line)) > LONGEST or len(line) > LONGEST * 1.5:
        return f"太长了，要在{LONGEST}个汉字以内"
    if len(re.findall(r"[？?]", line)) != 1 or line[-1] not in "？?":
        return "要正好一个问号，放在最后"
    if sum(bool(_ASKS.search(c)) for c in re.split(r"[，,。；;？?]", line) if not _SUPPOSED.search(c)) > 1 or re.search(r"(?:以及|还有|并且|同时)[^，。？]{0,12}(?:怎么|为什么|什么|哪)", line):
        return "一问里问了两件事"
    if (vague := _DANGLING.search(line)) and not re.search(r"[，。]", line[:vague.start()]):
        return f"“{vague[0]}”没说清指什么，这是进来的第一句"
    if _STIFF.search(line):
        return "不像当面说的话"
    if loose := _loose(line, known if not (supposed and stage["id"] == "design") else known + " ".join(_NUMBER.findall(line))):
        return "材料里没有：" + "、".join(loose[:3])
    # 问人的话里“冲突”“标准”这类词哪个项目都可能有，不拿来判断串没串项目。
    foreign = {w for key, words in desk.terms.items() if key != piece.project_id for w in words} if piece.project_id and stage["id"] != "match" else ()
    # 从岗位要求设想的场景本来就不是他做过的事，说到“你”头上才逐词查出处。
    if (piece.project_id or _ABOUT_HIM.search(line)) and turn_rules.unfounded(line, known, foreign, known):
        return "把他没写过的事说成做过，或者串到了别的项目"
    if clause := _presumed(line, known, scene=not piece.project_id):
        return f"“{clause}”和材料里的说法对不上，要么照抄材料里的原词，要么用“如果”开头"
    if desk.source and desk.spare and piece.project_id is None and desk.names.get(desk.source, "\0") in line:
        return "源码环节已经在聊这个项目，换一个"
    if stage["id"] == "match" and (why := _about_him(line, known, supposed)):
        return why
    if stage["id"] == "design" and (why := _new_scene(line)):
        return why
    if turn_rules.rehashes(line, [t["question"] for t in taken if t["question"]], 0.5):
        return "和别的环节问的差不多"
    mark = turn_rules.flat(note["quote"])
    # 招聘信息有时就一句话，引同一句不要紧，问的还是同一处才算重复。
    if any((mark in (other := turn_rules.flat(t["quote"])) or other in mark) and len(_topics(line) & _topics(t["question"])) >= 3 for t in taken):
        return "和别的环节问的是同一处，换一个侧面"
    return ""


def tidy(draft: dict, desk: Desk, numbers: dict, stage: dict) -> dict:
    """整理一条草稿。给本人看的理由和给面试官看的方向，说走了样的单独去掉，不牵连第一问。"""
    piece = desk.piece(numbers.get(str(draft.get("source", "")).strip(), ""))
    everything = "\n".join(f"{p.title}\n{p.text}" for p in desk.pieces)
    quote = str(draft.get("quote", "")).strip().strip("“”\"「」")[:200]
    reason = str(draft.get("reason", "")).strip().rstrip("。")
    if len(reason) > 60 or re.search(r"\bm\d", reason) or _MARKING.search(reason) or _loose(reason, everything):
        reason = ""
    aims = [a for a in (str(x).strip().rstrip("。；;") for x in draft.get("aims") or ()) if a and len(a) <= AIM and not _loose(a, everything)]
    return {
        "stage": stage["id"], "question": "" if stage["fixed"] else re.sub(r"[“”「」『』]", "", str(draft.get("question", ""))).strip(), "quote": quote,
        "item": piece.id if piece else "", "title": piece.title if piece else "", "reason": reason, "aims": aims[:2],
        "project_id": piece.project_id if piece else None,
    }


# ---------------------------------------------------------------- 后台写


async def _ask(desk: Desk, stages: list[dict], again: list[dict]) -> tuple[list[dict], dict]:
    settings = get_settings()
    numbers = {p.id: f"m{n}" for n, p in enumerate(desk.pieces, 1)}
    async with relay._client() as client:
        reply = await client.post(
            settings.jiuwen_url + "/prep-notes", timeout=58, headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"},
            json={"materials": [{"id": numbers[p.id], "title": p.title[:120], "text": p.text} for p in desk.pieces],
                  "stages": [{**s, "use": [numbers[i] for i in s["use"]]} for s in stages], "again": again})
        reply.raise_for_status()
        return reply.json()["notes"], {short: key for key, short in numbers.items()}


async def draft(desk: Desk, keep=None) -> tuple[list[dict], list[dict]]:
    """写一遍，没过的带着原因重写一次。每一遍过了的先交给keep存下，不等后面的。"""
    good: list[dict] = []
    dropped: list[dict] = []
    for turn in range(ROUNDS):
        want = [s for s in desk.stages if s["id"] not in {n["stage"] for n in good}]
        if not want:
            break
        try:
            written, numbers = await _ask(desk, want, [{k: d[k][:200] for k in ("stage", "question", "why")} for d in dropped])
        except Exception:
            if not turn:
                raise
            break  # 重写没成，前一遍过了的照用
        dropped = []
        for stage in want:
            found = next((n for n in written if n.get("stage") == stage["id"]), None)
            note = tidy(found, desk, numbers, stage) if found else {"question": ""}
            if why := check(note, desk, stage, good) if found else "漏写了":
                dropped.append({"stage": stage["id"], "question": note["question"], "why": why})
            else:
                good.append(note)
        if keep:
            await keep(good, dropped)
    return good, dropped


def begin(user_id: int, mission_id: str, session_id: str, plan: dict, *, chosen=None, skip=()) -> None:
    """开场存好之后去后台备课，不占他的时间。英文场和没接模型时不备。"""
    if (not plan.get("live") or not get_settings().jiuwen_configured or plan["profile"].get("language") == "en"
            or not any(s["id"] not in UNPREPARED for s in plan["stages"][1:])):
        return
    task = asyncio.create_task(_prepare(user_id, mission_id, session_id, chosen or {}, frozenset(skip)))
    _tasks[session_id] = task
    task.add_done_callback(lambda _: _tasks.pop(session_id, None))


async def _prepare(user_id, mission_id, session_id, chosen, skip) -> None:
    from proofpilot.domain import casefile

    started = perf_counter()
    try:
        async with db_manager.get_async_session_context() as db:
            records = await records_for(db, mission_id)
            row = next(r for r in records if r.kind == "interview_plan" and r.data.get("session_id") == session_id)
            plan, plan_id = row.data, row.id
            case = await casefile.open_case(db, user_id, mission_id, plan, records, [])
            by_stage = {s["id"]: s.get("project_id") for s in plan["stages"]}
            chosen = {key: by_stage.get(key) for key in chosen}
            desk = lay_out(case, plan, chosen)
            desk = Desk(desk.pieces, tuple(s for s in desk.stages if s["id"] not in skip), desk.terms, desk.source, desk.spare, desk.names)
            used = {p.id for p in desk.pieces}
            refs = {plan_id, plan["material"].get("dossier_id"), plan["material"].get("scan_id"), *(r for i in case.items if i.id in used for r in i.refs)}
            db.add(PrepNote(session_id=session_id, user_id=user_id, mission_id=mission_id, chosen=chosen, refs=sorted(filter(None, refs))))
            await db.commit()

        async def keep(good, dropped):
            await relay.save(PrepNote, session_id, notes=list(good), dropped=list(dropped), seconds=round(perf_counter() - started, 1))

        await draft(desk, keep)
        await relay.save(PrepNote, session_id, state="done")
    except Exception as exc:  # noqa: BLE001 没备成就用原来的题面。只记类别，材料不进日志
        logging.getLogger(__name__).warning("这一场没有备好课 (%s)", type(exc).__name__)
        try:
            await relay.save(PrepNote, session_id, state="failed")
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 记录已经删掉，不用再标
            pass


async def release() -> None:
    tasks = list(_tasks.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """原记录删掉或材料撤回后，从它写出来的备课整份删掉。"""
    gone = [r.session_id for r in await db.scalars(select(PrepNote).where(PrepNote.mission_id == mission_id)) if set(r.refs or ()) & refs]
    if gone:
        await db.execute(delete(PrepNote).where(PrepNote.session_id.in_(gone)))
    return len(gone)


# ---------------------------------------------------------------- 面试时取用


@dataclass(frozen=True)
class Ready:
    """这一轮能用的备课：本环节想弄清的事，和下一环节的第一问。都是此刻重新核对过的。"""

    here: dict | None = None
    next: dict | None = None
    held: str = ""  # 下一环节以前进过，当时定下的那一句
    source: str | None = None
    terms: dict = field(default_factory=dict)
    names: dict = field(default_factory=dict)


async def ready(db, plan: dict, clock: dict, case) -> Ready:
    row = await db.get(PrepNote, plan["session_id"])
    index, stages, held = clock["stage_index"], plan["stages"], clock.get("prep") or {}
    here = stages[index]["id"]
    ahead = stages[index + 1]["id"] if index + 1 < len(stages) else ""
    entered = held.get(ahead) or {}
    # 备好以后他停用、撤回了那个项目，或者那句引了不算数的话，就不再照着问。
    off = [i.title for i in case.items if i.kind == "project" and i.state in {"muted", "withdrawn"} and i.title]

    def stale(line):
        return case.veil.quotes(line) or any(name in line for name in off)
    if stale(entered.get("question") or ""):
        entered = {}
    if row is None:
        return Ready(held=entered.get("question", ""))
    desk = lay_out(case, plan, row.chosen)
    layout = {s["id"]: s for s in desk.stages}
    good = {n["stage"]: n for n in row.notes if n["stage"] in layout and not check(n, desk, layout[n["stage"]]) and not stale(n["question"] or "")}
    # 用的不是备好的那句，备课时想弄清的事也就对不上了。
    now = good.get(here) if here in FIXED or (held.get(here) or {}).get("noted") else None
    coming = good.get(ahead)
    if entered.get("noted") and not coming:
        entered = {}  # 当时那句依赖的材料已经撤回或更正
    if entered and not entered.get("noted") and ahead not in FIXED:
        coming = None
    # 前面顺着聊已经问到的，进环节时不再问一遍。
    asked = [q for t in case.turns if t.get("session_id") == plan["session_id"] and not t.get("retracted")
             for q in (t.get("question"), t.get("followup_question")) if q]
    if coming and not entered and coming["question"] and any(
            coming["question"] in q or turn_rules.rehashes(coming["question"], [q]) for q in asked):
        coming = None
    return Ready(now, coming, entered.get("question", ""), desk.source, desk.terms, desk.names)


def stressed(ready_: Ready, plan: dict, index: int, turns, stage: dict, said: str) -> tuple[str, str | None]:
    """自我介绍里他自己强调想聊的那一处，以及它属于哪个项目。只影响介绍之后第一个不看题面的环节。"""
    between = plan["stages"][:index + 1]
    if between[0]["id"] != "intro" or any(s["id"] not in FIXED for s in between[1:]):
        return "", None
    spoken = [t.get("answer") or "" for t in turns if t.get("session_id") == plan["session_id"] and t.get("stage_id") == "intro"
              and not t.get("retracted") and not t.get("control")]
    if stage["id"] == "intro":
        spoken.append(said)
    clause = next((s.strip() for text in reversed(spoken) for s in re.findall(r"[^。！？!?\n]+", text) if _STRESS.search(s)), "")
    if not clause:
        return "", None
    hits = {key: len({w for w in words if w in clause.casefold()}) + 3 * (re.sub(r"[（(].*", "", ready_.names.get(key, "\0")).strip() in clause)
            for key, words in ready_.terms.items()}
    top = max(hits, key=hits.get, default=None)
    project = top if top and hits[top] >= 2 else None
    note = ready_.next
    if project and project == ready_.source and any(s["id"] == "project" for s in between):
        return "", None  # 源码环节刚聊完它
    if note and (project and project == note["project_id"] or _words(note["quote"]) & _words(_STRESS.sub("", clause)) and not project):
        return "", None  # 备好的那句问的就是这件事
    return clause[:80], project


def _covered(plan: dict, turns, said: str, line: str) -> bool:
    """备好的这一问，前面是不是已经问过、他也答过了。自我介绍那一问不算：介绍里带到，不等于细问过。"""
    rows = [t for t in turns if t.get("session_id") == plan["session_id"] and not t.get("retracted")]
    pairs = [(t.get("question") or "", t.get("answer") or "") for t in rows if t.get("question") != plan["stages"][0].get("opening")]
    if rows:
        pairs.append((rows[-1].get("followup_question") or "", said))
    return turn_rules.covered(line, pairs)


def dress(plan: dict, stage: dict, pace: dict, turns=(), said: str = "") -> tuple[dict, dict]:
    """把备课放到这一轮用的计划上，不改冻结的那一份。"""
    ready_ = pace.get("prep")
    if ready_ is None:
        return plan, stage
    if ready_.here:
        # 备课时已经按岗位选过方向，原先按关键词配的考察目标不再叠加，免得两头拉扯。
        stage = {**{k: v for k, v in stage.items() if k != "objective_ref"}, "prep": {"aims": ready_.here["aims"], "scene": stage["id"] == "design"}}
    index, stages = pace["index"], list(plan["stages"])
    if index + 1 < len(stages) and stages[index + 1]["id"] not in UNPREPARED | FIXED:
        following, clause, project = stages[index + 1], "", None
        if not ready_.held:
            clause, project = stressed(ready_, plan, index, turns, stage, said)
        line = ready_.held or (ready_.next or {}).get("question", "")
        if not ready_.held and _covered(plan, turns, said, line):
            line = ""
        if line or clause:
            stages[index + 1] = {**following, "opening": line or following["opening"],
                                 "prep": {"line": line, "own": clause, "project_id": project, "noted": bool(ready_.next) and line == ready_.next["question"]}}
    return {**plan, "stages": stages}, stage


def brief(stage: dict, following: dict | None, actions) -> str:
    """拼进面试官本轮要求的一小段：本环节想弄清什么，下一环节怎么开口。"""
    out = ""
    if aims := (stage.get("prep") or {}).get("aims"):
        out += f"这个环节还想弄清：{'；'.join(aims)}。顺着他的话问到就行，别照着念，弄清了就换。"
    if (stage.get("prep") or {}).get("scene"):
        out += "这里是请他现场设计，沿着他刚说的方案追问，不拉回做过的项目。"
    ahead = (following or {}).get("prep") or {}
    if "next" in actions and ahead.get("own"):
        out += f"他介绍自己时说过想聊的：“{ahead['own']}”。转场后第一问就从这里问起，只问他讲过的事。"
    elif "next" in actions and ahead.get("line"):
        # 不把那句话给他看：看见了就会提前在这个环节问掉。选next时由后端接上。
        out += "下一环节的第一问已经备好，选next时会直接接上，把bridge写好就行。留在这个环节就只问这个环节的事。"
    return out


def open_to(following: dict, line: str) -> bool:
    """现场写的第一问能不能盖过备好的那句。只有接着他自己强调的那件事问才行。"""
    ahead = following.get("prep")
    if not ahead:
        return True
    return bool(ahead.get("own") and _words(_STRESS.sub("", ahead["own"])) & _words(line) and not _loose(line, ahead["own"]))


def settle(clock: dict, ready_: Ready | None, plan: dict, stage_id: str, line: str, lead_in: str = "") -> dict:
    """进环节那一刻定下用哪句，写进场次快照。退回去再进来还是这一句。"""
    asked = line.removeprefix(lead_in)
    held: dict = {"question": asked}
    note = ready_.next if ready_ else None
    if note and (stage_id in FIXED or asked == note["question"]):
        held["noted"] = True
        if stage_id not in FIXED:
            held.update(project_id=note["project_id"], project_name=ready_.names.get(note["project_id"], ""))
    else:
        ahead = next((s.get("prep") or {} for s in plan["stages"] if s["id"] == stage_id), {})
        if ahead.get("project_id") and open_to({"prep": ahead}, asked):
            held.update(project_id=ahead["project_id"], project_name=ready_.names.get(ahead["project_id"], ""))
    return {**(clock.get("prep") or {}), stage_id: held}


async def because(db, user_id: int, mission_id: str, clock: dict, plan: dict, records, turns, question_id: str) -> dict:
    """题卡上“为什么问这个”：哪份材料的哪句话。材料已经不作数就不给。"""
    stage = plan["stages"][clock["stage_index"]]["id"]
    if question_id != f"opening:{stage}" or stage not in FIXED and not ((clock.get("prep") or {}).get(stage) or {}).get("noted"):
        return {}
    from proofpilot.domain import casefile

    note = (await ready(db, plan, clock, await casefile.open_case(db, user_id, mission_id, plan, records, turns))).here
    if not note or note["item"] == "probe":  # 题面他正看着，拿它当理由等于没说
        return {}
    line = f"{note['title']}里写着“{note['quote']}”。" + (note["reason"] + "。" if note["reason"] else "")
    return {"reason": line, "because": {"title": note["title"], "quote": note["quote"], "reason": note["reason"]}}
