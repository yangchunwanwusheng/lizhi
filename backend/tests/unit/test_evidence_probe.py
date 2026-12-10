"""对照独立SQLite执行和可穷举的信息增益基线。只评价受控任务。"""

import math
import sqlite3

import pytest

from proofpilot.domain.counterfactual.evidence_probe import retry_trace, select_observation
from proofpilot.domain.counterfactual.prediction import build_order_prediction


@pytest.mark.parametrize("reverse", [False, True])
def test_chosen_retry_condition_matches_exhaustive_information_gain(reverse):
    before = "async def put(db, queue):\n    await db.commit()\n    await queue.enqueue(1)"
    after = "async def put(db, queue):\n    await queue.enqueue(1)\n    await db.commit()"
    if reverse:
        before, after = after, before
    source = build_order_prediction({"before_code": before, "after_code": after})
    correct = next(c["label"] for c in source["choices"] if c["id"] == source["answer_id"])
    decision, probe = select_observation(correct, source)

    # 独立参照：实际提交SQLite事务。三种输入序列来自实验定义，不由产品模拟器生成。
    arrivals = {
        "success": ([1], [1]),
        "before_write": ([1], [2]),
        "lost_reply": ([1, 1], [1, 2]),
    }
    gains = {}
    for fault, implementations in arrivals.items():
        outcomes = []
        for i, keys in enumerate(implementations):
            db = sqlite3.connect(":memory:")
            try:
                db.execute("CREATE TABLE tickets (operation_key INTEGER UNIQUE)")
                for key in keys:
                    db.execute("INSERT OR IGNORE INTO tickets VALUES (?)", (key,))
                    db.commit()
                count = db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            finally:
                db.close()
            assert retry_trace(fault, reuse_key=i == 0)[1] == count
            outcomes.append(count)
        # 两种实现先验各半，运行结果由题设确定，信息增益等于观测结果熵。
        probabilities = [outcomes.count(count) / 2 for count in set(outcomes)]
        gains[fault] = -sum(p * math.log2(p) for p in probabilities)
    assert gains == {"success": 0.0, "before_write": 0.0, "lost_reply": 1.0}
    assert gains[decision["condition"]] == max(gains.values())
    assert probe["answer_id"] == "1_2"

    opposite = next(c["label"] for c in source["choices"] if c["id"] in {"no_yes", "yes_no"} and c["label"] != correct)
    _, locate = select_observation(opposite, source)
    assert locate["answer_id"] == ("1" if reverse else "0")
