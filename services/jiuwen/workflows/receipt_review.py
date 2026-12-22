"""Review a frozen binary claim against a trusted external execution receipt."""

from openjiuwen.core.workflow import (
    End,
    Start,
    Workflow,
    WorkflowCard,
    WorkflowComponent,
)


class ReceiptReview(WorkflowComponent):
    """Apply after authorization and citation checks, with no extra model call."""

    async def invoke(self, inputs, session, context):
        checked = inputs["checked"]
        if checked["ok"] is False:
            return {"verdict": checked}
        if checked["ok"] is not True:
            return {"verdict": {"ok": False, "reason": "invalid_check", "error": "Expected an authorized result"}}
        comparison = inputs["comparison"]
        receipt_id = comparison["receipt_id"]
        payload = checked["payload"]
        cited = payload.get("evidence_ids")
        if (not isinstance(receipt_id, str) or not receipt_id.strip() or not isinstance(cited, list)
                or receipt_id not in cited or inputs["receipt_ids"] != [receipt_id]):
            return {"verdict": {"ok": False, "reason": "receipt_mismatch", "error": "Receipt identity mismatch"}}
        change, basis = compare(
            comparison, inputs.get("prior_verdict"), inputs.get("prior_snapshot"), inputs.get("run_snapshot")
        )
        result = {
            **payload,
            "workflow_previous_change": payload.get("previous_change"),
            "previous_change": change,
            "change_reason": basis,
            "receipt_review": {"receipt_id": receipt_id, "predicted": comparison["predicted"],
                               "observed": comparison["observed"], "basis": basis, "change": change},
        }
        return {"verdict": {"ok": True, "payload": result}}


def compare(run: dict, prior: str | None, snapshot: str | None, executed: str | None) -> tuple[str, str]:
    """Keep claim truth separate from whether the previous assessment was correct."""
    if not isinstance(snapshot, str) or not snapshot.strip() or snapshot != executed:
        return "unresolved", "scope_mismatch"
    if run["observed"] not in ("pass", "fail"):
        return "unresolved", "incomplete_execution"
    if run["predicted"] not in ("pass", "fail") or prior not in ("supported", "contradicted"):
        return "unresolved", "no_binary_prior"
    matched = run["predicted"] == run["observed"]
    change = "confirm" if matched == (prior == "supported") else "retract"
    return change, "matched" if matched else "refuted"


def review_graph() -> Workflow:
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
