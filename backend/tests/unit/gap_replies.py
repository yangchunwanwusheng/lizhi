"""复核缺口的替身：默认都站得住，要撤哪一条由用例指定。"""

import json


def checking(kwargs):
    return any(item["action"] == "check_gap" for item in kwargs.get("candidates") or ())


def gap_reply(evidence, *, verdict="stands", grade="missing", at=None, reason="你确实还差这一步。", need=None, by=None, advice="none", usage=None):
    """按服务端的返回形状回放一次复核，原话由行号回填。"""
    rows = {row["ref"]: row for block in evidence if block["source_type"] == "self_declared" for row in json.loads(block["excerpt"])}
    ids = [block["id"] for block in evidence]
    if need is None:  # 默认抄题面里的几个字，算是指得出哪里没回应
        need = next(row["q"] for ref, row in rows.items() if ref.startswith("t"))[-8:]
    if by is None:  # 说他讲过，默认就引那一处的原话
        by = rows[at]["a"] if at and verdict != "stands" else ""
    return {"check": {"told": "他说的意思。", "need": need, "by": by, "verdict": verdict, "grade": grade, "reason": reason, "advice": advice, "at": at,
                      "quote": rows[at]["a"] if at else "", "offset": 0 if at else None},
            "evidence_ids": ids[-1:], "retrieval_used_ids": ids, "usage": usage or {}}
