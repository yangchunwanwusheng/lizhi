"""把案卷这一关接进工作流。没有带案卷的请求原样通过，记录留空。"""

from openjiuwen.core.workflow import WorkflowComponent

from context.contract import CaseFile
from context.gate import assemble


class CasefileComponent(WorkflowComponent):
    async def invoke(self, inputs, session, context):
        if not inputs.get("casefile"):
            return {"digest": inputs["digest"], "history_text": inputs["history_text"], "used_ids": inputs["used_ids"], "record": {}}
        file = CaseFile.model_validate(inputs["casefile"])
        given = await assemble(file, inputs["sections"], f"{inputs.get('question') or ''}\n{inputs.get('answer') or ''}")
        return {"digest": "\n\n".join(given.materials), "history_text": "\n".join(f"- {row}" for row in given.history) or "（无）",
                "used_ids": given.used_ids, "record": given.record}
