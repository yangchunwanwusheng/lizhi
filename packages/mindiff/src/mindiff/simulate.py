"""模拟作答者：心里装着某一版代码，按那一版的真实行为作答，并按给定概率手滑。

用来回答两个问题：诊断有多大把握找对那一行；完全理解代码的人有多少会被冤枉。
"""

import random

from mindiff.deck import Deck
from mindiff.infer import MAX_QUESTIONS, NONE, SELF, expected_choice, judge, options_for, pick, posterior


def _next(deck: Deck, answers: list[dict]) -> tuple[bool, int | None, list[int]]:
    """答到这一步：能不能下结论了，不能的话下一题问哪个情形、有哪些选项。只看答过什么，和是谁在答无关。"""
    belief = posterior(deck, answers)
    scenario = pick(deck, answers, belief=belief) if len(answers) < MAX_QUESTIONS else None
    if judge(deck, answers, belief, scenario is None) is not None or scenario is None:
        return True, None, []
    return False, scenario, options_for(deck, scenario, belief)


def play(deck: Deck, mind: str, *, slip: float = 0.0, rng: random.Random | None = None, strategy: str = "informative", limit: int = MAX_QUESTIONS, seen: dict | None = None):
    """返回(结论, 作答记录)。mind是某个误解版的id，或 infer.SELF 表示理解正确。

    前面答得一样的人，看到的下一题也一样。同一副牌要模拟很多人时，传同一个seen进来，算过的不再算。
    """
    rng, seen = rng or random.Random(0), {} if seen is None else seen
    answers: list[dict] = []
    trail: tuple = ()
    while len(answers) < limit:
        if strategy == "informative":
            if trail not in seen:
                seen[trail] = _next(deck, answers)
            done, scenario, ids = seen[trail]
            if done:
                break
        else:
            scenario = pick(deck, answers, strategy, rng)
            if scenario is None:
                break
            ids = options_for(deck, scenario, posterior(deck, answers))
        choice = expected_choice(deck, scenario, mind, ids)
        if rng.random() < slip:
            choice = rng.choice([x for x in [*ids, NONE] if x != choice])
        answers.append({"scenario": scenario, "options": ids, "choice": choice, "sure": True})
        trail = *trail, (scenario, choice)
    if ("结论", trail) not in seen:
        seen["结论", trail] = judge(deck, answers, posterior(deck, answers), True)
    return seen["结论", trail], answers


def rate(deck: Deck, mind: str, *, users: int = 20, slip: float = 0.1, seed: int = 7, strategy: str = "informative", seen: dict | None = None) -> dict:
    """一批持同一种理解的作答者里，有多少被判成了什么。"""
    rng = random.Random(f"{seed}:{deck.source_hash}:{mind}")
    hit = line = gaps = asked = 0
    target, seen = None if mind == SELF else deck.variant(mind), {} if seen is None else seen
    for _ in range(users):
        result, answers = play(deck, mind, slip=slip, rng=rng, strategy=strategy, seen=seen)
        asked += len(answers)
        if result["kind"] == "gap":
            gaps += 1
            if target is not None:
                found = deck.variant(result["variant"])
                hit += found["id"] == mind
                line += found["line"] == target["line"]
    return {"users": users, "identified": hit / users, "same_line": line / users, "flagged": gaps / users, "questions": asked / users}
