"""只有答对过能区分某种误解的题，才能说已经排除它。"""

import asyncio
from pathlib import Path

import pytest

import mindiff
from mindiff import Diagnosis, build_deck, coverage, next_question, submit, verdict
from mindiff.infer import NONE, UNSURE

SOURCE = (Path(mindiff.__file__).parent / "corpus" / "call_with_retry.py").read_text("utf-8")


@pytest.fixture(scope="module")
def deck():
    return asyncio.run(build_deck(SOURCE, "call_with_retry"))


def play(deck, choose, sure=True):
    state = Diagnosis()
    while (q := next_question(deck, state)) is not None:
        submit(deck, state, q["scenario"], choose(deck.scenarios[q["scenario"]], q), sure)
    return state.answers


def truth(row, _):
    return row["base"]


def test_right_answers_name_the_questions_that_prove_each_fact(deck):
    answers = play(deck, truth)
    marks = coverage(deck, answers)
    assert verdict(deck, answers)["kind"] == "aligned" and marks["ruled_out"] >= 5
    for row in marks["rows"]:
        for n in row["proof"]:
            scenario = deck.scenarios[answers[n]["scenario"]]
            assert scenario["cells"].get(row["id"], scenario["base"]) != scenario["base"]


def test_guesses_prove_nothing(deck):
    assert coverage(deck, play(deck, truth, sure=False))["ruled_out"] == 0
    assert coverage(deck, play(deck, lambda *_: UNSURE))["ruled_out"] == 0


def test_mostly_wrong_answers_do_not_confirm_facts(deck):
    answers = play(deck, lambda row, q: next((o["id"] for o in q["options"] if o["id"] != row["base"]), NONE))
    assert coverage(deck, answers)["ruled_out"] == 0
