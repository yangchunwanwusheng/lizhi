# Looks up a tool, checks who is asking, then runs it.
def dispatch_tool(name: str, args: dict, registry, user) -> dict:
    """先找工具，再查权限，最后执行。"""
    tool = registry.get(name)
    if tool is None:
        return {"error": "unknown_tool"}
    if tool.dangerous and not user.is_admin:
        return {"error": "forbidden"}
    try:
        return {"result": tool.run(**args)}
    except ValueError as error:
        return {"error": str(error)}
