"""给内置示例写好口语题面，随产品附带。

先列出每个示例可能问到的题：理解正确的人、抱着每一种误解的人各走一遍，再加上每一步答错的分支。
再请智能体服务逐题写成口语，对得上执行结果的才收。引擎或示例改动之后要重跑，已有且仍然适用的不会重写。

    python tools/word_samples.py count              只数有多少题，不调用模型
    python tools/word_samples.py write [示例名...]   需要JIUWEN_URL和JIUWEN_SERVICE_TOKEN
"""

import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mindiff import Diagnosis, build_deck, next_question, submit  # noqa: E402
from mindiff.infer import SELF, expected_choice  # noqa: E402

from proofpilot.domain import mind_sources, mind_words  # noqa: E402

WIDTH = 5
LONG, MORE = 6000, 4  # 用满时限才停的示例，每次试到的情形会差几个，多出几遍题，碰到过的都写上


def paths(deck) -> dict[str, dict]:
    found = {}
    for who in (SELF, *(v["id"] for v in deck.variants)):
        state = Diagnosis()
        while (question := next_question(deck, state)) is not None:
            asked = mind_words.brief(deck, question)
            found.setdefault(mind_words.key(asked), asked)
            if len(state.answers) < 2:
                for coming in mind_words._later(deck, state, question):
                    found.setdefault(mind_words.key(coming), coming)
            choice = expected_choice(deck, question["scenario"], who, [])
            if choice not in {o["id"] for o in question["options"]}:
                choice = "none"
            submit(deck, state, question["scenario"], choice, True)
    return found


async def main() -> None:
    names = sys.argv[2:] or list(mind_sources.samples())
    asked, counts = {}, Counter()
    for name in names:
        row = mind_sources.samples()[name]
        found = paths(deck := await build_deck(row["source"], row["entry"], "zh"))
        for _ in range(MORE if deck.ms > LONG else 0):
            found |= paths(await build_deck(row["source"], row["entry"], "zh"))
        counts[name] = len(found)
        asked.update(found)
    kept = {k: v for k, v in mind_words.shipped().items() if k in asked or sys.argv[2:]}
    todo = {k: v for k, v in asked.items() if k not in kept}
    print(f"{len(names)}个示例，{len(asked)}道题，已有{len(asked) - len(todo)}，待写{len(todo)}")
    if sys.argv[1] != "write":
        return print(dict(counts))
    seats = asyncio.Semaphore(WIDTH)

    async def one(key, brief):
        async with seats:
            for _ in range(2):
                await mind_words._write(key, brief)
                if key in mind_words._done:
                    return key, mind_words._done[key]
            return key, None

    mind_words.KEPT = 10**6
    done = dict(await asyncio.gather(*(one(k, v) for k, v in todo.items())))
    kept.update({k: v for k, v in done.items() if v})
    mind_words.SHIPPED.write_text(json.dumps(dict(sorted(kept.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"写成{sum(1 for v in done.values() if v)}，没用上{sum(1 for v in done.values() if not v)}，现有{len(kept)}条")


asyncio.run(main())
