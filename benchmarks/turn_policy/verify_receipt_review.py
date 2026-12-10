"""Replay a planted incorrect prior against a real Studio sandbox receipt using the production adapter."""

import argparse
import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from proofpilot.domain.studio_workflow import assess_turn


async def verify(path):
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute(
            "SELECT id, mission_id, data FROM proofpilot_records WHERE kind='attempt'"
        ).fetchall()
    matched = []
    for _, mission, data in rows:
        receipt = json.loads(data).get("challenge_receipt", {})
        if receipt.get("run_snapshot") and "return [[], []]" in receipt.get(
            "source_excerpt", ""
        ):
            matched.append((mission, receipt))
    mission, receipt = matched[-1]
    quoted = "这份提交即使收到非空输入，也会返回两个空列表。"
    prior = {
        "turn_id": "controlled-prior",
        "question": "请预测这份提交收到非空记录时返回什么。",
        "answer": quoted,
        "retained_quote": quoted,
        "verdict": "contradicted",
        "summary": "面试官先前判这条预测错误。",
        "challenge_receipt": receipt,
    }
    body = SimpleNamespace(
        session_id=receipt["session_id"],
        mission_id=mission,
        scan_id="controlled-review",
        question=receipt["question"],
        answer="请用这次的实际运行再核对一下原判。",
        history=[{"question": prior["question"], "answer": quoted}],
    )
    probe = {
        "probe_id": "controlled-claim",
        "path": "workbench/source",
        "unified_diff": "原判记录没有独立输出。",
        "symbol": "process_deliveries",
    }
    for name, snapshot, expected in [
        ("same", receipt["run_snapshot"], "retract"),
        ("different", "lab:other-snapshot", "unresolved"),
    ]:
        result = await assess_turn(
            body,
            probe,
            {**prior, "assessment_snapshot": snapshot},
            "user_project",
            None,
        )
        review = result["previous_assessment_review"]
        print(
            json.dumps(
                {
                    "binding": name,
                    "planted_prior": prior["verdict"],
                    "review": review,
                    "model": result["model"],
                    "trace": result["trace_id"],
                    "expected": expected,
                    "usage": result["usage"],
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
        assert (
            review["receipt_id"] == receipt["attempt_id"]
            and review["change"] == expected
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("database", type=Path)
    asyncio.run(verify(parser.parse_args().database))
