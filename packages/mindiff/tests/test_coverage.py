"""只有答对过能区分某种误解的题，才能说已经排除它。"""

import asyncio
from pathlib import Path

import pytest

import mindiff
from mindiff import Diagnosis, build_deck, coverage, next_question, submit, verdict
from mindiff.cli import Screen, report, summary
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


def test_unasked_lines_include_statements_without_variants(deck):
    answers = play(deck, truth)
    asked = {v["line"] + deck.origin_line - 1 for v in deck.variants if any(v["id"] in deck.scenarios[a["scenario"]]["cells"] for a in answers)}
    assert coverage(deck, answers)["unasked"] == sorted(set(range(7, 14)) - asked)
    unsure = [{**a, "choice": UNSURE, "sure": False} for a in answers]
    assert coverage(deck, unsure)["unasked"] == sorted(set(range(7, 14)) - asked)


@pytest.mark.parametrize(("lang", "title", "label"), [
    ("zh", "问到的{n}题，你都没看错", "没问到的行"),
    ("en", "You got all {n} questions right", "Lines not covered"),
])
def test_only_the_questions_asked_are_confirmed(deck, capsys, lang, title, label):
    answers = play(deck, truth)
    out = summary(deck, answers)
    screen = Screen(lang, False)
    report(screen, out)
    text = capsys.readouterr().out
    assert title.format(n=len(answers)) in text and label in text
    assert all(str(n) in text.split(label)[1] for n in out["coverage"]["unasked"])
    out["coverage"]["unasked"] = []
    out["history"][0].update(choice=UNSURE, matched=False)
    report(screen, out)
    text = capsys.readouterr().out
    assert label not in text and title.format(n=len(answers)) not in text


def test_mostly_wrong_answers_do_not_confirm_facts(deck):
    answers = play(deck, lambda row, q: next((o["id"] for o in q["options"] if o["id"] != row["base"]), NONE))
    assert coverage(deck, answers)["ruled_out"] == 0
