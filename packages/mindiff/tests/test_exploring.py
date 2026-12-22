"""探索要能碰到真实代码里常见的写法：仓库对象、要遍历的字典、解析数字、字典取值和集合求交。"""

import asyncio

from mindiff import build_deck

STORE = '''
async def remember(user_id, fact, store, limit=200):
    similar = await store.search(user_id, fact, limit=1)
    if similar and similar[0]["score"] > 0.92:
        return await store.update(similar[0]["id"], fact)
    if await store.count(user_id) >= limit:
        await store.delete_oldest(user_id)
    await store.insert(user_id, fact)
    return "added"
'''
MERGE = '''
def merge(defaults: dict, overrides: dict) -> dict:
    merged = dict(defaults)
    for key, value in overrides.items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    return merged
'''
PARSE = '''
def cents(text: str) -> int:
    cleaned = text.strip().replace(",", "")
    yuan, _, rest = cleaned.partition(".")
    total = int(yuan) * 100 + int((rest + "00")[:2])
    if total < 0:
        raise ValueError("negative")
    return total
'''
RECALL = '''
def recall(ranked: list, relevant: list, k: int = 3) -> float:
    if not relevant:
        return 0.0
    wanted = set(relevant)
    return len(wanted & set(ranked[:k])) / len(wanted)
'''
LOOKUP = '''
async def pages(client, url):
    rows = []
    page = await client.get(url)
    for item in page.get("items", []):
        rows.append(item)
    return rows
'''


def explore(source, entry):
    return asyncio.run(build_deck(source, entry))


def families(deck):
    return {v["family"] for v in deck.variants}


def ends(deck, kind):
    return {o["v"] for o in deck.outcomes if o["o"] == kind}


def test_a_repository_with_insert_is_not_a_list():
    deck = explore(STORE, "remember")
    assert len(deck.variants) >= 8 and {"boundary", "guard_drop", "repeat"} <= families(deck)
    assert not any(o["v"] == "AttributeError" for o in deck.outcomes)


def test_dicts_that_are_walked_have_entries():
    deck = explore(MERGE, "merge")
    assert any("key1" in v for v in ends(deck, "return")) and "guard_drop" in families(deck) | {m["family"] for v in deck.variants for m in v["same"]}


def test_number_parsers_receive_numbers():
    deck = explore(PARSE, "cents")
    values = ends(deck, "return")
    assert "1200" in values and any(not v.endswith("00") for v in values if v.isdigit())
    assert "boundary" in families(deck)


def test_sets_can_overlap():
    deck = explore(RECALL, "recall")
    assert {"0.0", "1.0"} <= ends(deck, "return") and "count" in families(deck)


def test_reading_a_reply_is_not_an_outside_call():
    deck = explore(LOOKUP, "pages")
    assert not any(e[1].endswith(".get") and e[1] != "client.get" for o in deck.outcomes for e in o["e"])
    assert not any("page.get" in v["belief"] and v["family"] in {"timeout", "swallow"} for v in deck.variants)
