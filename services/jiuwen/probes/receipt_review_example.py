"""Run the receipt review component with synthetic observations and a real local Runner."""

import asyncio
import json
import logging
import sys
from pathlib import Path
from uuid import uuid4

from openjiuwen.core.common.logging.log_config import configure_log_config
from openjiuwen.core.runner.runner import Runner
from openjiuwen.core.workflow import (
    End,
    Start,
    Workflow,
    WorkflowCard,
    WorkflowExecutionState,
)

if __package__ == "jiuwen_receipt_review":
    from . import ReceiptReview
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from workflows.receipt_review import ReceiptReview


def graph() -> Workflow:
    """Build a minimal workflow with one deterministic review node."""
    flow = Workflow(WorkflowCard(id="execution-review", name="execution-review", version="1"))
    flow.set_start_comp("start", Start())
    fields = ("checked", "comparison", "receipt_ids", "prior_verdict", "prior_snapshot", "run_snapshot")
    flow.add_workflow_comp(
        "review",
        ReceiptReview(),
        inputs_schema={field: "${" + field + "}" for field in fields},
        outputs_schema={"verdict": "${verdict}"},
    )
    flow.set_end_comp("end", End(), inputs_schema={"result": "${review.verdict}"})
    flow.add_connection("start", "review")
    flow.add_connection("review", "end")
    return flow


async def main() -> None:
    """Cover reversal, confirmation, uncertainty and a misrouted receipt."""
    configure_log_config({"backend": "default", "level": logging.CRITICAL + 1,
                          "output": [], "interface_output": [], "performance_output": []})
    runner = Runner()
    if not await runner.start():
        raise RuntimeError("Runner startup failed")
    try:
        flow = graph()
        cases = [
            ("pass", "pass", "contradicted", "build-A", "r1", "retract"),
            ("fail", "fail", "supported", "build-A", "r1", "confirm"),
            ("pass", "fail", "supported", "build-B", "r1", "unresolved"),
            ("pass", "unknown", "supported", "build-A", "r1", "unresolved"),
            ("unknown", "pass", "supported", "build-A", "r1", "unresolved"),
            ("pass", "pass", "contradicted", "build-A", "r2", "receipt_mismatch"),
        ]
        for predicted, observed, prior, snapshot, receipt, expected in cases:
            inputs = {
                "checked": {"ok": True, "payload": {"evidence_ids": ["r1"], "previous_change": "confirm"}},
                "comparison": {"receipt_id": receipt, "predicted": predicted, "observed": observed},
                "receipt_ids": ["r1"], "prior_verdict": prior,
                "prior_snapshot": "build-A", "run_snapshot": snapshot,
            }
            session = uuid4().hex
            try:
                outcome = await runner.run_workflow(flow, inputs, session=session)
                if outcome.state != WorkflowExecutionState.COMPLETED:
                    raise RuntimeError(outcome.state)
                result = outcome.result["output"]["result"]
                actual = result["payload"]["previous_change"] if result["ok"] else result["reason"]
                print(json.dumps({"expected": expected, "actual": actual, "result": result}))
                if actual != expected:
                    raise AssertionError((actual, expected))
            finally:
                await runner.release(session)
    finally:
        await runner.stop()


def run() -> None:
    """Run from the installed command line or directly from this repository."""
    asyncio.run(main())


if __name__ == "__main__":
    run()
