"""把录好的一场面试导成“看一场完整的面试”那一页用的数据。

只读数据库的副本，不动原件，也不调用模型。页面要摆的字段在下面一项项列着，没列的不导出，
两边说的话原样照抄。写出文件之前再查一遍，有编号、本机路径、邮箱或密钥就停下。

在仓库根目录运行。不给投递编号时，只列出库里有哪些投递和场次：
  uv --directory backend run --locked python ../scripts/export_sample.py <数据库文件>
  uv --directory backend run --locked python ../scripts/export_sample.py <数据库文件> <投递编号> <第一场编号> [第二场编号]
"""

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "frontend/src/product/sampleInterview.json"
CHINA = timezone(timedelta(hours=8))

TURN = ("question", "answer", "followup_question", "stage_id", "next_action", "control", "control_label", "control_text", "move_to")
DECISION = ("intent", "interaction", "clarity", "pace", "reply", "probe")
CHECK = ("kind", "text", "quote", "when", "observed", "scene", "outcome", "entry", "altered")
POINT = ("label", "question", "quote", "excerpt", "note", "practice", "know", "variant", "stage")
LEAKS = {
    "编号": r"\b[0-9a-f]{24,}\b",
    "本机路径": r"[A-Za-z]:\\\\|/Users/|/home/",
    "邮箱": r"[\w.+-]+@[\w-]+\.\w+",
    "密钥": r"\bsk-[\w-]{8,}|(?i:api[_-]?key|bearer )",
}


def pick(row: dict, names) -> dict:
    """只留有内容的字段。"""
    return {name: row[name] for name in names if row.get(name) not in (None, "", [], {}, False)}


def the_decision(row: dict) -> dict:
    kept = pick(row, DECISION)
    if (help_ := row.get("help")) and help_.get("level"):
        kept["help"] = pick(help_, ("level", "asked", "let_go"))
    if explain := row.get("explain"):
        kept["explain"] = pick(explain, ("kind", "source"))
    if (tempo := row.get("tempo")) and tempo.get("changed"):
        kept["tempo"] = pick(tempo, ("gear", "why", "changed"))
    if (tryout := row.get("tryout")) and tryout.get("used"):
        kept["tryout"] = {"used": True}
    return kept


def the_turn(row: dict, ids: dict) -> dict:
    out = {"turn_id": ids[row["turn_id"]], **pick(row, TURN), "at": round(row.get("end_elapsed") or 0)}
    if row.get("assisted"):
        out["assisted"] = pick(row["assisted"], ("level",))
    if row.get("live_check"):
        out["live_check"] = pick(row["live_check"], CHECK)
    if decision := the_decision(row.get("decision") or {}):
        out["decision"] = decision
    if row.get("evidence_ids"):
        out["evidence_ids"] = row["evidence_ids"]
    return out


def the_stage(row: dict, seconds: dict) -> dict:
    out = {**pick(row, ("id", "title", "host")), "seconds": seconds.get(row["id"], 0)}
    if probe := row.get("probe"):
        out["code"] = pick(probe, ("path", "symbol", "line_start", "unified_diff", "before_code", "after_code"))
    return out


def the_review(found: dict, ids: dict) -> dict:
    asked = {row["turn_id"]: ids[row["turn_id"]] for row in found["turns"]}
    return {
        "conclusion": pick(found["conclusion"], ("level", "headline", "basis")),
        "gaps": [
            {"turn_id": asked.get(row["turn_id"], ""), **pick(row, POINT), **({"assisted": True} if row.get("assisted") else {})}
            for row in found["points"]
            if row["kind"] == "gap"
        ],
        "turns": [
            {
                "turn_id": asked[row["turn_id"]],
                **pick(row, ("label", "stage", "grade", "note", "more")),
                **({"assisted": True} if row.get("assisted") else {}),
            }
            for row in found["turns"]
        ],
    }


def the_learning(found: dict, items: list) -> dict:
    """学到的、试过没用的。两种问法的对照只留一对，问的要是一件事，和产品里的规则一样。"""
    from proofpilot.domain.approach_rules import same_ask

    known = {row["id"]: row for row in items}
    trying = []
    for row in found.get("trying") or []:
        item = known.get(row["id"]) or {}
        found_trial = item.get("trial") or {}
        pair = next((p for p in found_trial.get("pairs") or [] if same_ask(p["before"], p["after"])), {})
        trial = pick(found_trial, ("wins", "ties", "losses")) | pick(pair, ("before", "after"))
        trying.append({"line": row["line"], **pick(item, ("why", "quotes")), "state": "trying", **({"trial": trial} if trial else {})})
    out = {"trying": trying, "dropped": [pick(row, ("line", "why")) for row in found.get("dropped") or []]}
    if tried := found.get("tryout"):
        out["tryout"] = {**pick(tried, ("line", "why", "quotes", "state", "note", "verdict")), "rows": tried.get("rows") or [], "can": []}
    return out


def the_session(sid: str, report: dict, learned: dict, items: list) -> tuple[dict, list[str], datetime]:
    line = next(row for row in report["interview_timelines"] if row["session_id"] == sid)
    turns = [row for row in report["turns"] if row.get("session_id") == sid and not row.get("retracted")]
    ids = {row["turn_id"]: f"t{n}" for n, row in enumerate(turns, 1)}
    seconds = {row["id"]: round(row.get("seconds") or 0) for row in line["stage_history"]}
    met = {row["stage_id"] for row in turns}
    found = next(row for row in report["session_feedback"] if row["session_id"] == sid)
    checks = (report["probes"].get(sid) or {}).get("checks") or []
    began, ended = (datetime.fromisoformat(line[name]) for name in ("started_at", "finished_at"))
    return (
        {
            "seconds": round((ended - began).total_seconds()),
            "stages": [the_stage(row, seconds) for row in line["plan"]["stages"] if row["id"] in met],
            "turns": [the_turn(row, ids) for row in turns],
            "review": the_review(found, ids),
            "checks": [
                {"id": f"c{n}", "turn_id": ids.get(row["turn_id"], ""), **pick(row, (*CHECK, "told", "verdict", "said", "assisted"))}
                for n, row in enumerate(checks, 1)
            ],
            "learning": the_learning(learned, items),
        },
        sorted({row["model"] for row in turns if row.get("model")}),
        began,
    )


async def read(args) -> dict | None:
    from sqlalchemy import select

    from proofpilot.api.routers import approach, studio
    from proofpilot.api.routers.studio import User
    from proofpilot.core.db import db_manager
    from proofpilot.domain.models import Mission

    db_manager.initialize(os.environ["DATABASE_URL"])
    try:
        async with db_manager.get_async_session_context() as db:
            for user in await db.scalars(select(User)):
                missions = list(await db.scalars(select(Mission.id).where(Mission.user_id == user.id)))
                if not args.mission:
                    for mission in missions:
                        report = await studio.generate_studio_report(mission, user, db)
                        for row in report["interview_timelines"]:
                            print("投递", mission, "场次", row["session_id"], row["started_at"], row["status"], len(row["plan"]["stages"]), "个环节")
                    continue
                if args.mission not in missions:
                    continue
                report = await studio.generate_studio_report(args.mission, user, db)
                items = (await approach.list_approaches(user, db, args.mission))["items"]
                sessions, models, dates = [], set(), []
                for sid in args.session:
                    row, used, began = the_session(sid, report, await approach.learning(sid, user, db), items)
                    sessions.append(row)
                    models.update(used)
                    dates.append(began)
                plan = next(row for row in report["interview_timelines"] if row["session_id"] == args.session[0])["plan"]
                profile, project = plan["profile"], plan["material"]["dossier"]["projects"][0]
                return {
                    "recorded": min(dates).astimezone(CHINA).date().isoformat(),
                    "models": sorted(models),
                    "role": profile["role"],
                    "jd": profile["jd"],
                    "project": {"name": project["name"], "duty": project["contribution"]},
                    "sessions": sessions,
                }
    finally:
        await db_manager.close()
    if args.mission:
        raise SystemExit("库里没有这条投递。")
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="把录好的一场面试导成页面上能看的回放")
    parser.add_argument("database", type=Path)
    parser.add_argument("mission", nargs="?")
    parser.add_argument("session", nargs="*")
    parser.add_argument("--out", type=Path, default=TARGET)
    args = parser.parse_args()
    if args.mission and not args.session:
        parser.error("还要写明是哪一场")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / "sample.db"
        # 没合并进主文件的记录在-wal里，三个文件要一起拷。
        for end in ("", "-wal", "-shm"):
            if (part := Path(str(args.database) + end)).exists():
                shutil.copy(part, str(copy) + end)
        os.environ.update(DATABASE_URL=f"sqlite+aiosqlite:///{copy.as_posix()}", PYTHON_DOTENV_DISABLED="1", LLM_BASE_URL="", DASHSCOPE_API_KEY="", JIUWEN_URL="")
        sys.path.insert(0, str(ROOT / "backend"))
        found = asyncio.run(read(args))
    if not found:
        return
    text = json.dumps(found, ensure_ascii=False, indent=1)
    if leaks := [name for name, rule in LEAKS.items() if re.search(rule, text)]:
        raise SystemExit("没有写出文件，里面还有" + "、".join(leaks) + "。")
    args.out.write_text(text + "\n", encoding="utf-8", newline="\n")
    rounds = "、".join(f"{len(row['turns'])}轮{row['seconds']}秒" for row in found["sessions"])
    print(f"写好了{args.out.name}，{len(text.encode()) // 1024}KB，{rounds}，用到的模型：{'、'.join(found['models'])}。")


if __name__ == "__main__":
    main()
