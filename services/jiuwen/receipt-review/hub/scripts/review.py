"""Read one host-verified record. Never interpret an input field as code."""

import argparse
import asyncio
import contextlib
import json
import logging
import sys
from pathlib import Path
from uuid import uuid4


def workflow_input(record: dict) -> dict:
    """拒绝混淆身份的输入，复用生产节点进行引用与快照核对。"""
    fields = {"prior_verdict", "predicted", "observed", "prior_snapshot", "run_snapshot",
              "receipt_id", "authorized_receipt_ids", "cited_ids"}
    if type(record) is not dict or record.keys() != fields:
        raise ValueError("unexpected_fields")
    for key in ("prior_snapshot", "run_snapshot", "receipt_id"):
        if not isinstance(record[key], str) or len(record[key]) > 256:
            raise ValueError("invalid_identity")
    for key in ("authorized_receipt_ids", "cited_ids"):
        values = record[key]
        if not isinstance(values, list) or not all(isinstance(x, str) and x.strip() for x in values):
            raise ValueError("invalid_evidence_list")
    if record["prior_verdict"] not in ("supported", "contradicted", "insufficient"):
        raise ValueError("invalid_prior")
    if any(record[k] not in ("pass", "fail", "unknown") for k in ("predicted", "observed")):
        raise ValueError("invalid_prediction_or_observation")
    return {
        "checked": {"ok": True, "payload": {"evidence_ids": record["cited_ids"]}},
        "comparison": {k: record[k] for k in ("receipt_id", "predicted", "observed")},
        "receipt_ids": record["authorized_receipt_ids"],
        **{k: record[k] for k in ("prior_verdict", "prior_snapshot", "run_snapshot")},
    }


async def review(inputs: dict) -> dict:
    """使用Skill内随附的ReceiptReview节点，不将输入发送给模型。"""
    from openjiuwen.core.common.logging.log_config import configure_log_config
    from openjiuwen.core.runner.runner import Runner
    from openjiuwen.core.workflow import (
        End,
        Start,
        Workflow,
        WorkflowCard,
        WorkflowExecutionState,
    )
    from receipt_review import ReceiptReview

    configure_log_config({"backend": "default", "level": logging.CRITICAL + 1,
                          "output": [], "interface_output": [], "performance_output": []})
    runner = Runner()
    if not await runner.start():
        raise RuntimeError("runner startup failed")
    session = uuid4().hex
    try:
        flow = Workflow(WorkflowCard(id="receipt", name="receipt", version="1"))
        flow.set_start_comp("start", Start())
        flow.add_workflow_comp("review", ReceiptReview(),
                               inputs_schema={k: "${" + k + "}" for k in inputs},
                               outputs_schema={"verdict": "${verdict}"})
        flow.set_end_comp("end", End(), inputs_schema={"result": "${review.verdict}"})
        flow.add_connection("start", "review")
        flow.add_connection("review", "end")
        result = await runner.run_workflow(flow, inputs, session=session)
        if result.state != WorkflowExecutionState.COMPLETED:
            raise RuntimeError("workflow incomplete")
        verdict = result.result["output"]["result"]
        if not verdict["ok"]:
            return {"ok": False, "reason": verdict["reason"]}
        return {"ok": True, **verdict["payload"]["receipt_review"]}
    finally:
        try:
            await runner.release(session)
        finally:
            await runner.stop()


def checked_fields(pairs):
    """禁止同一JSON键在记录中出现两次。"""
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate_fields")
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path, help="Host record, or pre-run expectation when using --junit")
    parser.add_argument("--junit", type=Path, help="Read one exact testcase from a trusted pytest JUnit report")
    args = parser.parse_args()
    try:
        with args.record.open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError("record_too_large")
        record = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=checked_fields)
        if args.junit:
            from junit_record import from_junit
            record = from_junit(record, args.junit)
        inputs = workflow_input(record)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        result = {"ok": False, "reason": "unreadable_record"}
    except ValueError as error:
        result = {"ok": False, "reason": str(error)}
    else:
        with contextlib.redirect_stdout(sys.stderr):
            result = asyncio.run(review(inputs))
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
