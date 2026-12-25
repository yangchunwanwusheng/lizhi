"""你走之后：你以为他们记住了什么，和他们真正带走了什么。

三位听众只听过这段话，没看过简历；拍板的人只看得到三段转述。模型负责听、转述和对照，
引文有没有出处、选得对不对、这件事丢在哪一步，都在这里用代码判定。
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from uuid import uuid4

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, delete, select
from sqlalchemy.exc import IntegrityError

from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.db import Base, db_manager
from proofpilot.core.errors import InvalidInputError, ResourceNotFoundError, StateConflictError
from proofpilot.domain import casefile, gaps, relay
from proofpilot.domain.models import Record
from proofpilot.domain.quotes import locate
from proofpilot.domain.repository import owned

LISTENERS = {"lead": "技术负责人", "hr": "招聘同事", "peer": "隔壁组负责人"}
VOICES = {"lead": "技术二面", "hr": "综合面", "peer": "技术一面"}
KEEP, LONGEST = 200, 40_000
WHY = {
    "timeout": "听众想得太久，这次没等到结果。原话还在，可以再放一遍。",
    "busy": "听众都在忙，请稍后再放一遍。",
    "connect": "没连上模型服务，请稍后再试。",
    "offline": "还没有接上模型，听众到不了场。可以先听示例。",
}


class EchoRun(Base):
    """一次试听。log按步骤存模型给出的原始结果，判定在读取时计算，规则改进后旧记录也能重算。"""

    __tablename__ = "proofpilot_echo_runs"
    __table_args__ = (UniqueConstraint("user_id", "request_id", name="uq_pp_echo_request"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=True, index=True)
    previous_id = Column(String(32), ForeignKey("proofpilot_echo_runs.id", ondelete="SET NULL"), nullable=True)
    gap_id = Column(String(32), ForeignKey("proofpilot_gaps.id", ondelete="SET NULL"), nullable=True)
    request_id = Column(String(32), nullable=False)
    source = Column(JSON, nullable=False, default=dict)
    lines = Column(JSON, nullable=False)
    points = Column(JSON, nullable=False)
    guess = Column(Integer, nullable=True)
    log = Column(JSON, nullable=False, default=dict)
    disputes = Column(JSON, nullable=False, default=list)
    state = Column(String(16), nullable=False, default="running")
    why = Column(String(32), nullable=False, default="")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


@cache
def samples() -> list[dict]:
    """示例原话。recorded是一次真实运行的完整记录，没有接模型时用它展示，界面会标明。"""
    path = Path(__file__).with_name("echo_samples.json")
    return json.loads(path.read_text("utf-8")) if path.is_file() else []


def sample(name: str) -> dict:
    found = next((s for s in samples() if s["name"] == name), None)
    if found is None:
        raise ResourceNotFoundError("找不到这个示例。")
    return found


def split_lines(text: str) -> list[dict]:
    """粘贴的文字可以带“面试官：”“候选人：”，不带就全部算本人说的。"""
    out: list[dict] = []
    for raw in re.split(r"\n+", text.strip()):
        found = re.match(r"\s*(面试官|考官|问|Q|候选人|我|答|A)\s*[：:]\s*", raw)
        body = raw[found.end():].strip() if found else raw.strip()
        if not body:
            continue
        who = "them" if found and found[1] in {"面试官", "考官", "问", "Q"} else "me"
        if not found and out:
            who = out[-1]["who"]
        out.append({"who": who, "text": body[:6000]})
    return out


def _latest(records, kind):
    return next((r for r in reversed(records) if r.kind == kind), None)


async def _records(db, mission_id: str, user_id: int):
    await owned(db, mission_id, user_id)
    return list(await db.scalars(select(Record).where(Record.mission_id == mission_id).order_by(Record.created_at, Record.id)))


def _finished(records) -> list[str]:
    done = [r.data.get("session_id") for r in records if r.kind == "event" and r.data.get("action") == "studio_interview" and r.data.get("status") == "finished"]
    return list(dict.fromkeys(s for s in reversed(done) if s))


def _spoken(records, sid: str, choices) -> tuple[list[dict], set[str]]:
    from proofpilot.api.routers.studio import _interview_turns
    from proofpilot.domain.reporting.interview_notes import select_answers

    lines, refs, turns = [], set(), _interview_turns(records)
    veil = casefile.veiled(turns, choices, records, sid=sid)
    for turn in select_answers(casefile.spoken(turns, choices), sid):
        answer = str(turn.get("answer") or "").strip()
        if not answer or turn.get("muted"):
            continue
        if question := str(turn.get("question") or "").strip():
            lines.append({"who": "them", "text": veil(question[:1500])})
        lines.append({"who": "me", "text": answer[:6000]})
        refs.add(turn["turn_id"])
    return lines, refs


def _clauses(text: str) -> list[str]:
    parts = [p.strip(" ，,。;；、") for p in re.split(r"[。；;\n]+", text or "")]
    return [p for p in parts if 6 <= len(p) <= 90]


async def sources(db, user_id: int, mission_id: str) -> dict:
    """能拿去试听的场次，以及档案里已经由本人确认、可以选作“希望他们记住”的事。"""
    records, choices, talks = await _records(db, mission_id, user_id), await casefile.choices_for(db, mission_id), []
    for index, sid in enumerate(_finished(records)[:8]):
        lines, _ = _spoken(records, sid, choices)
        said = sum(len(x["text"]) for x in lines if x["who"] == "me")
        if said >= 40:
            talks.append({"id": sid, "answers": sum(x["who"] == "me" for x in lines), "chars": said, "latest": index == 0})
    ideas: list[dict] = []
    dossier = _latest(records, "dossier")
    for project in (casefile.own_projects(dossier, records, choices) if dossier else ()):
        for kind, field in (("mine", "contribution"), ("result", "result"), ("shared", "shared"), ("limit", "exclusions")):
            for text in _clauses(project.get(field, ""))[:3]:
                ideas.append({"text": text, "kind": kind, "project": project.get("name", "")})
    return {"talks": talks, "ideas": ideas[:12]}


async def _again(db, body, user_id) -> dict:
    """改了哪句就只换哪句。沿用同一套题，听众全部换新。"""
    previous = await find(db, body.previous_id, user_id)
    lines = [dict(x) for x in previous.lines]
    for edit in body.edits:
        if not 0 <= edit.line < len(lines) or lines[edit.line]["who"] != "me":
            raise InvalidInputError("只能改自己说的话。")
        lines[edit.line]["text"] = edit.text.strip()
    if previous.source.get("kind") == "session" and previous.mission_id:
        lines = await _as_chosen(db, previous, user_id, lines, {e.line for e in body.edits})
    asked = previous.log.get("questions")
    return {"lines": lines, "points": previous.points, "source": previous.source, "mission_id": previous.mission_id, "gap_id": previous.gap_id,
            "previous_id": previous.id, "log": {"questions": asked} if asked else {}}


async def _as_chosen(db, previous, user_id, lines, edited) -> list[dict]:
    """拿上一次的原话再放一遍时，他在案卷里停用、撤回的那几答不再带上，更正过的用新说法。这一次刚改的那几句照他改的来。"""
    from proofpilot.api.routers.studio import _interview_turns

    records, choices = await _records(db, previous.mission_id, user_id), await casefile.choices_for(db, previous.mission_id)
    turns = _interview_turns(records)
    sid = previous.source.get("session_id")
    rulings = {said: casefile.ruling(choices, t["turn_id"]) for t in turns if t.get("session_id") == sid for said in casefile.spellings(choices, t)}
    veil, out = casefile.veiled(turns, choices, records, sid=sid), []
    for index, line in enumerate(lines):
        if index in edited:
            out.append(line)
            continue
        state, text = rulings.get(casefile.spelled(line["text"]), ("on", "")) if line["who"] == "me" else ("on", "")
        if state != "on":
            if out and out[-1]["who"] == "them":
                out.pop()
            continue
        out.append({**line, "text": text or (veil(line["text"]) if line["who"] == "them" else line["text"])})
    return out


async def _fresh(db, body, user_id) -> dict:
    gap = await gaps.owned_gap(db, body.gap_id, user_id) if body.gap_id else None
    if gap is not None and gap.kind != "retell":
        raise InvalidInputError("这条错位要在别处再验。")
    mission_id, refs, extra = body.mission_id, set(), {}
    if body.kind == "session":
        if not mission_id:
            raise InvalidInputError("请先选择一场面试。")
        records = await _records(db, mission_id, user_id)
        if body.session_id not in _finished(records):
            raise InvalidInputError("结束面试后才能听他们怎么转述。")
        lines, refs = _spoken(records, body.session_id, await casefile.choices_for(db, mission_id))
        refs |= {r.id for r in records if r.kind == "interview_plan" and r.data.get("session_id") == body.session_id}
        title, extra = "刚做完的面试", {"session_id": body.session_id}
    elif body.kind == "sample":
        chosen = sample(body.sample)
        lines, title, mission_id = split_lines(chosen["text"]), chosen["title"], None
    else:
        lines, title = split_lines(body.text), "再讲一遍" if gap else "现场讲的一段"
        if mission_id:
            await owned(db, mission_id, user_id)
    if mission_id and (dossier := await db.scalar(
            select(Record.id).where(Record.mission_id == mission_id, Record.kind == "dossier").order_by(Record.created_at.desc(), Record.id.desc()).limit(1))):
        refs.add(dossier)
    wanted = [gap.thought] if gap else body.points
    points = [{"id": f"p{i}", "text": re.sub(r"\s+", " ", p).strip()} for i, p in enumerate(dict.fromkeys(wanted), 1)]
    if not points:
        raise InvalidInputError("先写下至少一件你希望他们记住的事。")
    return {"lines": lines, "points": points, "source": {"kind": body.kind, "title": title, "refs": sorted(refs), **extra}, "mission_id": mission_id,
            "gap_id": gap.id if gap else None, "log": {}}


async def start(db, user_id: int, body) -> EchoRun:
    prior = await db.scalar(select(EchoRun).filter_by(user_id=user_id, request_id=body.request_id))
    if prior is not None:
        return prior
    relay.admit(WHY)
    made = await (_again if body.previous_id else _fresh)(db, body, user_id)
    made["lines"] = [{"who": x["who"], "text": x["text"], "id": i} for i, x in enumerate(x for x in made["lines"] if x["text"].strip())]
    if sum(len(x["text"]) for x in made["lines"] if x["who"] == "me") < 20:
        raise InvalidInputError("这段话太短，听众还没听清你做了什么。至少说两三句。")
    if sum(len(x["text"]) for x in made["lines"]) > LONGEST:
        raise InvalidInputError("这段话太长，请选其中一个项目的问答。")
    row = EchoRun(user_id=user_id, request_id=body.request_id, guess=body.guess, state="running", **made)
    try:
        async with db.begin_nested():
            db.add(row)
    except IntegrityError:
        return await db.scalar(select(EchoRun).filter_by(user_id=user_id, request_id=body.request_id))
    extra = await db.scalars(select(EchoRun.id).where(EchoRun.user_id == user_id).order_by(EchoRun.created_at.desc()).offset(KEEP))
    if stale := list(extra):
        await db.execute(delete(EchoRun).where(EchoRun.id.in_(stale)))
    return row


def launch(row: EchoRun) -> None:
    payload = {"request_id": uuid4().hex, "lines": [{"who": x["who"], "text": x["text"]} for x in row.lines], "points": row.points,
               "questions": (row.log or {}).get("questions")}
    relay.launch(EchoRun, row.id, row.log, "/echo", payload, fold, _finish)


def fold(log: dict, item: dict) -> dict:
    """把一行事件并入记录。只保存判定需要的字段。"""
    log, kind, who = dict(log), item.get("event"), item.get("listener")
    if who is not None and who not in LISTENERS:
        return log
    if kind == "quiz":
        log.update(questions=item["questions"], key=item["key"])
    elif kind == "note":
        log["notes"] = {**log.get("notes", {}), who: {"lines": item["lines"], "puzzled": item.get("puzzled", "")}}
    elif kind == "heard":
        log["heard"] = {**log.get("heard", {}), who: item["answers"]}
    elif kind == "carried":
        log["carried"] = {**log.get("carried", {}), who: item["items"]}
    elif kind == "added":
        log["added"] = {**log.get("added", {}), who: item["items"]}
    elif kind == "check":
        log["check"] = item["items"]
    elif kind == "memory":
        log["memory"] = {"remember": item["remember"], "ask": item["ask"]}
    elif kind == "lost":
        log["lost"] = [*log.get("lost", ()), item.get("step", "")]
    elif kind == "end":
        log.update(usage=item.get("usage"), model=item.get("model"))
    return log


async def _finish(run_id: str, log: dict) -> None:
    if len(log.get("notes", {})) < 2 or not log.get("carried") or not log.get("key"):
        raise relay.Lost("failed")
    async with db_manager.get_async_session_context() as db:
        row = await db.scalar(select(EchoRun).where(EchoRun.id == run_id).with_for_update())
        if row is None:
            return
        row.log, row.state = log, "done"
        if row.gap_id and (gap := await db.scalar(select(gaps.Gap).where(gaps.Gap.id == row.gap_id).with_for_update())):
            gaps.settle(gap, all(p["stage"] == "landed" for p in judge(row.lines, row.points, log)), row.id)
        await db.commit()


def judge(lines, points, log, disputes=()) -> list[dict]:
    """逐件判定丢在哪一步。引文在原话里找不到的，一律不算数。"""
    mine = [(x["id"], x["text"]) for x in lines if x["who"] == "me"]
    key, notes = log.get("key") or {}, log.get("notes") or {}
    spoken = {x["id"]: x for x in log.get("check") or ()}
    skip = {(d["point"], d["listener"]) for d in disputes}
    rows = []
    for point in points:
        pid = point["id"]
        said = spoken.get(pid, {})
        spans = locate(said.get("quote", ""), mine)
        level = said.get("said") if said.get("said") == "no" or spans else None
        heard, carried = {}, {}
        for who in LISTENERS:
            for a in (log.get("heard") or {}).get(who, ()):
                if a["id"] == pid:
                    got = (key.get(who, {}).get(pid) or {}).get(a["choice"].strip().upper()[:1])
                    heard[who] = "none" if got is None else "void" if not locate(a["quote"], mine) else "right" if got == "truth" else "wrong"
            for c in (log.get("carried") or {}).get(who, ()):
                if c["id"] != pid or who not in notes:
                    continue
                at = locate(c["quote"], [(i, x["say"]) for i, x in enumerate(notes[who]["lines"])])
                state = c["carried"]
                if state != "no" and not at:
                    state = "no"
                if state == "reversed" and (pid, who) in skip:
                    state = "disputed"
                carried[who] = {"state": state, "at": sorted({s["line"] for s in at}), "lost": c.get("lost", "").strip()[:30] if state == "partly" else ""}
        full, part, turned = (sum(c["state"] == s for c in carried.values()) for s in ("full", "partly", "reversed"))
        got, wrong = sum(h == "right" for h in heard.values()), sum(h == "wrong" for h in heard.values())
        if turned >= 2 or (turned and wrong):
            stage = "reversed"
        elif full >= 2:
            stage = "landed"
        elif level in (None, "no") and got <= 1 and not full:
            stage = "unsaid"
        elif got <= 1:
            stage = "unclear"
        elif full or part:
            stage = "thinned"
        else:
            stage = "dropped"
        rows.append({"id": pid, "text": point["text"], "stage": stage, "said": level, "spans": spans, "heard": heard, "carried": carried,
                     "full": full, "understood": got})
    return rows


async def find(db, run_id: str, user_id: int, *, lock: bool = False) -> EchoRun:
    query = select(EchoRun).where(EchoRun.id == run_id, EchoRun.user_id == user_id)
    row = await db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ResourceNotFoundError("找不到这次试听。")
    return row


def _notes(row) -> list[dict]:
    mine = [(x["id"], x["text"]) for x in row["lines"] if x["who"] == "me"]
    out = []
    for who, name in LISTENERS.items():
        if note := (row["log"].get("notes") or {}).get(who):
            said = [{"say": x["say"], "spans": locate(x["quote"], mine)} for x in note["lines"]]
            over = []
            for x in (row["log"].get("added") or {}).get(who, ()):
                # 指不到转述里的哪一句，就不拿它提醒本人
                if at := sorted({s["line"] for s in locate(x["say"], [(i, y["say"]) for i, y in enumerate(note["lines"])])}):
                    over.append({"claim": x["claim"].strip(), "at": at, "spans": locate(x["quote"], mine)})
            out.append({"listener": who, "name": name, "lines": said, "puzzled": note["puzzled"].strip(), "over": over})
    return out


def picture(row: dict) -> dict:
    """界面看到的全部内容。row可以来自数据库，也可以来自随产品附带的示例记录。"""
    log = row["log"] or {}
    done = row["state"] == "done"
    out = {
        "id": row["id"], "state": row["state"], "title": row["source"].get("title", ""), "kind": row["source"]["kind"], "mission_id": row.get("mission_id"),
        "lines": row["lines"], "points": row["points"], "guess": row.get("guess"), "notes": _notes(row), "previous": row.get("previous_id"),
        "heard": sorted(log.get("heard") or {}), "carried": sorted(log.get("carried") or {}), "memory": log.get("memory"),
        "why": "" if row["state"] != "failed" else WHY.get(row.get("why", ""), "这次没有听完。原话还在，可以再放一遍。"),
        "created_at": row.get("created_at"),
    }
    if done:
        out["rows"] = judge(row["lines"], row["points"], log, row.get("disputes") or ())
        out["landed"] = sum(r["stage"] == "landed" for r in out["rows"])
        out["questions"] = [{"id": q["id"], "question": q["question"]} for q in log.get("questions") or ()]
        out["lost"] = log.get("lost") or []
        out["usage"], out["model"] = log.get("usage"), log.get("model")
    return out


def plain(row: EchoRun) -> dict:
    return {"id": row.id, "state": row.state, "source": row.source, "mission_id": row.mission_id, "lines": row.lines, "points": row.points,
            "guess": row.guess, "log": row.log, "previous_id": row.previous_id, "disputes": row.disputes, "why": row.why,
            "created_at": format_utc_datetime(relay.aware(row.created_at))}


async def view(db, row: EchoRun) -> dict:
    out = picture(plain(row))
    if row.state == "done" and row.previous_id and (before := await db.get(EchoRun, row.previous_id)) and before.state == "done":
        earlier = {r["id"]: r for r in judge(before.lines, before.points, before.log, before.disputes)}
        out["before"] = {"id": before.id, "memory": before.log.get("memory"), "rows": list(earlier.values()),
                         "landed": sum(r["stage"] == "landed" for r in earlier.values())}
        for r in out["rows"]:
            r["change"] = compare(earlier.get(r["id"]), r)
    out["kept"] = sorted(await _kept(db, row))
    return await _without_taken(db, row, out)


async def _without_taken(db, row, out: dict) -> dict:
    """他后来撤回的话，从这次试听里盖住；改过口的写明这是按旧说法听的。库里的记录不动。"""
    refs = set((row.source or {}).get("refs", ()))
    if not row.mission_id or row.source.get("kind") != "session":
        return out
    choices = await casefile.choices_for(db, row.mission_id)
    taken, veil = await casefile.withdrawn(db, row.mission_id, row.source.get("session_id"))
    if any(casefile.revised(choices, r) > casefile.stamped(row.created_at) for r in refs):
        out = {**out, "basis_note": casefile.OLD_WORDS}
    if not taken and not veil:
        return out
    whole = {x["id"] for x in out["lines"] if x["who"] == "me" and casefile.spelled(x["text"]) in taken}
    hidden = {x["id"] for x in out["lines"] if x["who"] == "me" and (x["id"] in whole or veil.quotes(x["text"]))}
    out = {**out, "lines": [{**x, "text": "这一答已撤回。"} if x["id"] in whole else x for x in out["lines"]]}

    def shown(value):
        """盖过的那几行字数变了，原先标的位置不能再用。"""
        if isinstance(value, dict):
            return {k: [s for s in v if s["line"] not in hidden] if k == "spans" else shown(v) for k, v in value.items()}
        return [shown(v) for v in value] if isinstance(value, list) else value
    return veil(shown(out))


def compare(before: dict | None, now: dict) -> str:
    """只差一位听众属于正常波动，不当成变好或变差。"""
    if before is None:
        return "same"
    order = {"reversed": 0, "unsaid": 1, "unclear": 2, "dropped": 3, "thinned": 4, "landed": 5}
    gain, step = now["full"] - before["full"], order[now["stage"]] - order[before["stage"]]
    if gain >= 2 or (step >= 2 and gain >= 0):
        return "better"
    if gain <= -2 or (step <= -2 and gain <= 0):
        return "worse"
    return "same"


LOST = {
    "reversed": "转述里成了相反的意思", "unsaid": "没有说出口", "unclear": "说了，但听众没听明白",
    "dropped": "听懂了，但没有人转述", "thinned": "只被转述了一部分",
}


def _gap_key(row: EchoRun, text: str) -> str:
    return f"{row.mission_id or 'talk'}:{text}"


async def _kept(db, row: EchoRun) -> set[str]:
    from hashlib import sha256

    keys = {sha256(f"retell:{row.mission_id or ''}:{_gap_key(row, p['text'])}".encode()).hexdigest(): p["id"] for p in row.points}
    found = await db.scalars(select(gaps.Gap.key).where(gaps.Gap.user_id == row.user_id, gaps.Gap.key.in_(list(keys)), gaps.Gap.state != "archived"))
    return {keys[k] for k in found}


async def keep(db, row: EchoRun, point_id: str) -> None:
    """记进错位清单。第二天换一段话再讲给新听众，讲到了才算过。"""
    if row.state != "done":
        raise StateConflictError("等他们说完再记。")
    found = next((r for r in judge(row.lines, row.points, row.log, row.disputes) if r["id"] == point_id), None)
    if found is None:
        raise ResourceNotFoundError("找不到这件事。")
    if found["stage"] == "landed":
        raise InvalidInputError("这件事已经传到了，不用记。")
    await gaps.record(db, user_id=row.user_id, kind="retell", mission_id=row.mission_id, key=_gap_key(row, found["text"]),
                      thought=found["text"], **_finding(row, found))


def _finding(row: EchoRun, found: dict) -> dict:
    said = next((row.lines[s["line"]]["text"][s["start"]: s["end"]] for s in found["spans"]), "")
    return {
        "actual": LOST[found["stage"]], "family": found["stage"],
        "source": {"id": row.id, "kind": row.source["kind"], "title": row.source.get("title", ""), "refs": row.source.get("refs", [])},
        "evidence": [{"stage": found["stage"], "full": found["full"], "understood": found["understood"], "said": said[:200]}],
    }


async def leaving(db, *, mission_id: str, refs: set[str]) -> tuple[list[gaps.Gap], list[tuple[gaps.Gap, dict]]]:
    """refs要删掉时，哪些错位跟着走；别的试听也发现过的不走，给出那一次的记录。"""
    gone, elsewhere = [], []
    for gap in await db.scalars(select(gaps.Gap).where(gaps.Gap.mission_id == mission_id, gaps.Gap.kind == "retell")):
        if not set((gap.source or {}).get("refs", ())) & refs:
            continue
        for mark in reversed(gap.history or ()):
            run = await db.get(EchoRun, mark["ref"]) if mark["event"] in {"found", "again"} and mark.get("ref") else None
            if run is None or run.user_id != gap.user_id or set(run.source.get("refs", ())) & refs:
                continue
            if other := next((r for r in judge(run.lines, run.points, run.log, run.disputes)
                              if r["text"] == gap.thought and r["stage"] != "landed"), None):
                elsewhere.append((gap, _finding(run, other)))
                break
        else:
            gone.append(gap)
    return gone, elsewhere


async def dispute(db, row: EchoRun, point_id: str, listener: str) -> None:
    """本人不认同“说成了相反的意思”时，这条不再计入，原判保留可查。"""
    if row.state != "done" or listener not in LISTENERS or point_id not in {p["id"] for p in row.points}:
        raise InvalidInputError("这条不能标记。")
    mark = {"point": point_id, "listener": listener}
    if mark not in [{k: d[k] for k in ("point", "listener")} for d in row.disputes]:
        row.disputes = [*row.disputes, {**mark, "at": format_utc_datetime(utc_now())}]


async def listing(db, user_id: int, mission_id: str | None = None) -> list[dict]:
    query = select(EchoRun).where(EchoRun.user_id == user_id)
    if mission_id:
        query = query.where(EchoRun.mission_id == mission_id)
    out, veils = [], {}
    for row in await db.scalars(query.order_by(EchoRun.created_at.desc()).limit(12)):
        relay.settle_stale(row)
        key = (row.mission_id, (row.source or {}).get("session_id"))
        if row.mission_id and key not in veils:
            veils[key] = (await casefile.withdrawn(db, *key))[1]
        veil = veils.get(key) or (lambda x: x)
        rows = judge(row.lines, row.points, row.log, row.disputes) if row.state == "done" else []
        out.append({"id": row.id, "state": row.state, "title": row.source.get("title", ""), "total": len(row.points), "landed": sum(r["stage"] == "landed" for r in rows),
                    "remember": veil((row.log.get("memory") or {}).get("remember", "")), "created_at": format_utc_datetime(relay.aware(row.created_at))})
    return out


async def forget(db, *, mission_id: str, refs: set[str]) -> int:
    """材料撤回后，删去用到它的试听。正在进行的会在下一次保存时自行停止。"""
    rows = await db.execute(select(EchoRun.id, EchoRun.source).where(EchoRun.mission_id == mission_id))
    gone = [key for key, source in rows if set((source or {}).get("refs", ())) & refs]
    if gone:
        await db.execute(delete(EchoRun).where(EchoRun.id.in_(gone)))
    return len(gone)

