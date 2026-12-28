"""一场结束之后学什么：读完整场，提几条，拿真实时刻排练，查有没有变坏，没变坏的下一场试用，拿不准的先问他。

教练、排练和考官在智能体服务里。这边守着四件事：依据够不够格、原话对不对，排练走面试的同一条链路、能不能试用按票重算、写库前再确认记录还在。
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import logging
from dataclasses import dataclass, field
from uuid import uuid4

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from proofpilot.core.config import get_settings
from proofpilot.core.db import db_manager
from proofpilot.core.errors import DomainError, ResourceNotFoundError, StateConflictError
from proofpilot.domain import (
    approach_rules as rules,
)
from proofpilot.domain import (
    casefile,
    guide,
    interview_context,
    interview_dialogue,
    interview_plan,
    live_dialogue,
    relay,
    studio_interview,
    tempo,
    tryout,
)
from proofpilot.domain.approach import (
    Approach,
    Approaches,
    Study,
    asking,
    blocked,
    conflicts,
    effective_turns,
    history,
    mode,
    reconcile,
    replace,
    retire,
    scoped,
    siblings,
    visible,
)
from proofpilot.domain.models import Record
from proofpilot.domain.repository import records_for
from proofpilot.domain.workbench_repository import lock_mission_write

logger = logging.getLogger(__name__)
PATH = "/coach"
GRACE = 20.0  # 结束后先等一会儿，本人点几下反馈就一起算进去
WHY = {
    "timeout": "这次想得太久，没学完。下一场结束后会接着学。",
    "busy": "现在同时在学的太多，这一场没排上。",
    "connect": "没连上模型服务，这一场没学成。",
    "offline": "还没接上模型，只记下你明说的那几条，没有排练。",
    "off": "自动学习没有开，只记下你明说的那几条，没有排练。",
    "stopped": "服务中途重启，这次没学完。",
    "failed": "这次没学成，面试和复盘不受影响。",
}
SHORT = "这一场答得太少，还看不出怎么面你更合适。"
CHANGED = "这一场用的材料已经换过，没有拿旧材料再试。"
NOTHING = "没看出需要改的地方，下一场照旧。"
_seats = asyncio.Semaphore(2)
_waiting: dict[str, asyncio.Event] = {}


@dataclass
class Talk:
    """一场面试里学习要用的部分。只有纯数据，不带数据库会话。"""

    user_id: int
    mission_id: str
    session_id: str
    plan_id: str
    level: int
    turns: list[dict]
    signs: dict
    using: list[dict]
    stopped: frozenset
    mode: str = "on"
    trying: frozenset = frozenset()  # 正有一条在试用的旋钮
    tried: frozenset = frozenset()  # 试用过没有留下的
    asking: frozenset = frozenset()  # 正等他点头的
    before: dict = field(default_factory=dict)  # 前两场每一轮能数出来的事，按答题编号留出处
    closing: list[dict] = field(default_factory=list)  # 反问环节说的话。只听他对怎么面的要求，不拿来判断他答得怎么样
    feedback: dict = field(default_factory=dict)
    stated: dict = field(default_factory=dict)
    asked: list = field(default_factory=list)  # 他明说过的要求，照办的和只能记下的都在里面
    log: dict = field(default_factory=dict)
    lines: dict = field(default_factory=dict)  # 同一时刻不加新面法的那句话，只生成一次

    @property
    def labels(self):
        return {f"t{i}": t["turn_id"] for i, t in enumerate(self.turns, 1)}

    @property
    def silent(self):
        """为什么不能请模型。能请就是空的。"""
        return "off" if self.mode == "off" else "" if get_settings().jiuwen_configured else "offline"

    def facts(self) -> rules.Facts:
        taken = {i["knob"] for i in self.log.get("ideas", ()) if not i["why"]}
        did = {t["turn_id"]: label for t in self.turns if (label := rules.pressed(t))}
        return rules.Facts({t["turn_id"]: "" if t["turn_id"] in did else rules.spoken(t) for t in self.turns}, self.signs, self.stated, tuple(self.using),
                           self.stopped, frozenset(taken), did, tuple(self.asked), self.trying, self.tried, tuple(self.before.values()), self.asking)


def _job(session_id):
    return f"learn:{session_id}"


def _start(key, work) -> None:
    """排在后台，服务停下时一起收。不占本人正等着的名额。"""
    task = asyncio.create_task(work, name=relay.ASIDE)
    relay.jobs[key] = task

    def over(done):
        if relay.jobs.get(key) is done:
            relay.jobs.pop(key)
        if not done.cancelled() and (error := done.exception()):
            logger.warning("approach study stopped type=%s", type(error).__name__)

    task.add_done_callback(over)


def later(user_id: int, mission_id: str, session_id: str, *, grace: float | None = None) -> None:
    if _job(session_id) in relay.jobs:
        return
    _waiting[session_id] = asyncio.Event()
    _start(_job(session_id), _study(user_id, mission_id, session_id, GRACE if grace is None else grace))


async def _study(user_id, mission_id, session_id, grace) -> None:
    key = None
    try:
        await _settle_tryout(user_id, mission_id, session_id)
        try:
            # 他当面提过的要求马上办，不等反馈，也不等教练。面完紧接着再来一场也赶得上。
            if grace and (opened := await _open(user_id, mission_id, session_id)):
                key, talk = opened
                async with _seats:
                    await _told(key, talk)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(_waiting[session_id].wait(), grace)
        finally:
            _waiting.pop(session_id, None)
        if (opened := await _open(user_id, mission_id, session_id)) is None:
            return
        key, talk = opened
        async with _seats:
            await _told(key, talk)
        await _look_back(talk)
        brief = _brief(talk)
        if sum(1 for t in talk.turns if t.get("answer")) < 2:
            await relay.save(Study, key, log={**talk.log, "note": "" if talk.log.get("said") or talk.log.get("noted") else SHORT}, state="done")
        elif talk.silent:
            await relay.save(Study, key, log=talk.log, state="done", why=talk.silent)
        elif not brief["menu"]:
            await relay.save(Study, key, log=talk.log, state="done")  # 记录里没有该改的事由，不必劳烦教练
        else:
            relay.launch(Study, key, talk.log, PATH, brief, lambda log, item: _fold(talk, log, item),
                         lambda key, log: _finish(talk, key, log), lambda item: _serve(talk, item), gate=_seats)
    except asyncio.CancelledError:
        if key:
            await asyncio.shield(relay._mark(Study, key, "stopped"))
        raise
    except Exception as error:  # noqa: BLE001 后台任务的最后一道边界，只记类型
        logger.warning("approach study failed type=%s", type(error).__name__)
        if key:
            await relay._mark(Study, key, "failed")


async def _settle_tryout(user_id, mission_id, session_id) -> None:
    """这一场试过一条的，先把两边的数记下来，再说别的。"""
    async with db_manager.get_async_session_context() as db:
        records, choices = await records_for(db, mission_id), await casefile.choices_for(db, mission_id)
    plan = next((r.data for r in records if r.kind == "interview_plan" and r.data.get("session_id") == session_id), None)
    await tryout.settle(user_id, plan, list(effective_turns(records, choices)))


def _feedback_stamp(feedback):
    """只比较这次反馈是否处理过，不把备注原话再抄进日志。"""
    return {**feedback, "note": casefile.spelled(feedback["note"])} if feedback.get("note") else dict(feedback)


async def _open(user_id, mission_id, session_id) -> tuple[str, Talk] | None:
    """读这一场自己的记录，建一条学习记录。场次已经删掉就不学。

    先锁投递再读：删场次也锁它，不然读完正好被删，又把学习记录写回来。"""
    async with db_manager.get_async_session_context() as db:
        try:
            await lock_mission_write(db, mission_id, user_id)
        except ResourceNotFoundError:
            return None
        talk = await _read(db, user_id, mission_id, session_id)
        if talk is None:
            return None
        row = await db.scalar(select(Study).where(Study.session_id == session_id))
        if row is None:
            row = Study(user_id=user_id, mission_id=mission_id, session_id=session_id)
            db.add(row)
        # 刚才先办好的那几条留着，不再办一遍。
        talk.feedback, talk.log = dict(row.feedback or {}), {k: v for k, v in (row.log or {}).items() if k in {"said", "noted", "spoken"}}
        talk.log["feedback"] = _feedback_stamp(talk.feedback)
        talk.signs = rules.signs_in(talk.turns, talk.feedback)
        row.refs, row.log, row.state, row.why = [talk.plan_id, *(t["turn_id"] for t in [*talk.turns, *talk.closing])], talk.log, "running", ""
        await db.commit()
        return row.id, talk


def _using(rows):
    return [{"id": r.id, "knob": r.knob, "value": r.value, "line": r.line, "say": r.say, "told": (r.trial or {}).get("mode") == "said"}
            for r in rows if r.state == "on"]


async def _read(db, user_id, mission_id, session_id) -> Talk | None:
    records = await records_for(db, mission_id)
    plan = next((r for r in records if r.kind == "interview_plan" and r.data.get("session_id") == session_id), None)
    if plan is None:
        return None
    recent = list(await db.scalars(scoped(Study, user_id, mission_id).where(Study.created_at < plan.created_at).order_by(Study.created_at.desc()).limit(2)))
    past = await history(db, user_id, recent=[s.session_id for s in recent])
    said = [t for t in effective_turns(records, past.choices) if t.get("session_id") == session_id and rules.spoken(t)]
    turns, closing = [t for t in said if t.get("stage_id") != "questions"], [t for t in said if t.get("stage_id") == "questions"]
    rows = await visible(db, list(await db.scalars(scoped(Approach, user_id, mission_id).where(Approach.state != "rejected").order_by(Approach.created_at))), past=past)
    using = _using(rows)
    level = next((r["value"] for r in using if r["knob"] == "level"),
                 {"basic": 1, "advanced": 3}.get((plan.data.get("profile") or {}).get("difficulty"), 2))
    stopped, tried = blocked(rows, plan)
    trying = frozenset(r.knob for r in rows if r.state == "trying" and not asking(r))
    waiting = frozenset((r.knob, rules.same(r.value)) for r in rows if asking(r))
    before = {}
    for study in recent:
        valid = [t for t in past.sessions[study.session_id] if t.get("stage_id") != "questions" and rules.spoken(t)]
        before.update(rules.signs_in(valid, study.feedback))
    return Talk(user_id, mission_id, session_id, plan.id, level, turns, {}, using, stopped, mode(), trying, tried, waiting, before, closing)


def _moments(talk: Talk, knob, value) -> list[str]:
    """拿哪几个时刻来排练由程序定，教练不能挑。引路的只看他卡住的时候，其余优先挑下一句问完他就犯难的。"""
    rows, now = [], next((r["value"] for r in talk.using if r["knob"] == "level"), 2)
    for i, turn in enumerate(talk.turns):
        decision, after = turn.get("decision") or {}, talk.turns[i + 1] if i + 1 < len(talk.turns) else {}
        if (not (turn.get("answer") or turn.get("control_text")) or turn.get("next_action") in {"wait", "advance"} or decision.get("intent") in rules._LEAVING
                or any(turn.get(k) for k in ("continues", "correction_of", "reclaim_of", "challenge_receipt", "source_check", "boundary_of", "return_receipt_id", "move_to"))):
            continue
        signs, trouble = talk.signs[turn["turn_id"]], {"stuck", "reask", "term", "awkward"}
        if knob in {"hint", "offer"}:
            # 当时给的是缩小范围，换一种给法才看得出不同。
            if not signs & {"stuck", "askhint"} or knob == "hint" and (decision.get("help") or {}).get("level") != guide.NARROW:
                continue
            # 他已经开口要了，两种面法都会给，比不出不同。
            if knob == "offer" and "askhint" in signs:
                continue
            rank = 0
        else:
            if signs & {"stuck", "reask", "decline", "switch"}:
                continue
            # 面试官当时在答疑、带路，或者已经问得这么深、这么浅了，再试也是一样。
            if knob == "level" and (decision.get("help") or decision.get("explain")
                                    or tempo.state(talk.turns[:i], talk.session_id, now).gear == tempo.state(talk.turns[:i], talk.session_id, value).gear):
                continue
            rank = 0 if after.get("stage_id") == turn.get("stage_id") and talk.signs.get(after.get("turn_id"), frozenset()) & trouble else 1
        rows.append((rank, i, turn["turn_id"]))
    return [turn_id for _, _, turn_id in sorted(rows)[:rules.TRIED + rules.SPARE]]


def _past(talk: Talk, turn_id: str) -> list[dict]:
    """给考官看的底子：他这一场哪几问没接住、哪几问讲得开。正在比的这一刻和紧接着的那一问不放进去。"""
    at = next(i for i, t in enumerate(talk.turns) if t["turn_id"] == turn_id)
    found = {"stuck": [], "open": []}
    for i, turn in enumerate(talk.turns):
        signs = talk.signs[turn["turn_id"]]
        went = "stuck" if signs & {"stuck", "reask", "term", "awkward"} else "open" if signs & {"solid", "best"} else ""
        if went and i not in {at, at + 1}:
            found[went].append({"asked": str(turn.get("question") or "")[:400], "said": rules.shown(turn)[:200], "went": went})
    return [*found["stuck"][:3], *found["open"][:3]]


async def _moment(talk: Talk, turn_id: str) -> dict | None:
    """把当时的现场原样摆出来：之前说过的话、计时、环节和授权。每次都重新读库，删掉或撤回的就不再用。"""
    from proofpilot.api.routers.studio import StageAnswer, _interview_turns

    async with db_manager.get_async_session_context() as db:
        records = await records_for(db, talk.mission_id)
        at = next((i for i, r in enumerate(records) if r.id == turn_id), None)
        if at is None:
            return None
        before = records[:at]
        turn = casefile.spoken([*_interview_turns(before), {**records[at].data, "turn_id": turn_id}], await casefile.choices_for(db, talk.mission_id))[-1]
        if turn.get("muted"):
            return None
        clock = studio_interview.latest_clock(before)
        plan = interview_plan.plan_for(before, clock)
        # 排练不占本场的取证名额，只用当时直接给面试官的材料。
        plan = {**plan, "evidence_mode": "direct"}
        if context := await interview_context.current(db, talk.mission_id, plan, records):
            plan["context"] = context
        turns, elapsed = _interview_turns(before), turn.get("end_elapsed") or 0
        case = await casefile.open_case(db, talk.user_id, talk.mission_id, plan, before, turns)
        pace = {**interview_plan.stage_progress(clock, plan, int(elapsed), turns), "elapsed": elapsed, "case": case}
        plan, stage, turns = case.plan, case.stage(interview_plan.current_stage(plan, clock)), list(case.turns)
    said = str(turn.get("answer") or turn.get("control_text"))
    body = StageAnswer(session_id=talk.session_id, expected_revision=max(1, turn["session_revision"] - 1), answer=said, interaction_mode=turn.get("interaction_mode") or "text")
    return {"plan": plan, "stage": stage, "turns": turns, "question": turn["question"], "body": body, "pace": pace,
            "last": interview_dialogue.last_live_turn(turns, talk.session_id, stage), "said": said}


async def _speak(purpose, mission_id, instruction, evidence, **extra) -> dict:
    """和现场同一个工作流，走单独的入口，不占正在面试的人的位置。"""
    settings, key = get_settings(), uuid4().hex
    payload = {"request_id": key, "trace_id": key, "mission_id": mission_id, "purpose": purpose, "claim": instruction, "evidence": evidence, **extra}
    try:
        async with relay._client() as client:
            reply = await client.post(f"{settings.jiuwen_url}{PATH}/turns", json=payload, headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"})
        result = reply.json() if reply.status_code == 200 else {}
    except (httpx.HTTPError, ValueError) as error:
        raise HTTPException(503, "排练没有连上") from error
    if result.get("request_id") != key or result.get("engine") != "openjiuwen":
        raise HTTPException(reply.status_code if reply.status_code >= 400 else 502, "排练没有说成",
                            headers={k: v for k, v in reply.headers.items() if k.lower() == "x-workflow-failure"} or None)
    return {**result, "workflow_trace": []}


async def _line(talk: Talk, moment: dict, using: list[dict]) -> dict:
    """面试时的同一条链路，只换面法。不写库，不改场次。"""
    rows = [{k: r[k] for k in ("id", "knob", "value", "line", "say")} for r in using]
    m = copy.deepcopy({k: moment[k] for k in ("plan", "stage", "turns", "last")})
    if rows:
        m["plan"]["approaches"] = rows
    out = await live_dialogue.respond(talk.mission_id, m["plan"], m["stage"], m["turns"], moment["question"], moment["body"],
                                      {**moment["pace"], "approach": Approaches(tuple(rows))}, m["last"], _speak)
    decision = out.get("decision") or {}
    return {"line": out.get("followup_question") or "", "intent": decision.get("intent"), "reason": decision.get("wording_reason") or "", "made": decision.get("wording") == "generated", "control": bool(out.get("control")),
            "help": (decision.get("help") or {}).get("level"), "usage": out.get("usage") or {}}


async def _play(talk: Talk, turn_id: str, using: list[dict], idea: dict, told=False) -> dict:
    """同一时刻各说一次：照旧，和加上这一条。碰了底线就两边都再说一次，照旧的两次都没碰、加上的两次都碰了，才算在它头上。"""
    try:
        moment = await _moment(talk, turn_id)
        if moment is None:
            return {"lost": True}
        key = (turn_id, str([(r["knob"], rules.same(r["value"])) for r in using]))
        if key not in talk.lines:
            talk.lines[key] = asyncio.ensure_future(_line(talk, moment, using))
        fresh = [r for r in using if r["knob"] != idea["knob"]] + [idea]
        try:
            before, after = await asyncio.gather(asyncio.shield(talk.lines[key]), _line(talk, moment, fresh))
        except Exception:
            if talk.lines[key].done():  # 没说成的不留着，下一条再试一次
                talk.lines.pop(key)
            raise
        # 他说过的话和这一场的材料。新问法里说到他没有的经历、替他把做法说出来，都拿这个对。
        known = "\n".join([json.dumps(moment["plan"].get("material") or {}, ensure_ascii=False), *(rules.spoken(t) for t in moment["turns"]), moment["question"], moment["said"]])
        told_apart = {"asks": before["control"] or rules.asks_back(moment["said"]), "told": told, "known": known, "dial": (idea["knob"], idea["value"])}
        spoken = [before["usage"], after["usage"]]
        if slip := rules.breach([before], after, **told_apart):
            base, after = await asyncio.gather(_line(talk, moment, using), _line(talk, moment, fresh))
            slip = rules.breach([before, base], after, **told_apart)
            spoken += [base["usage"], after["usage"]]
    except (HTTPException, DomainError) as error:
        if getattr(error, "status_code", 0) == 409:
            talk.log["note"] = CHANGED
        return {"lost": True}
    except Exception as error:  # noqa: BLE001 一次没排练成要马上告诉对方，不让它干等
        logger.warning("rehearsal failed type=%s", type(error).__name__)
        return {"lost": True}
    # 只改说法的那几项，前后问的要是一件事。换了一道题，好坏都不能算在说法头上。
    apart = idea["knob"] in rules.PINNED and not rules.same_ask(before["line"], after["line"])
    return {"asked": moment["question"], "said": moment["said"], "before": before["line"], "after": after["line"], "breach": slip, **({"apart": True} if apart else {}),
            # 两次说的一样，或者有一次说的是写好的转场话，都看不出新面法的作用。
            "even": apart or not (before["made"] and after["made"]) or rules.alike(before["line"], after["line"]),
            "shows": rules.turned(idea["knob"], idea["value"], before, after), "past": _past(talk, turn_id),
            "judge": rules.weighable(idea["knob"], idea["value"], before["line"], after["line"]),
            "usage": spoken}


def _reason(talk, idea):
    """保留每个数的出处，供开场和复盘重新核对。"""
    knob, value, facts = idea["knob"], idea["value"], talk.facts()
    counted = rules.counted(talk.signs, knob, value, facts)
    earlier = rules.counted(talk.before, knob, value, facts) if knob in rules.GATHERED else {}
    seen = rules.describe(counted, again=bool(earlier))
    return {"counted": counted, "earlier": earlier, "again": bool(earlier), "reason": f"这一场{seen}。" if seen else ""}


async def _sample(talk: Talk, idea: dict, spots: list[str], told=False) -> list[dict]:
    """他明说的那几条，只试两处看有没有碰底线。都看不出照着变了就再试两处，好让本人看到前后两种问法。"""
    rows = []
    while len(rows) < min(4, len(spots)) and all(r.get("even") or r.get("lost") or r.get("shows") is False for r in rows):
        pair = spots[len(rows):len(rows) + 2]
        for t, found in zip(pair, await asyncio.gather(*(_play(talk, t, talk.using, idea, told) for t in pair)), strict=True):
            rows.append({"id": len(rows), "turn_id": t, **{k: v for k, v in found.items() if k != "past"}})
    return rows


async def _told(key: str, talk: Talk, *, again=False) -> None:
    """本人明说的和点选的，直接用上。试着问两处只为看有没有越过硬规矩，教练那边断了也不丢。again表示原话已经记过，只补后来点的。"""
    heard = [] if again else [t for t in [*talk.turns, *talk.closing] if not rules.pressed(t)]
    wishes, notes = {}, [(quote, t["turn_id"]) for t in heard for quote in rules.wishes(rules.spoken(t))]
    notes += [(quote, talk.plan_id) for quote in rules.wishes(talk.feedback.get("note") or "", written=True)]
    for turn in heard:
        for knob, value, quote in rules.heard(rules.spoken(turn), talk.level):
            wishes[knob] = (value, quote, turn["turn_id"])
    for knob, value, quote in rules.clicked(talk.feedback, talk.level, talk.using):
        wishes[knob] = (value, quote, talk.plan_id)
    for knob, value, quote in rules.heard(talk.feedback.get("note") or "", talk.level):
        wishes[knob] = (value, quote, talk.plan_id)
    talk.stated = {knob: (value, quote) for knob, (value, quote, _) in wishes.items()}
    talk.asked = [*(quote for _, quote in talk.stated.values()), *(quote for quote, _ in notes)]
    fresh = [(k, *w) for k, w in wishes.items() if not any(r["knob"] == k and rules.same(r["value"]) == rules.same(w[0]) for r in [*talk.using, *talk.log.get("said", ())])]

    async def attempt(knob, value, quote, where):
        line, say = rules.words(knob, value)
        idea = {"id": uuid4().hex, "knob": knob, "value": value, "line": line, "say": say}
        rows = await _sample(talk, idea, _moments(talk, knob, value) if knob not in rules.SILENT and not talk.silent else [], told=True)
        return {**idea, "evidence": [{"turn_id": where, "quote": quote}], "rows": rows, "breach": rules.crossed(rows)}

    said = list(await asyncio.gather(*(attempt(*w) for w in fresh)))
    if not said and not notes:
        return
    talk.log = {**talk.log, "spoken": [*talk.log.get("spoken", ()), *(u for s in said for r in s["rows"] for u in r.pop("usage", ()))],
                "said": [*talk.log.get("said", ()), *({k: v for k, v in s.items() if k != "say"} for s in said)]}
    async with db_manager.get_async_session_context() as db:
        await lock_mission_write(db, talk.mission_id, talk.user_id)
        row = await db.get(Study, key)
        if row is None:
            raise asyncio.CancelledError
        # 原话只存案卷，进度按编号取他现在的说法。
        noted = [{"id": n["id"]} for n in (row.log or {}).get("noted", ())]
        for quote, turn in notes:
            if item := await _note(db, talk, quote, turn):
                noted.append({"id": item})
        row.log = talk.log = {**talk.log, "noted": noted}
        for idea in said:
            # 没照着变的那几处不拿给他看，免得把随口的差别说成是照他的意思改的。
            clean = [r for r in idea["rows"] if idea["breach"] or not r.get("breach") and r.get("shows") is not False]
            evidence = idea["evidence"][0]
            reason = evidence["quote"] + "。" if evidence["turn_id"] == talk.plan_id else f"你说过“{evidence['quote']}”。"
            await _keep(db, talk, idea, _shown(clean, {}, "said") | {
                "reason": reason, "breach": idea["breach"],
                "why": f"换了之后{idea['breach']}" if idea["breach"] else "" if clean or not idea["rows"] else "试着问了几处，还没看出问法变了，下一场再看"}, "rejected" if idea["breach"] else "on")
        await db.commit()
    talk.using = [r for r in talk.using if not any(not s["breach"] and conflicts(r["knob"], r["value"], s["knob"], s["value"]) for s in said)] + [
        {k: s[k] for k in ("id", "knob", "value", "line", "say")} | {"told": True} for s in said if not s["breach"]]


async def _note(db, talk: Talk, quote: str, turn_id: str) -> str:
    """没有哪一项能照办的要求不硬套，原话记成他写给面试官的话。那一轮删了，这句也跟着删。"""
    choices = await casefile.choices_for(db, talk.mission_id)
    mark = casefile.spelled(quote)
    if any(mark in ((r.since or {}).get("was") or {}).get("whole", ())
           for key, r in choices.items() if key.startswith("note:")):
        return ""
    try:
        item = await casefile.add_note(db, talk.user_id, talk.mission_id, quote, talk.session_id)
    except StateConflictError:
        return ""  # 已经写过，或者写满了
    (await casefile.choices_for(db, talk.mission_id))[item].refs = [turn_id]
    return item


async def _keep(db, talk: Talk, idea: dict, trial: dict, state: str, ask: bool = False) -> None:
    """记下一条。同一项只留一条在用，换下来的写明原因。试用的不动正在用的。ask为真的先问他，点了头才用。"""
    row = Approach(id=idea["id"], user_id=talk.user_id, mission_id=talk.mission_id, session_id=talk.session_id, knob=idea["knob"], value=idea["value"],
                   line=idea["line"], say=rules.words(idea["knob"], idea["value"])[1], evidence=idea["evidence"], trial=trial,
                   effect={"base": measure(talk.turns), **({"ask": True} if ask else {})}, state=state)
    if state == "on":
        replace(row, await db.scalars(scoped(Approach, talk.user_id, talk.mission_id).where(siblings(row), Approach.state.in_(("on", "trying"))).with_for_update()))
    elif state == "trying" and idea["knob"] == "level":
        # 后来看出来的难度和等他点头的那条不一样，前面那句就不再问。
        for old in await db.scalars(scoped(Approach, talk.user_id, talk.mission_id).where(Approach.knob == "level", Approach.state == "trying").with_for_update()):
            if asking(old):
                retire(old, "后来的场次又看出了别的，这一条先不问你。", by="replaced")
    db.add(row)


def _shown(rows, results, mode) -> dict:
    """前后两种问法，只摆问的是一件事的。先放考官分得出来的那一次，没有就放变化最大的。"""
    usable = [r for r in rows if r.get("before") and r.get("after") and rules.same_ask(r["before"], r["after"])]
    usable = [r for r in usable if not r.get("even")] or usable
    order = {"win": 0, "loss": 1, "tie": 2}
    usable.sort(key=lambda r: (order.get(results.get(r["id"]), 3), -abs(len(r["before"]) - len(r["after"]))))
    pairs = [{"said": r["said"][:200], "before": r["before"], "after": r["after"], **({"result": results[r["id"]]} if r["id"] in results else {})} for r in usable]
    found = {"mode": mode, "turns": [r["turn_id"] for r in usable]}
    return {**found, "pairs": pairs, "before": pairs[0]["before"], "after": pairs[0]["after"]} if pairs else found


def _brief(talk: Talk) -> dict:
    """给教练看的整场经过。不含考官怎么判、哪些时刻会拿去排练。"""
    back, facts, recent = {v: k for k, v in talk.labels.items()}, talk.facts(), talk.turns[-60:]
    left = {(t.get("decision") or {}).get("topic") for t in talk.turns if talk.signs[t["turn_id"]] & {"decline", "switch"}}
    dials = [*rules.GROUNDS, *(("avoid", key) for key in sorted(filter(None, left & rules.DIRECTIONS.keys())))]
    menu = [{"knob": k, "value": v, "about": rules.words(k, v)[0], "seen": seen} for k, v in dials if not rules.closed(k, v, facts)
            and (seen := [back[t["turn_id"]] for t in recent if talk.signs[t["turn_id"]] & rules.wanted(k, v, facts)])]
    return {
        "request_id": uuid4().hex,
        "lines": [{"id": back[t["turn_id"]], "stage": str(t.get("stage_title") or "")[:40], "asked": str(t.get("question") or "")[:1200],
                   "said": facts.said[t["turn_id"]][:4000], "did": facts.did.get(t["turn_id"], "")[:40], "signs": [rules.SIGNS[s] for s in sorted(talk.signs[t["turn_id"]])]} for t in recent],
        "using": [r["line"] for r in talk.using],
        "told": talk.asked[:12],
        "menu": menu, "slots": rules.TRIED, "most": rules.MOST,
    }


async def _serve(talk: Talk, item: dict) -> dict:
    """智能体服务要办的三件事：过关口、排练一次、按票裁定。它自己说了都不算。"""
    if item["ask"] == "gate":
        labels = talk.labels
        quotes = [{"turn_id": labels.get(str(q.get("turn"))), "quote": str(q.get("quote") or "")[:400]} for q in item["idea"].get("quotes") or ()][:3]
        idea, facts = _idea(item), talk.facts()
        idea["quotes"] = quotes = [rules.recited(q, idea["knob"], idea["value"], facts) for q in quotes]
        why, wrong = rules.screen(idea, facts), [(str(q.get("turn")), k["quote"]) for q, k in zip(item["idea"].get("quotes") or (), quotes, strict=False) if not rules.matches(k, facts)]
        if why and (fit := rules.fitting(idea["knob"], idea["value"], quotes, facts)) and len(fit) < len(quotes):
            # 教练爱拿别的轮次来对照。撑不起这一条的都去掉，只留撑得起的，再从头过一遍关口。
            idea["quotes"] = quotes = fit
            why = rules.screen(idea, facts)
        # 对不上的话要说清是哪一句，不然教练只会把同样的依据再交一遍。
        tell = why if why != rules.MISQUOTED else "；".join(f"{turn}里没有“{quote[:40]}”" for turn, quote in wrong) + "。逐字抄他那一轮说的话，面试官问的不算；按按钮的只写按钮上的字"
        quotes = [{**q, "did": True} if q["turn_id"] in facts.did else q for q in quotes]
        line = rules.words(idea["knob"], idea["value"])[0] if rules.known(idea["knob"], idea["value"]) else "一条不能调的建议"
        spots = [] if why or idea["knob"] in rules.SILENT else _moments(talk, idea["knob"], idea["value"])
        return {"id": item["ticket"], "why": why, "tell": tell, "line": line, "spots": spots, "slots": 0 if talk.mode == "ungated" else len(spots), "quotes": quotes,
                "how": "" if why else rules.words(idea["knob"], idea["value"])[1] or line}
    idea = next((i for i in talk.log.get("ideas", ()) if i["id"] == item["idea"] and not i["why"]), None)
    if idea is None:
        raise ValueError("没有这一条")
    if item["ask"] == "play":
        line, say = rules.words(idea["knob"], idea["value"])
        # 一场只试用一条，所以每条都和现在的面法比，不叠在前一条上。
        return await _play(talk, idea["spots"][item["slot"]], talk.using, {"id": idea["id"], "knob": idea["knob"], "value": idea["value"], "line": line, "say": say})
    ruling = rules.settle(idea["knob"], idea["value"], idea["rows"], _votes(idea))
    return {"kept": ruling["kept"]}


def _idea(item) -> dict:
    idea = {k: item["idea"].get(k) for k in ("knob", "value", "because")}
    return {**idea, "value": rules.value_of(idea["knob"], idea["value"])}


def _votes(idea) -> dict:
    return {(about, row["id"]): [v for v in idea["votes"] if v["about"] == about and v["slot"] == row["id"]][:2] for row in idea["rows"] for about in ("change", "fit")}


def _fold(talk: Talk, log: dict, item: dict) -> dict:
    """并入一条事件。做完的实验带着found，才是可信的那一份。"""
    log, kind, found = {**log}, item["event"], item.get("found")
    ideas = [dict(i) for i in log.get("ideas", ())]
    mine = next((i for i in ideas if i["id"] == item.get("idea")), None) if isinstance(item.get("idea"), str) else None
    if kind == "lab" and found and item["ask"] == "gate":
        ideas.append({"id": found["id"], **_idea(item), "evidence": found["quotes"], "line": found["line"],
                      "why": found["why"], "spots": found["spots"], "rows": [], "votes": []})
    elif kind == "lab" and found and mine and item["ask"] == "play":
        mine["rows"] = [*mine["rows"], {"id": item["slot"], "turn_id": mine["spots"][item["slot"]], **{k: v for k, v in found.items() if k not in {"usage", "past", "judge"}}}]
        log["spoken"] = [*log.get("spoken", ()), *found.get("usage", ())]
    elif kind == "lab" and found and mine:
        mine["kept"] = found["kept"]
    elif kind == "vote" and mine:
        mine["votes"] = [*mine["votes"], {k: item[k] for k in ("about", "slot", "first", "pick", "because")}]
    elif kind == "end":
        log["usage"] = item.get("usage")
    log["ideas"] = ideas
    if talk.log.get("note"):
        log["note"] = talk.log["note"]
    talk.log = log
    return log


async def _unjudged(talk: Talk, log: dict) -> dict:
    """对照用：不请考官，也不试用，只查底线。查不成的不算过。"""
    async def attempt(idea):
        if idea["why"] or not idea["spots"]:
            return idea
        rows = await _sample(talk, {k: idea[k] for k in ("id", "knob", "value", "line")} | {"say": rules.words(idea["knob"], idea["value"])[1]}, idea["spots"])
        return {**idea, "rows": rows}

    ideas = list(await asyncio.gather(*(attempt(i) for i in log.get("ideas", ()))))
    return {**log, "ideas": ideas, "spoken": [*log.get("spoken", ()), *(u for i in ideas for r in i["rows"] for u in r.pop("usage", ()))]}


def _rule(talk: Talk, idea: dict) -> dict:
    if idea["knob"] in rules.SILENT:
        return {"kept": True, "why": ""}
    if talk.mode != "ungated":
        return rules.settle(idea["knob"], idea["value"], idea["rows"], _votes(idea))
    slip = next((r["breach"] for r in idea["rows"] if r.get("breach")), "")
    lost = bool(idea["rows"]) and all(r.get("lost") for r in idea["rows"])
    return {"kept": not slip and not lost, "breach": slip, "why": f"换了之后{slip}" if slip else "排练没有跑成" if lost else "", "open": lost}


async def _finish(talk: Talk, key: str, log: dict) -> None:
    """按记录重算每一条的结论再写库。依据或场次已经不在了，就不写。"""
    if talk.mode == "ungated":
        log = await _unjudged(talk, log)
    async with db_manager.get_async_session_context() as db:
        await lock_mission_write(db, talk.mission_id, talk.user_id)
        row = await db.get(Study, key)
        choices = await casefile.choices_for(db, talk.mission_id)
        alive = {key for key in await db.scalars(select(Record.id).where(Record.mission_id == talk.mission_id, Record.id.in_(row.refs)))
                 if casefile.basis(choices, [key], made=row.created_at) == "on"} if row else set()
        if row is None or talk.plan_id not in alive:
            return
        ideas = []
        for idea in log.get("ideas", ()):
            if idea["why"]:
                ideas.append(idea)
                continue
            ruling = _rule(talk, idea)
            if any(e["turn_id"] not in alive for e in idea["evidence"]):
                ruling = {"kept": False, "why": "依据的原话已经删掉或停用", "open": True}
            # 他没有开口要的，都先试用，拿不准的先问他。对照组直接用上。
            state = "rejected" if not ruling["kept"] else "on" if talk.mode == "ungated" else "trying"
            ask = state == "trying" and (idea["knob"], idea["value"]) in rules.ASKED
            ideas.append({**idea, "kept": ruling["kept"], "state": state, "ruling": ruling, **({"ask": True} if ask else {})})
            if ruling.get("open"):
                continue  # 没试成的不留档，下次还可以再提
            trial = _shown(idea["rows"], ruling.get("results", {}), "ungated" if talk.mode == "ungated" else "untried" if idea["knob"] in rules.SILENT else "blind") | {
                k: ruling[k] for k in ("tried", "changed", "wins", "ties", "losses", "breach", "why") if k in ruling}
            trial |= _reason(talk, idea)
            await _keep(db, talk, idea, trial, state, ask)
        row.log, row.state = {**log, "ideas": ideas}, "done"
        await db.commit()


def measure(turns) -> dict:
    """这一场的样子，给下一场作对照。只数得出来的事。"""
    turns = [t for t in turns if t.get("stage_id") != "questions" and rules.spoken(t)]
    signs = rules.signs_in(turns)
    count = {s: sum(s in found for found in signs.values()) for s in ("stuck", "reask", "term", "wait", "cut")}
    return {"answers": sum(1 for t in turns if t.get("answer")), **count, **tryout.tally(turns)}


def _share(m, signs):
    return sum(m.get(s, 0) for s in signs) / max(1, m.get("answers", 0) + m.get("stuck", 0))


def review(row, seen):
    """和学到时比，退回后也只用剩下的场次说话。"""
    effect = {**(row.effect or {}), "used": seen}
    row.effect = effect
    if row.state != "on" and effect.get("by") != "review":
        return
    if effect.get("by") == "review":
        row.state = "on"
        effect.pop("by")
    if not seen:
        effect.pop("line", None)
        effect.pop("stopped_at", None)
        return
    signs = ("wait", "cut") if row.knob == "patience" else ("stuck", "reask", "term")
    if row.knob in {"focus", "avoid", "minutes", "tone"} or not effect.get("base"):
        effect["line"] = f"用了{len(seen)}场。"
        return
    start, latest = _share(effect["base"], signs), [_share(u, signs) for u in seen]
    worse = [s > start + 0.1 for s in latest]
    what = "要时间想、没说完就被接走" if row.knob == "patience" else "说不上来、要换说法"
    if len(worse) >= 2 and all(worse[-2:]):
        retire(row, f"连着两场你{what}的时候更多了，先停用。", by="review")
        return
    effect.pop("stopped_at", None)
    better = latest[-1] < start - 0.1
    effect["line"] = f"用了{len(seen)}场，你{what}的时候" + ("少了，看起来更合适。" if better else "更多了，再看一场。" if worse[-1] else "差不多，还看不出差别。")


async def _look_back(talk: Talk) -> None:
    """这一场用过的面法，和学到它的那一场比一比。连着两场变差就停用。"""
    async with db_manager.get_async_session_context() as db:
        plan = await db.get(Record, talk.plan_id)
        used = [a["id"] for a in (plan.data.get("approaches") or ())] if plan else []
        now = measure(talk.turns)
        if not used or now["answers"] < 2:
            return
        rows = list(await db.scalars(scoped(Approach, talk.user_id, talk.mission_id).where(Approach.state.in_(("on", "off"))).with_for_update()))
        current = {r.id: r for r in await visible(db, rows)}
        for row in rows:
            if row.id not in used or row.id not in current:
                continue
            row.state, row.effect = current[row.id].state, current[row.id].effect
            seen = [u for u in row.effect.get("used", ()) if u["session_id"] != talk.session_id] + [{"session_id": talk.session_id, **now}]
            review(row, seen)
        live = [row for row in rows if row.id in current]
        reconcile(live)
        talk.stopped, talk.tried = blocked(live, plan)
        talk.using = _using(live)
        await db.commit()


async def give_feedback(db, user_id: int, session_id: str, mission_id: str, value: dict) -> None:
    """本人面完点的几下。还没开始学就一起算，已经在学或学完了就补一次。"""
    row = await db.scalar(select(Study).where(Study.session_id == session_id).with_for_update())
    fresh = row is None
    if fresh:
        row = Study(user_id=user_id, mission_id=mission_id, session_id=session_id, refs=[], state="running")
        db.add(row)
    row.feedback = value
    await db.commit()
    if event := _waiting.get(session_id):
        event.set()
    elif fresh:
        later(user_id, mission_id, session_id, grace=0)
    else:
        _start(_job(session_id) + ":more", _add_feedback(user_id, mission_id, session_id))


async def _add_feedback(user_id, mission_id, session_id) -> None:
    """等手上那次学完，再把后来点的几下补进去。"""
    async def key():
        async with db_manager.get_async_session_context() as db:
            return await db.scalar(select(Study.id).where(Study.session_id == session_id))

    while busy := [t for k in (_job(session_id), await key()) if (t := relay.jobs.get(k))]:
        await asyncio.gather(*busy, return_exceptions=True)
    async with db_manager.get_async_session_context() as db:
        row = await db.scalar(select(Study).where(Study.session_id == session_id))
        talk = await _read(db, user_id, mission_id, session_id) if row else None
        if talk is None or (row.log or {}).get("feedback") == _feedback_stamp(row.feedback or {}):
            return
        talk.feedback = dict(row.feedback or {})
        talk.log = {**(row.log or {}), "feedback": _feedback_stamp(talk.feedback)}
        talk.signs = rules.signs_in(talk.turns, talk.feedback)
        study = row.id
    async with _seats:
        await _told(study, talk, again=True)


async def progress(db, user_id: int, session_id: str, plan: Record | None = None) -> dict:
    """学到哪一步了，这一场试的那条怎么样。没学成要说清原因。"""
    found = await _progress(db, user_id, session_id)
    if plan is None:
        return {**found, "tryout": None}
    _, veil = await casefile.withdrawn(db, plan.mission_id)
    if not plan.data.get("tryout"):
        return veil({**found, "tryout": None})
    turns = list(effective_turns(await records_for(db, plan.mission_id), await casefile.choices_for(db, plan.mission_id)))
    return veil({**found, "tryout": await tryout.view(db, user_id, plan.data, turns)})


async def _progress(db, user_id: int, session_id: str) -> dict:
    row = await db.scalar(select(Study).where(Study.session_id == session_id, Study.user_id == user_id))
    empty = {"found": [], "kept": [], "trying": [], "asking": [], "dropped": [], "noted": []}
    if row is None:
        return {"state": "running" if _job(session_id) in relay.jobs else "none", **({"step": "reading"} if _job(session_id) in relay.jobs else {}), **empty}
    if _job(session_id) not in relay.jobs:
        relay.settle_stale(row)
    log = row.log or {}
    ideas, said = log.get("ideas", []), log.get("said", [])
    if row.state == "done" and (said or ideas):
        entries = list(await db.scalars(select(Approach).filter_by(user_id=user_id, session_id=session_id)))
        live = {item.id for item in await visible(db, entries)}
        ideas = [i for i in ideas if not i.get("kept") or i["id"] in live]
        said = [i for i in said if i.get("breach") or i["id"] in live]
    kept = [{"id": i["id"], "line": i["line"]} for i in said if not i["breach"]] + [{"id": i["id"], "line": i["line"]} for i in ideas if i.get("kept") and i.get("state") != "trying" and row.state == "done"]
    trials, waiting = ([{"id": i["id"], "line": i["line"]} for i in ideas if i.get("state") == "trying" and bool(i.get("ask")) is ask and row.state == "done"] for ask in (False, True))
    trying = [i for i in ideas if not i["why"]]
    # 同一条改了几次才交成的，只说最后的结果。
    passed = {i["line"] for i in trying}
    dropped = {i["line"]: f"换了之后{i['breach']}" for i in said if i["breach"]}
    dropped |= {i["line"]: i["why"] for i in ideas if i["why"] and i["line"] not in passed}
    dropped |= {i["line"]: (i.get("ruling") or {}).get("why", "") for i in trying if row.state == "done" and not i.get("kept")}
    step = "reading" if not trying and not said else "judging" if trying and trying[-1]["votes"] else "trying"
    reason = WHY.get(row.why, "") if row.state == "failed" or row.why else log.get("note", "")
    noted = []
    if log.get("noted"):
        choices = await casefile.choices_for(db, row.mission_id)
        active = {item.id: item.text for item in casefile.note_items({}, choices) if item.state == "on"}
        noted = [{"id": n["id"], "line": f"记下了你说的“{active[n['id']]}”，下一场面试官看得到。"}
                 for n in log["noted"] if n["id"] in active]
    if row.state == "done" and not reason and not ideas and not said and not noted:
        reason = NOTHING
    return {"state": row.state, "step": step, "found": [{"id": i["id"], "line": i["line"]} for i in [*said, *trying]], "kept": kept, "trying": trials, "asking": waiting, "dropped": [{"line": k, "why": v} for k, v in dropped.items()],
            "noted": noted, "reason": reason}
