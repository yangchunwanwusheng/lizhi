"""面试里的三种特殊提问：错位清单里的旧地方，故意说错的那一句，和当场核对出来的结果。

状态单独存一张表，不进场次记录，因此任何发给浏览器的计划、进度和轮次数据里都没有它。
业务路由在开场时登记、每轮把快照交给对话层、和本轮记录同一事务写回结果。
"""

from __future__ import annotations

import asyncio
import logging

import httpx
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, select

from proofpilot.core.config import get_settings
from proofpilot.core.datetime import utc_now
from proofpilot.core.db import Base, db_manager
from proofpilot.domain import (
    casefile,
    gaps,
    guide,
    interview_revisit,
    interview_slip,
    live_check,
    studio_workflow,
    turn_rules,
)
from proofpilot.domain.models import Record

PREMISE_NOTE = "这一问的前提是我故意说错的，跟着它说的话不算你的技术错误。"
_tasks: set[asyncio.Task] = set()
_HELD = {"wait", "rephrase", "repeat", "scope", "suggest_next"}


class Probes(Base):
    __tablename__ = "proofpilot_interview_probes"
    session_id = Column(String(32), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    data = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


async def preview(db, user_id: int, mission_id: str, material: dict, minutes: int, language: str) -> dict:
    """开场前页面需要的内容。"""
    rows = await _asked_about(db, user_id, mission_id)
    reason = idle = ""
    if language == "en":
        reason = idle = "英文面试暂时不做这一项。"
    else:
        absent = "这份投递里还没有能真实执行的代码。"
        reason = "" if await interview_slip.available(db, user_id, mission_id, material) else absent
        idle = "" if await live_check.available(db, mission_id, material) else absent if get_settings().jiuwen_configured else "还没有接入模型。"
    return {
        "revisits": [interview_revisit.brief(r) for r in interview_revisit.candidates(rows, minutes)],
        "slip": {"available": not reason, "reason": reason, "stages": sorted(interview_slip.STAGES),
                 "min_minutes": interview_slip.MIN_MINUTES},
        "check": {"available": not idle, "reason": idle, "most": live_check.MOST},
    }


async def _asked_about(db, user_id: int, mission_id: str) -> list[gaps.Gap]:
    """可以回头再问的错位。来历里那一答、那段代码停用或撤回了，或者他改过口，就不再问。"""
    rows = await gaps.listing(db, user_id, mission_id=mission_id)
    states = await casefile.sourced(db, mission_id, rows)
    return [r for r in rows if states[r.id] == "on"]


async def open_session(db, user_id: int, mission_id: str, session_id: str, plan: dict, wanted: list[str], slip: bool, check: bool = False) -> bool:
    """按本人在开场页上看到并保留的选项登记。返回要不要去后台准备那句假话，由调用方提交。"""
    planned = [s["id"] for s in plan["stages"]]
    minutes = sum(s["minutes"] for s in plan["stages"])
    rows = await _asked_about(db, user_id, mission_id) if wanted else []
    revisit = [
        {"gap_id": r.id, "kind": r.kind, "question": interview_revisit.question_for(r), "stages": stages}
        for r in interview_revisit.candidates(rows, minutes)
        if r.id in wanted and (stages := interview_revisit.stages_for(r.kind, planned))
    ]
    slip = slip and plan["profile"].get("language") != "en" and interview_slip.fits(plan["stages"])
    check = check and plan["profile"].get("language") != "en" and await live_check.available(db, mission_id, plan["material"])
    if not (revisit or slip or check):
        return False
    db.add(Probes(session_id=session_id, user_id=user_id, mission_id=mission_id,
                  data={"revisit": revisit, "slip": {"status": "building"} if slip else None, **({"check": True} if check else {})}))
    return slip


async def promise(db, probes: dict | None, mission_id: str, stage: dict, turns: list[dict], question: str, body) -> None:
    """他问自己说得对不对，又是跑一遍就知道的话，就不让面试官凭印象下判断：答应他真跑一遍，下一轮回话。只问了一句“对吗”，说的是上一答。"""
    if not probes or not probes["listen"] or body.correction_of or body.source_check:
        return
    heard = guide.read(body.answer, question)
    if heard.asks != "check":
        return
    asked, said, turn_id, origin = question, body.answer, "", guide.standing(turns, body.session_id, stage["id"]).origin
    if not heard.answered:
        from proofpilot.domain.live_dialogue import active_records

        last = next((t for t in reversed(active_records(turns, body.session_id)) if t.get("stage_id") == stage["id"] and not t.get("control")
                     and (t.get("muted") or len((t.get("answer") or "").strip()) >= live_check.SHORTEST)), None)
        if last is None or last.get("muted"):
            return
        asked, said, turn_id, origin = last.get("question") or "", last["answer"], last["turn_id"], last.get("origin")
    projects = [p["name"] for p in (probes["material"].get("dossier") or {}).get("projects", ()) if p.get("name")]
    found = await live_check.can_run(db, mission_id, probes["material"], stage, asked, said, projects, first=(origin or {}).get("text") or "")
    if found is not None:
        probes["runs"] = {"question": asked, "answer": said, "turn_id": turn_id, **found,
                          "known": await live_check.known(db, body.session_id, last) if turn_id else None}


def _promised(probes: dict, data: dict) -> dict | None:
    """这一轮答应了他真跑一遍。"""
    runs = probes.get("runs")
    return runs if runs and not runs["known"] and ((data.get("decision") or {}).get("explain") or {}).get("source") == "run" else None


def follow(probes: dict | None, plan: dict, stage: dict, question: str, body, data: dict, *, user_id: int, mission_id: str, turn_id: str) -> None:
    """这一答存好之后，去听里面有没有能当场核对的话。正在回答特殊提问的那一轮不听，它有自己的判断。答应过要跑的一定去跑。"""
    if not probes:
        return
    where = {"user_id": user_id, "mission_id": mission_id, "session_id": body.session_id, "stage": stage, "material": probes["material"], "body": body}
    if runs := _promised(probes, data):
        live_check.follow(**where, turn_id=runs["turn_id"] or turn_id, question=runs["question"], asked=runs["answer"], about=data["decision"]["explain"].get("about"))
    elif probes["listen"] and live_check.worth(plan, stage, body, data) and not live_check.proposing((data.get("origin") or {}).get("text") or question):
        live_check.follow(**where, turn_id=turn_id, question=question)


def prepare_later(session_id: str, material: dict) -> None:
    """开场不等执行。没准备好之前面试照常，准备不出来就这场不出现。"""
    task = asyncio.create_task(prepare(session_id, material))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def prepare(session_id: str, material: dict) -> None:
    try:
        async with db_manager.get_async_session_context() as db:
            row = await db.get(Probes, session_id)
            if row is None:
                return
            owner, mission = row.user_id, row.mission_id
            await db.rollback()
            found = await interview_slip.prepare(db, owner, mission, material, session_id)
            row = await db.get(Probes, session_id, with_for_update=True, populate_existing=True)
            if row is not None and (row.data.get("slip") or {}).get("status") == "building":
                row.data = {**row.data, "slip": found}
                await db.commit()
    except Exception as exc:  # noqa: BLE001 只记类型，题目和源码不进日志
        logging.getLogger(__name__).warning("面试官说错的那句没有准备出来 (%s)", type(exc).__name__)


def _without(item: dict, turn_id: str | None) -> dict:
    """本人接着上一答往下说时，那一轮的判断和它带出来的提问都不算数。"""
    if turn_id and item.get("answer_turn") == turn_id:
        item = {k: v for k, v in item.items() if k not in {"answer_turn", "verdict", "quote", "gap_before"}}
    if turn_id and item.get("question_id") == turn_id:
        item = {k: v for k, v in item.items() if k != "question_id"}
    return item


async def snapshot(db, session_id: str, turns: list[dict], question_id: str, material: dict, *, last_stage: bool,
                   stage_id: str = "", replacing: str | None = None) -> dict | None:
    """本轮对话层用的只读快照。撤回过的错位、停用和撤回的代码在这里剔除。material是开场时冻结的那一份。"""
    row = await db.get(Probes, session_id)
    if row is None:
        return None
    revisit = []
    for item in row.data.get("revisit", ()):
        gap = await db.scalar(select(gaps.Gap).where(gaps.Gap.id == item["gap_id"], gaps.Gap.user_id == row.user_id))
        if gap is not None and (await casefile.sourced(db, row.mission_id, [gap]))[gap.id] == "on":
            revisit.append({**_without(item, replacing), "facts": interview_revisit.facts_for(gap, item["question"])})
    slip = row.data.get("slip") and _without(row.data["slip"], replacing)
    if slip and slip.get("board_id") and not await interview_slip.alive(db, slip, None if slip.get("question_id") else material):
        slip = None
    # 他要过提示、听过解释之后题号会变，问的还是同一件事。
    same = {question_id, (guide.standing(turns, session_id, stage_id).origin or {}).get("question_id")} - {None, ""}
    asked = [x for x in (*revisit, slip) if x and x.get("question_id") in same and not x.get("answer_turn")]
    checks = {"ready": None, "asked": None}
    if row.data.get("check"):
        gone = {t["correction_of"] for t in turns if t.get("correction_of")}
        heard = [t for t in turns if t.get("session_id") == session_id and not t.get("retracted") and t["turn_id"] not in gone]
        owed = [x["turn_id"] for x in row.data.get("promised", ()) if x["turn_id"] != replacing and x.get("told_turn", "") in {"", replacing}]
        checks = await live_check.standing(db, session_id, heard, same, replacing, owed, mission_id=row.mission_id, material=material)
    pending = asked[0] if asked else checks["asked"]
    return {
        "revisit": revisit, "slip": slip, "question_id": question_id, "last_stage": last_stage,
        "material": material, "pending": pending, "check": checks["ready"], "listen": bool(row.data.get("check")) and not pending,
        "disputed": any((t.get("decision") or {}).get("intent") == "dispute" and t.get("question_id") == question_id
                        and t.get("session_id") == session_id for t in turns),
        # 前提是故意说错的那一问，不带进后续提问的历史。
        "false_premises": {slip["answer_turn"]} if slip and slip.get("answer_turn") else set(),
    }


def _next_probe(probes: dict, stage: dict) -> dict | None:
    for item in probes["revisit"]:
        if not item.get("question_id") and stage["id"] in item["stages"]:
            return {**item, "type": "revisit", "line": item["question"]}
    slip = probes["slip"]
    if (slip and slip.get("status") == "ready" and not slip.get("question_id") and not probes["last_stage"]
            and stage["id"] in interview_slip.STAGES):
        return {**slip, "type": "slip"}
    return None


def busy(probes: dict | None, stage: dict) -> bool:
    """这一轮可能要判断或换成特殊提问时，不提前准备下一问。"""
    return bool(probes and (probes["pending"] or probes["check"] or _next_probe(probes, stage)))


async def judge(rules: str, facts: str, answer: str, *, short: bool = False, careful: bool = False) -> dict | None:
    """模型只给判断和原话；原话核不到一律当没说清。模型不可用时返回None，面试照常。short时多一种判断：说的没错，问到的没答全；还会带上because，说还差哪一件、要看哪个条件。
    careful给复盘用，换强一些的模型，先想两面再选，等得也久一些。"""
    settings = get_settings()
    if not settings.jiuwen_configured:
        return None
    try:
        async with httpx.AsyncClient(timeout=42 if careful else 14, trust_env=False, verify=studio_workflow.certificates()) as client:
            response = await client.post(
                settings.jiuwen_url + "/probe-check", json={"rules": rules, "facts": facts[:4000], "answer": answer[:4000],
                                                            **({"short": True} if short else {}), **({"careful": True} if careful else {})},
                headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"})
            response.raise_for_status()
            value = response.json()
        verdict, quote, because = value["verdict"], value["quote"], str(value.get("because") or "")[:120] if short else ""
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        logging.getLogger(__name__).warning("特殊提问没有判断出来 (%s)", type(exc).__name__)
        return None
    if verdict not in {"right", "wrong", *(["short"] if short else ())} or not turn_rules.quoted(quote, [answer]):
        return {"verdict": "unclear", "quote": "", **({"because": because} if because and verdict == "unclear" else {})}
    return {"verdict": verdict, "quote": quote, **({"because": because} if because else {})}


async def _judged(pending: dict, probes: dict, answer: str) -> dict:
    if pending.get("type") == "check":
        found = await judge(live_check.JUDGE, live_check.facts_for(pending), answer)
        return {"type": "check", "id": pending["id"], **(found or {"verdict": "unclear", "quote": ""})}
    if "board_id" in pending:
        spoken = interview_slip.blunt(answer)
        if probes["disputed"] or spoken:
            return {"type": "slip", "verdict": "right", "quote": spoken or answer.strip()[:120]}
        found = await judge(interview_slip.JUDGE, interview_slip.facts_for(pending), answer)
        return {"type": "slip", **(found or {"verdict": "unclear", "quote": ""})}
    found = await judge(interview_revisit.JUDGE, pending["facts"], answer)
    return {"type": "revisit", "gap_id": pending["gap_id"], **(found or {"verdict": "unclear", "quote": ""})}


def _styled(out: dict) -> str:
    """他说了想让你怎么问，这一轮应的那一声。应完照样可以说别的事。"""
    reply = out["decision"].get("reply") or ""
    return reply if any(reply in pair for pair in guide.STYLED.values()) else ""


def _ask(out: dict, stage: dict, line: str) -> None:
    """把原本的下一问换成特殊提问。留在本环节，不带模型的引用。"""
    for key in ("move_to", "lead_in", "challenge_goal", "challenge_mode"):
        out.pop(key, None)
    line = _styled(out) + line
    out.update(followup_question=line, next_step=line, next_action="clarify", evidence_ids=[])
    decision = out["decision"]
    for key in ("probe", "basis_quote", "topic", "next_target", "wording_reason"):
        decision.pop(key, None)
    decision.update(intent="ask", wording="stage_prompt", source_turn_ids=[])


def _tell(out: dict, ready: dict, *, asks: bool | None = None) -> dict:
    """把核对结果附在这一轮上，页面据此摆出情形和对质记录。没跑出结论的没有记录可摆。"""
    if ready["kind"] != "unsure":
        out["live_check"] = {k: v for k, v in ready.items() if k != "type"}
    return {"id": ready["id"], "asks": ready["kind"] not in {"holds", "unsure"} if asks is None else asks, **({"owed": ready["turn_id"]} if ready.get("asked") else {})}


def settle_up(out: dict, probes: dict | None) -> None:
    """轮到他反问了，答应过真跑的那句这时才有结果：先告诉他，再答他现在问的。这是最后的机会，晚了面试就结束了。"""
    ready = (probes or {}).get("check")
    if not ready or not ready.get("asked") or not _answered(out):
        return
    said = live_check.line_for(ready, asks=False)
    if out.get("reply_source") or (out.get("decision") or {}).get("intent") == "ask_self":
        said += live_check.NOW_ASKED
    out["_probe"] = {"told": _tell(out, ready, asks=False)}
    out.update(followup_question=said + out["followup_question"], next_step=said + out["followup_question"])
    if out.get("move_to"):
        out["lead_in"] = said + (out.get("lead_in") or "")


def _left_behind(ready: dict, turns: list[dict], out: dict) -> bool:
    """他说完那句之后，已经在聊别的项目了。说对的不专门回头说一声；是他自己要换的，说错的也不拉他回去。都写进复盘。"""
    at = next((i for i, t in enumerate(turns) if t["turn_id"] == ready["turn_id"]), None)
    then, now = (turns[at].get("decision") or {}).get("project_id") if at is not None else None, out["decision"].get("project_id")
    if not then or not now or then == now:
        return False
    return ready["kind"] == "holds" or any(((t.get("decision") or {}).get("project_switch") or {}).get("project_id") for t in turns[at + 1:])


def _again(pending: dict, question: str, turns) -> str:
    """特殊提问他没听懂。核对结果照执行记录换句简单的说；别的换个说法就可能变了意思，原样再问一次。"""
    return live_check.simpler(pending, {t.get("followup_question") for t in turns}) if pending.get("type") == "check" else question


async def reworded(db, session_id: str, turns: list[dict], question_id: str, question: str, material: dict, stage_id: str) -> str | None:
    """点了“换个说法”。现在这一问是特殊提问时给出该说的话，不是就返回None，交给模型去换。"""
    if not await asking(db, session_id, question_id):
        return None
    probes = await snapshot(db, session_id, turns, question_id, material, last_stage=False, stage_id=stage_id)
    return _again(probes["pending"], question, turns) if probes and probes["pending"] else question


def _answered(out: dict) -> bool:
    return not out.get("control") and out.get("next_action") != "wait" and (out.get("decision") or {}).get("intent") != "rephrase"


async def respond(live, mission_id, plan, stage, turns, question, body, pace, last, generate):
    """包住一轮实时问答：先判断上一问是不是特殊提问，再决定下一问要不要换。"""
    probes = pace["probes"]
    pending = probes["pending"]
    ordinary = not (body.correction_of or body.source_check or (last or {}).get("challenge_receipt") or (last or {}).get("source_check"))
    cues = turn_rules.exchanges(body.answer) & _HELD
    # 回答特殊提问时说“不对”，是在作答，不能被当成纠正题目前提的场控话。说核对结果和他的意思不一样，照常当纠正。
    heard = body.model_copy(update={"reclaim_of": "probe"}) if pending and pending.get("type") != "check" and not cues else body
    checking = asyncio.create_task(_judged(pending, probes, body.answer)) if pending and ordinary else None
    try:
        out = await live(mission_id, plan, stage, turns, question, heard, pace, last, generate)
    except BaseException:
        if checking:
            checking.cancel()
        raise
    effects: dict = {}
    if runs := _promised(probes, out):
        effects["promised"] = runs["turn_id"]
    elif (runs := probes.get("runs")) and runs["known"] and (out["decision"].get("explain") or {}).get("source") == "run":
        effects["told"] = _tell(out, runs["known"], asks=False)
    if not _answered(out):
        if checking:
            checking.cancel()
        if pending and out["decision"].get("intent") == "rephrase":
            line = _again(pending, question, turns)
            out.update(followup_question=line, next_step=line)
        if effects:
            out["_probe"] = effects
        return out
    if checking:
        effects["judged"] = await checking
        if effects["judged"]["verdict"] == "unclear" and (out["decision"].get("help") or {}).get("level"):
            del effects["judged"]  # 说到一半卡住，这一轮给了提示，等他接着说完再判
    intent = out["decision"].get("intent")
    # 实战邀请可以晚一轮再提，这一问不能丢：它在本环节往往只有一次机会。
    # 他顺口问了一句，或者说到一半卡住，这一轮先把他的话接住，别的事晚一轮再说。
    free = not out["decision"].get("reply") or bool(_styled(out))
    onward = (ordinary and intent in {"ask", "next", "invite"} and out.get("next_action") in {"clarify", "advance", "challenge"}
              and not out["decision"].get("project_switch"))
    steady = onward and free
    admitted = ""
    if (judged := effects.get("judged")) and judged["type"] == "slip":
        if judged["verdict"] == "right":
            admitted = interview_slip.admission(pending)
        if out.get("next_action") == "clarify":
            # 模型顺着错误前提追问过去，会把假话当事实再说一遍，换一个方向。
            topic, prompt = _fresh(stage, turns, plan, question)
            _ask(out, stage, prompt or "这个函数里还有哪一步你最没把握？")
            if topic:
                out["decision"].update(topic=topic, wording="agenda")
    moving = bool(out.get("move_to"))
    time_left = pace.get("remaining_seconds", 0) > 40 and pace["spent_seconds"] < pace["budget_seconds"]
    room = steady and not admitted and (not moving and not checking or moving and time_left)
    ready, elsewhere = probes["check"], stage["id"] not in live_check.HEARD
    if ready and not ready.get("asked") and (elsewhere or _left_behind(ready, turns, out)):
        ready = None  # 换成聊动机、反问之后不再回头说代码。他问过对不对的，答应了就要回话
    # 他问过的那句，到点要换环节、或者已经在聊别的了，来不及细聊也要先告诉他结果，晚了面试就结束了。
    passing = bool(ready and ready.get("asked") and (elsewhere or moving and not time_left))
    if ready and not admitted and (onward if passing else steady and ready["kind"] in {"holds", "unsure"}):
        # 跑出来和他说的一样，或者来不及细聊，只在下一问前说一声，不占用这一问。
        effects["told"] = _tell(out, ready, asks=False)
        admitted = live_check.line_for(ready, asks=False)
        if not free:
            admitted += live_check.NOW_ASKED
            out["decision"]["reply"] = admitted + out["decision"]["reply"]
    elif room and ready:
        effects["told"] = _tell(out, ready)
        _ask(out, stage, live_check.line_for(ready))
    elif room and (probe := _next_probe(probes, stage)):
        _ask(out, stage, probe["line"])
        effects["asked"] = {"type": probe["type"], "gap_id": probe.get("gap_id")}
    if admitted:
        line = admitted + out["followup_question"]
        out.update(followup_question=line, next_step=line, **({"lead_in": admitted + (out.get("lead_in") or "")} if moving else {}))
    if effects:
        out["_probe"] = effects
    return out


def _fresh(stage, turns, plan, question):
    from proofpilot.domain.live_dialogue import active_records, next_topic

    return next_topic({**stage, "profile": plan["profile"]}, active_records(turns, plan["session_id"]), question)


async def commit(db, session_id: str, effects: dict, *, turn_id: str, next_question_id: str,
                 replacing: str | None = None) -> None:
    """和本轮记录同一事务写回。调用方提交。"""
    row = await db.get(Probes, session_id, with_for_update=True, populate_existing=True)
    if row is None:
        return
    promised = [dict(x) for x in row.data.get("promised", ())]
    if row.data.get("check"):
        await live_check.commit(db, session_id, effects, turn_id=turn_id, next_question_id=next_question_id, replacing=replacing)
        promised = [{**x, "told_turn": "" if replacing and x.get("told_turn") == replacing else x.get("told_turn", "")}
                    for x in promised if not replacing or x["turn_id"] != replacing]
        if (mark := effects.get("promised")) is not None and all(x["turn_id"] != (mark or turn_id) for x in promised):
            promised.append({"turn_id": mark or turn_id, "told_turn": ""})
        for x in promised:
            if x["turn_id"] == (effects.get("told") or {}).get("owed"):
                x["told_turn"] = turn_id

    async def gap_of(item):
        return await db.scalar(select(gaps.Gap).where(gaps.Gap.id == item["gap_id"], gaps.Gap.user_id == row.user_id)
                               .with_for_update())

    for item in row.data.get("revisit", ()):
        # 只听了半句就记到错位清单上的结果先退回去，再按说完整的话重判。
        if replacing and item.get("answer_turn") == replacing and (before := item.get("gap_before")) and (gap := await gap_of(item)):
            gaps.restore(gap, before)
    revisit = [dict(_without(x, replacing)) for x in row.data.get("revisit", ())]
    slip = dict(_without(row.data["slip"], replacing)) if row.data.get("slip") else None

    def target(mark):
        return slip if mark["type"] == "slip" else next((x for x in revisit if x["gap_id"] == mark["gap_id"]), None)

    if (mark := effects.get("judged")) and mark["type"] != "check" and (item := target(mark)) is not None:
        item.update(answer_turn=turn_id, verdict=mark["verdict"], quote=mark["quote"])
        if mark["type"] == "revisit" and mark["verdict"] != "unclear" and (gap := await gap_of(mark)) is not None:
            item["gap_before"] = gaps.snapshot(gap)
            if mark["verdict"] == "wrong":
                gaps.settle(gap, False, session_id)
            elif not mark.get("assisted"):  # 提示之后才说对的，不记成自己说对过
                gaps.noted(gap, session_id)
    if (mark := effects.get("asked")) and (item := target(mark)) is not None:
        item["question_id"] = next_question_id
    row.data = {**row.data, "revisit": revisit, "slip": slip, **({"promised": promised} if promised else {})}


async def asking(db, session_id: str, question_id: str, *, slip=False) -> bool:
    """当前这一问是不是特殊提问。用于禁止改写题面。slip为真时只认故意说错的那一问。"""
    row = await db.get(Probes, session_id)
    items = [*(() if slip else row.data.get("revisit", ())), row.data.get("slip") or {}] if row else []
    return any(x.get("question_id") == question_id for x in items) or not slip and await live_check.asking(db, session_id, question_id)


def _still_said(answer: dict, quote: str | None) -> bool:
    """当时据此判断的那一答还算不算数。停用、撤回了，或者更正以后没有那句了，判断和原话都不再给。"""
    return not answer.get("muted") and ("first_said" not in answer or bool(quote) and quote in answer["answer"])


async def report(db, user_id: int, mission_id: str, turns: list[dict], finished: set[str]) -> dict[str, dict]:
    """复盘里揭晓。只给已经结束的场次；进行中的场次什么都不返回。"""
    rows = await db.scalars(select(Probes).where(Probes.user_id == user_id, Probes.mission_id == mission_id))
    out: dict[str, dict] = {}
    by_id = {t["turn_id"]: t for t in turns}
    for row in rows:
        if row.session_id not in finished:
            continue
        revisits = []
        for item in row.data.get("revisit", ()):
            if not item.get("question_id"):
                continue
            gap = await db.scalar(select(gaps.Gap).where(gaps.Gap.id == item["gap_id"], gaps.Gap.user_id == user_id))
            if gap is None:
                continue
            answer = by_id.get(item.get("answer_turn"), {})
            kept = _still_said(answer, item.get("quote"))
            revisits.append({
                "gap": gaps.public(gap), "question": item["question"], "turn_id": item.get("answer_turn", "") if kept else "",
                "said": (item.get("quote") or (answer.get("answer") or "")[:160]) if kept else "", "verdict": item.get("verdict") or "unclear" if kept else "unclear",
            })
        entry: dict = {"revisits": revisits}
        slip = row.data.get("slip")
        if slip is not None:
            entry["slip"] = {"asked": False}
            if slip.get("question_id") and await interview_slip.alive(db, slip):
                answer = by_id.get(slip.get("answer_turn"), {})
                kept = _still_said(answer, slip.get("quote"))
                disputed = any((t.get("decision") or {}).get("intent") == "dispute" and not t.get("muted")
                               and t.get("question_id") == slip["question_id"] for t in turns)
                entry["slip"] = {
                    "asked": True, "caught": disputed or kept and slip.get("verdict") == "right", "turn_id": slip.get("answer_turn", "") if kept else "",
                    "line": slip["line"], "claim": slip["claim"], "fact": slip["fact"], "conditions": slip["conditions"],
                    "observed": slip["observed"], "scenario": slip["scenario"], "board_id": slip["board_id"],
                    "said": (answer.get("answer") or "")[:160] if kept else "",
                }
        if row.data.get("check"):
            entry["checks"] = [{**item, "assisted": bool(by_id.get(item["answer_turn"], {}).get("assisted"))}
                               for item in await live_check.report(db, row.session_id, turns, outdated=True)]
        out[row.session_id] = entry
    return out


async def reveal(db, session_id: str) -> None:
    """场次结束时在那条回答上记一笔，之后讲评和导出都知道它的前提是假的。进行中写上去等于提前揭晓。调用方提交。"""
    row = await db.get(Probes, session_id)
    slip = (row.data.get("slip") if row else None) or {}
    if slip.get("answer_turn") and (turn := await db.get(Record, slip["answer_turn"])) is not None:
        turn.data = {**turn.data, "premise_slip": True, "summary": f"{PREMISE_NOTE}实际是：{slip['fact'].rstrip('。')}。"}


async def forget(db, *, mission_id: str, refs: set[str]) -> None:
    """材料撤回后，删掉用到它的假话和核对过的话。错位条目本身由错位清单删。"""
    await live_check.forget(db, mission_id=mission_id, refs=refs)
    for row in await db.scalars(select(Probes).where(Probes.mission_id == mission_id).with_for_update()):
        if set((row.data.get("slip") or {}).get("refs", ())) & refs:
            row.data = {**row.data, "slip": None}
