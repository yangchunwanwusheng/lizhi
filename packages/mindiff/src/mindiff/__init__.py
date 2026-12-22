"""Mindiff：找出“你以为你写的代码”和“你实际写的代码”差在哪一行。

只依赖标准库。所有判断来自真实执行，不需要模型。
"""

__version__ = "0.1.0"

from mindiff.analysis import NotAskable, list_functions
from mindiff.claims import BadProperty, Bench, build_bench, cases, check, extend, perform, pick, plan, propose, ruling
from mindiff.deck import VERSION, Deck, build_deck, outcomes_at, replay, use_executor
from mindiff.exam import examine
from mindiff.infer import Diagnosis, coverage, history, next_question, recheck, submit, verdict
from mindiff.render import difference
from mindiff.rules import BadRule, Rule
from mindiff.variants import family_name

__all__ = [
    "VERSION", "BadProperty", "BadRule", "Bench", "Deck", "Diagnosis", "NotAskable", "Rule", "build_bench", "build_deck", "cases", "check", "coverage", "difference",
    "examine", "extend", "family_name", "history", "list_functions", "next_question", "outcomes_at", "perform", "pick", "plan", "propose", "recheck", "replay",
    "ruling", "submit", "use_executor", "verdict",
]
