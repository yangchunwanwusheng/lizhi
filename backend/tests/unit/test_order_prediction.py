import asyncio
import sqlite3

import pytest

from proofpilot.domain.counterfactual.prediction import build_order_prediction

BEFORE = "async def f(db, queue, order):\n    await db.commit()\n    await queue.enqueue(order.id)\n"
AFTER = "async def f(db, queue, order):\n    await queue.enqueue(order.id)\n    await db.commit()\n"


def probe(before=BEFORE, after=AFTER):
    return {"before_code": before, "after_code": after}


@pytest.mark.parametrize(("before", "after", "answer"), [(BEFORE, AFTER, "no_yes"), (AFTER, BEFORE, "yes_no")])
def test_order(before, after, answer):
    result = build_order_prediction(probe(before, after))
    assert result["answer_id"] == answer
    assert {c["id"] for c in result["choices"]} == {"yes_yes", "yes_no", "no_yes", "no_no"}
    assert "假设" in result["question"] and "不代表实际生产结果" in result["question"]


@pytest.mark.parametrize(
    "before,after",
    [
        (BEFORE, BEFORE),
        (BEFORE, AFTER.replace("order.id", "other.id")),
        (BEFORE.replace("    await queue", "    log()\n    await queue"), AFTER),
        (
            BEFORE + "async def other(db):\n    await db.commit()\n",
            AFTER + "async def other(db):\n    await db.commit()\n",
        ),
        (
            BEFORE + "async def other(queue):\n    await queue.enqueue(1)\n",
            AFTER + "async def other(queue):\n    await queue.enqueue(1)\n",
        ),
        (
            "async def f(db, queue):\n    if True:\n        await db.commit()\n        await queue.enqueue(1)\n",
            "async def f(db, queue):\n    if True:\n        await queue.enqueue(1)\n        await db.commit()\n",
        ),
        ("class C:\n    " + BEFORE.replace("\n", "\n    "), "class C:\n    " + AFTER.replace("\n", "\n    ")),
        ("await db.commit()", "await queue.enqueue(1)"),
        ("not python (", AFTER),
    ],
)
def test_rejects_ambiguous_or_other_changes(before, after):
    assert build_order_prediction(probe(before, after)) is None


def test_missing_code():
    assert build_order_prediction({"mutation_type": "order_swap", "question": "await db.commit()"}) is None


def test_commit_failure_against_sqlite_and_queue():
    class Database:
        def __init__(self):
            self.connection = sqlite3.connect(":memory:")
            self.connection.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY)")
            self.connection.execute("INSERT INTO orders VALUES (1)")

        async def commit(self):
            self.connection.rollback()
            raise RuntimeError("commit failed")

    class Queue:
        def __init__(self):
            self.messages = []

        async def enqueue(self, value):
            self.messages.append(value)

    async def run(enqueue_first):
        db, queue = Database(), Queue()
        try:
            with pytest.raises(RuntimeError):
                if enqueue_first:
                    await queue.enqueue(1)
                    await db.commit()
                else:
                    await db.commit()
                    await queue.enqueue(1)
            assert db.connection.execute("SELECT count(*) FROM orders").fetchone()[0] == 0
            return bool(queue.messages)
        finally:
            db.connection.close()

    assert (asyncio.run(run(False)), asyncio.run(run(True))) == (False, True)
    assert build_order_prediction(probe())["answer_id"] == "no_yes"
