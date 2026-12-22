"""跨服务契约探针：读入后端实际送出的 live_turn 请求，走真实契约链并输出读回摘要。

用法（在 services/jiuwen 的虚拟环境）：
    python -I -B -X utf8 tests/contract/read_evidence_probe.py <request.json>

链路：Request 构造 → workflow_inputs → validate_request_node → bounded_retrieval（真实读取闭包）。
不调用模型。输出一行 JSON，供后端集成测试与人工复核。
"""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from agents.retrieval import bounded_retrieval
from workflows.contracts import Request, workflow_inputs
from workflows.nodes import validate_request_node


async def main(payload: dict) -> None:
    request = Request(**payload)
    raw = workflow_inputs(request)
    validated = validate_request_node(**raw)
    read = await bounded_retrieval(validated["evidence"], request.claim, request.budget.max_tool_calls, "contract-probe")
    print(
        json.dumps(
            {
                "ok": True,
                "ids": validated["ids"],
                "used": read["used_ids"],
                "tool_calls": read["tool_calls"],
                "types": validated["evidence_types"],
                "allowed_actions": validated["allowed_actions"],
                "digest": read["digest"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    try:
        with open(sys.argv[1], encoding="utf-8") as handle:
            payload = json.load(handle)
        asyncio.run(main(payload))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": type(exc).__name__, "detail": str(exc)[:300]}, ensure_ascii=False))
        sys.exit(2)
