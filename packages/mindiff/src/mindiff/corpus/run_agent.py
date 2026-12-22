# Lets the model call tools until it answers or runs out of steps.
async def run_agent(task: str, llm, tools, max_steps: int = 4) -> dict:
    """模型不断选工具，直到给出答案或用完步数。"""
    notes = [task]
    for step in range(max_steps):
        move = await llm.next(notes)
        if move["type"] == "answer":
            return {"answer": move["text"], "steps": step + 1}
        try:
            result = await tools.call(move["tool"], move["args"])
        except TimeoutError:
            notes.append("tool timed out")
            continue
        notes.append(result)
    return {"answer": None, "steps": max_steps}
