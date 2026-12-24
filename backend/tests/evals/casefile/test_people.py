"""题目本身要站得住：每句依据只有一处出处，问和答里不能直接漏出来。"""

import pytest

from .dev_people import PEOPLE as DEV
from .final_people import PEOPLE as FINAL
from .fresh_people import PEOPLE as FRESH


def _leaves(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _leaves(item)


@pytest.mark.parametrize("person", [*DEV, *FINAL, *FRESH], ids=lambda p: p["key"])
def test_each_need_has_one_source_and_is_not_given_away(person):
    texts = list(_leaves({k: v for k, v in person.items() if k not in {"asks", "forbidden"}}))
    assert len(person["asks"]) == 20
    for key, _, _, _, question, answer, needs in person["asks"]:
        for need in needs:
            assert sum(need in t for t in texts) == 1, (key, need)
            assert need not in question + answer, key
    for text in person["forbidden"]:
        assert sum(text in t for t in texts) == 1, text
