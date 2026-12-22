"""模拟作答者：心里装着某一版代码，按那一版的真实行为作答，并按给定概率手滑。

用来回答两个问题：诊断有多大把握找对那一行；完全理解代码的人有多少会被冤枉。
"""

import random

from mindiff.deck import Deck
from mindiff.infer import MAX_QUESTIONS, NONE, SELF, expected_choice, pick, question, verdict


def play(deck: Deck, mind: str, *, slip: float = 0.0, rng: random.Random | None = None, strategy: str = "informative", limit: int = MAX_QUESTIONS):
    """返回(结论, 作答记录)。mind是某个误解版的id，或 infer.SELF 表示理解正确。"""
    rng = rng or random.Random(0)
    answers: list[dict] = []
    while len(answers) < limit:
        if strategy == "informative" and verdict(deck, answers, final=False) is not None:
            break
        scenario = pick(deck, answers, strategy, rng)
        if scenario is None:
            break
        ids = [o["id"] for o in question(deck, scenario, answers)["options"]]
        choice = expected_choice(deck, scenario, mind, ids)
        if rng.random() < slip:
            choice = rng.choice([x for x in [*ids, NONE] if x != choice])
        answers.append({"scenario": scenario, "options": ids, "choice": choice, "sure": True})
    return verdict(deck, answers), answers


def rate(deck: Deck, mind: str, *, users: int = 20, slip: float = 0.1, seed: int = 7, strategy: str = "informative") -> dict:
    """一批持同一种理解的作答者里，有多少被判成了什么。"""
    rng = random.Random(f"{seed}:{deck.source_hash}:{mind}")
    hit = line = gaps = asked = 0
    target = None if mind == SELF else deck.variant(mind)
    for _ in range(users):
        result, answers = play(deck, mind, slip=slip, rng=rng, strategy=strategy)
        asked += len(answers)
        if result["kind"] == "gap":
            gaps += 1
            if target is not None:
                found = deck.variant(result["variant"])
                hit += found["id"] == mind
                line += found["line"] == target["line"]
    return {"users": users, "identified": hit / users, "same_line": line / users, "flagged": gaps / users, "questions": asked / users}
