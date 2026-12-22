"""隔天再验：只考指定的一类误解，不因为整体看起来都懂就提前结束。"""

import asyncio

import pytest

from mindiff import Diagnosis, build_deck, next_question, recheck, submit

SOURCE = '''
async def call(client, payload, attempts=3):
    for attempt in range(attempts):
        try:
            return await client.post("/jobs", json=payload)
        except TimeoutError:
            if attempt == attempts - 1:
                raise
'''


def deck_of():
    return asyncio.run(build_deck(SOURCE, "call"))


def play(deck, family, choose):
    state = Diagnosis(focus=family)
    asked = []
    while (question := next_question(deck, state)) is not None:
        row = deck.scenarios[question["scenario"]]
        asked.append(question)
        submit(deck, state, question["scenario"], choose(row))
    return recheck(deck, state.answers, family), asked


@pytest.mark.parametrize("family", ["catch", "count"])
def test_only_questions_about_that_family_are_asked(family):
    deck = deck_of()
    suspects = [v["id"] for v in deck.variants if v["family"] == family]
    passed, asked = play(deck, family, lambda row: row["base"])
    assert passed is True and 1 <= len(asked) <= 3
    for question in asked:
        cells = deck.scenarios[question["scenario"]]["cells"]
        tempting = {cells[v] for v in suspects if v in cells}
        assert tempting and tempting & {o["id"] for o in question["options"]}


def test_falling_for_it_once_is_enough_to_fail():
    deck = deck_of()
    wrong = next(v["id"] for v in deck.variants if v["family"] == "catch")
    passed, asked = play(deck, "catch", lambda row: row["cells"].get(wrong, row["base"]))
    assert passed is False and len(asked) == 1


def test_not_knowing_is_not_a_pass():
    deck = deck_of()
    passed, asked = play(deck, "catch", lambda row: "unsure")
    assert passed is None and len(asked) >= 2
