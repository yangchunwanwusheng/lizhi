"""把脑内代码的几道示例导成试看页能直接用的数据，再照真实后端随机答几百遍，留给页面那边逐项核对。

试看页没有后端。题目、选项、每一种误解和走过的每一行，都在这里由引擎真跑一遍存下来；挑题和判断的写法在
frontend/src/site/engine.ts。引擎或题目改过以后，在仓库根目录重新导出，机器空闲时约要六分钟：

  uv --directory backend run --locked python ../scripts/export_site.py

不需要密钥，不连数据库，也不调用模型。
"""

import asyncio
import hashlib
import itertools
import json
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("PYTHON_DOTENV_DISABLED", "1")

from mindiff import build_deck, difference, family_name
from mindiff.infer import (
    MAX_OPTIONS,
    NONE,
    UNSURE,
    _backwards,
    _long,
    _wordy,
    hash_text,
    priors,
    statement_lines,
)
from mindiff.render import conditions, outcome_view, sentence, signature
from proofpilot.api.routers.mind import Answer
from proofpilot.core.datetime import utc_now
from proofpilot.domain import mind, mind_words
from proofpilot.domain.mind_sources import samples

NAMES = ("call_with_retry", "dispatch_tool", "trim_history", "create_order")
DECKS = ROOT / "frontend/src/site/decks"
SHELF = ROOT / "frontend/src/site/samples.json"
ROUNDS = ROOT / "frontend/tests/site-rounds.json"
TIMES = 100
LANG = "zh"


async def deal(name: str):
    row = samples()[name]
    return await build_deck(row["source"], row["entry"], LANG)


def seat(name: str, deck, mode: str = "closed") -> mind.MindSession:
    """和真实后端新开一局时存的一样，只是不进数据库。"""
    return mind.MindSession(
        id=name, user_id=0, mission_id=None, gap_id=None, entry=deck.entry, title=deck.entry, lang=LANG, mode=mode,
        origin={"kind": "sample", "name": name, "path": samples()[name]["file"]}, focus={"family": "", "factors": {}, "plain": True, "own": {}},
        deck=deck.dump(), answers=[], state="asking", created_at=utc_now(),
    )


def _outcomes(deck, scenario: int) -> list[dict]:
    """这个情形里的几种结果，按出题时的先后排。"""
    row = deck.scenarios[scenario]
    ids = sorted({row["base"], *row["cells"].values()}, key=lambda o: hash_text(f"{deck.source_hash}{scenario}{o}"))
    views = {o: outcome_view(deck.outcomes[o], LANG, names=row["names"]) for o in ids}
    if len({signature(v) for v in views.values()}) < len(views):
        raise SystemExit(f"{deck.entry}的第{scenario}种情形里有两种结果写出来一样，引擎会换成详细写法，试看页还不会。")
    return [{"id": o, "view": views[o], "text": sentence(views[o], LANG)} for o in ids]


def _says(deck, scenario: int, outcomes: list[dict]) -> dict[str, dict]:
    """随产品附带的口语题面。选项怎么凑都查一遍，有的才留。"""
    base, found = deck.scenarios[scenario]["base"], {}
    for size in range(2, MAX_OPTIONS + 1):
        for some in itertools.combinations(outcomes, size):
            if not any(o["id"] == base for o in some):
                continue
            asked = mind_words.brief(deck, {"conditions": conditions(deck, scenario), "options": [o["view"] for o in some]})
            if say := mind_words.shipped().get(mind_words.key(asked)):
                found[",".join(str(o["id"]) for o in some)] = say
    return found


def pack(name: str, deck) -> dict:
    """一道题的全部内容，不含走过的行。"""
    if any(o.get("p") or o.get("t") for o in deck.outcomes):
        raise SystemExit(f"{name}里有同时在跑的步骤，选项的写法会随搭配变，试看页还不会。")
    body, at, prior = deck.body(), {v["id"]: n for n, v in enumerate(deck.variants)}, priors(deck)
    return {
        "path": samples()[name]["file"], "code": {"text": body, "line": deck.origin_line}, "explored": deck.explored, "skipped": deck.skipped,
        "statements": statement_lines(deck),
        "variants": [{
            "prior": prior[v["id"]], "family": v["family"], "family_name": family_name(v["family"], LANG), "belief": v["belief"], "fact": v["fact"],
            "line": deck.origin_line + v["line"] - 1, "diff": difference(body, deck.body(v["id"])),
        } for v in deck.variants],
        "scenarios": [{
            "when": conditions(deck, i), "cost": row["cost"], "long": _long(deck, i), "flaws": _backwards(deck, i) + _wordy(deck, i), "base": row["base"],
            "cells": [[at[v], o] for v, o in row["cells"].items()], "outcomes": (outcomes := _outcomes(deck, i)), "says": _says(deck, i, outcomes),
        } for i, row in enumerate(deck.scenarios)],
    }


def runs(deck) -> list[tuple[int, int | None]]:
    """揭晓时可能要放的每一遍：每个情形里的真实代码，和在这里会露馅的每一种误解。"""
    at = {v["id"]: n for n, v in enumerate(deck.variants)}
    return [(i, v) for i, row in enumerate(deck.scenarios) for v in (None, *(at[k] for k in row["cells"]))]


async def trace(name: str, deck, scenario: int, variant: int | None) -> list[int]:
    """走真实后端的“两版一起跑”，记下走过的行。"""
    row = seat(name, deck)
    row.state, row.result = "done", {"kind": "gap", "variant": deck.variants[variant or 0]["id"]}
    done = await mind.run_again(row, scenario, "real" if variant is None else "mine")
    assert done["code"] == deck.body(None if variant is None else deck.variants[variant]["id"])
    return done["lines"]


def digest(value) -> str:
    """两边各算各的，字段名排好序，整数值的小数写成整数。"""
    def even(x):
        if isinstance(x, dict):
            return {k: even(v) for k, v in x.items()}
        if isinstance(x, list | tuple):
            return [even(v) for v in x]
        return int(x) if isinstance(x, float) and x.is_integer() else x

    return hashlib.sha256(json.dumps(even(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


async def seen(row) -> dict:
    """页面这时拿得到的全部内容。编号和时间每次都不同，不算。"""
    return {**{k: v for k, v in mind.view(row).items() if k not in {"id", "created_at"}}, "say": await mind.words(row, len(row.answers) + 1)}


def shelf() -> list[dict]:
    rows = {row["name"]: row for row in mind.samples(LANG)}
    return [rows[name] for name in NAMES]


async def play(name: str, deck, seed: int) -> dict:
    """随机答一遍。一半是抱着某种误解的人，一半乱选，中途还会偷看、没把握、提前收手。"""
    rng = random.Random(f"{name}{seed}")
    row, steps = seat(name, deck, rng.choice(("closed", "closed", "open"))), []
    mistaken = rng.choice([None, *(v["id"] for v in deck.variants)]) if seed % 2 else False
    marks = [digest(await seen(row))]
    while row.state == "asking":
        if steps and rng.random() < 0.03:
            await mind.finish(None, row)
            steps.append(None)
        else:
            asked = mind.view(row)["question"]
            ids = [o["id"] for o in asked["options"]]
            if mistaken is False or rng.random() < 0.1:
                choice = rng.choice([*ids, NONE, UNSURE])
            else:
                here = deck.scenarios[asked["scenario"]]
                want = here["cells"].get(mistaken, here["base"])
                choice = want if want in ids else NONE
            sure = choice != UNSURE and rng.random() < 0.8
            told = {"choice": choice, "sure": sure, "peeked": rng.random() < 0.2, "plain": rng.random() < 0.9}
            await mind.answer(None, row, Answer(number=asked["number"], scenario=asked["scenario"], **told))
            steps.append([asked["scenario"], *told.values()])
        marks.append(digest(await seen(row)))
    if row.result["kind"] == "gap":
        scenario = row.answers[row.result["evidence"][0]]["scenario"]
        marks.append(digest([await mind.run_again(row, scenario, version) for version in ("real", "mine")]))
    return {"name": name, "mode": row.mode, "steps": steps, "marks": marks}


def text(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n"


async def main() -> None:
    gate, rounds = asyncio.Semaphore(3), []
    DECKS.mkdir(parents=True, exist_ok=True)
    for name in NAMES:
        deck = await deal(name)
        packed = pack(name, deck)

        async def lines(scenario, variant, deck=deck, name=name):
            async with gate:
                return await trace(name, deck, scenario, variant)

        jobs = runs(deck)
        for (scenario, variant), walked in zip(jobs, await asyncio.gather(*(lines(*job) for job in jobs)), strict=True):
            here = packed["scenarios"][scenario]
            if variant is None:
                here["lines"] = walked
            else:
                next(cell for cell in here["cells"] if cell[0] == variant).append(walked)
        (DECKS / f"{name}.json").write_text(text(packed), encoding="utf-8", newline="\n")
        rounds += [await play(name, deck, seed) for seed in range(TIMES)]
        print(f"{name}：{len(deck.scenarios)}种情形，{len(deck.variants)}种误解，记下{len(jobs)}遍执行", flush=True)
    SHELF.write_text(json.dumps(shelf(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    ROUNDS.write_text("[\n" + ",\n".join(text(r).strip() for r in rounds) + "\n]\n", encoding="utf-8", newline="\n")
    print(f"写好了{len(NAMES)}道题和{len(rounds)}遍随机作答。")


if __name__ == "__main__":
    asyncio.run(main())
