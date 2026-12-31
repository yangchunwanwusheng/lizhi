"""新能力共用的一次结构化提问。模型只产出内容，字段和引用由调用方核对。"""

import asyncio
import json

from pydantic import BaseModel, ValidationError

from agents.retrieval import config_from_env
from workflows.contracts import takes_switches


class Unusable(RuntimeError):
    """模型两次都没有给出可用结构。不回传正文。"""


def plain_mode(base: str) -> dict:
    """关掉供应商的思考模式，换取可预期的延迟。不认识的地址不加私有参数。"""
    return {"enable_thinking": False} if takes_switches(base) else {}


def _strict(node):
    """供应商的严格模式要求每层对象写明必填项并禁止多余字段。"""
    if isinstance(node, dict):
        out = {k: _strict(v) for k, v in node.items() if k not in {"title", "default"}}
        if out.get("type") == "object" and "properties" in out:
            out.update(required=list(out["properties"]), additionalProperties=False)
        return out
    return [_strict(v) for v in node] if isinstance(node, list) else node


def _timed_out(error: BaseException | None) -> bool:
    while error is not None and type(error).__name__ != "APITimeoutError":
        error = error.__cause__
    return error is not None


def _passing(error: BaseException | None) -> bool:
    """断网、超时、限流和对方服务出错，隔一会儿多半就好。额度用完、参数不对，再试也没用。"""
    seen = str(error).lower()
    if any(w in seen for w in ("quota", "billing", "arrearage", "budget", "api key", "maximum context")):
        return False
    while error is not None:
        name, code = type(error).__name__, getattr(error, "status_code", None)
        if name in {"APIConnectionError", "APITimeoutError", "RateLimitError", "InternalServerError"} or isinstance(code, int) and (code in {408, 429} or code >= 500):
            return True
        error = error.__cause__
    return False


async def steady(call, *, tries: int = 5, pause: float = 0.5):
    """遇到一时的故障就等一会儿再来，等的时间逐次加倍。实测断网常常是一分钟里连着断几次，每次不到一秒，所以多试几次比等得久管用。
    等满了时限也没回话的，只再试一次：多半是它要想很久，原样再问几遍还是等不到，反而把核一句话的时间耗光。"""
    late = 0
    for n in range(1, tries + 1):
        try:
            return await call()
        except Exception as error:
            late += _timed_out(error)
            if n == tries or late > 1 or not _passing(error):
                raise
            await asyncio.sleep(pause * 2 ** (n - 1))


def _sample(node: dict, defs: dict):
    """把格式要求写成一个填好说明的样子。先思考再回答时没有严格结构兜底，照着样子写比读一份规格更不容易写错字段名。"""
    node = defs.get(node["$ref"].rpartition("/")[2], node) if "$ref" in node else node
    if "properties" in node:
        return {k: _sample(v, defs) for k, v in node["properties"].items()}
    if node.get("type") == "array":
        return [_sample(node.get("items", {}), defs)]
    choices = node["pattern"].strip("^$()").split("|") if "|" in node.get("pattern", "") else []
    return "或".join(choices) or node.get("description") or node.get("type", "")


async def ask(system: str, user: str, shape: type[BaseModel], *, model: str = "", max_tokens: int = 900, temperature: float = 0.3, timeout: float = 30, think: int = 0, loose: bool = False, strict_repair: bool = False):
    """返回通过shape校验的对象。格式不对时带着原因重写一次，再不行就明确失败。think是允许先想多少个token，0表示不想直接答。loose用在字段名事先定不下来的时候。"""
    from openjiuwen.core.foundation.llm import Model, ModelRequestConfig

    client, request = config_from_env()
    extra, repair = {}, None
    if takes_switches(client.api_base):
        extra = {
            **plain_mode(client.api_base),
            "response_format": {"type": "json_object"} if loose
            else {"type": "json_schema", "json_schema": {"name": shape.__name__.lower(), "strict": True, "schema": _strict(shape.model_json_schema())}},
        }
        if think:
            # 思考模式不能同时约束JSON。只有固定结构的复核任务才在第二次切换为严格格式。
            if strict_repair and not loose:
                repair = ModelRequestConfig(model=model or request.model_name, temperature=temperature, max_tokens=max_tokens, **extra)
            extra = {"enable_thinking": True, "extra_body": {"enable_thinking": True, "thinking_budget": think}}  # 供应商的思考模式不能和严格结构同时用
            max_tokens += think
    config = ModelRequestConfig(model=model or request.model_name, temperature=temperature, max_tokens=max_tokens, **extra)
    caller = Model(client, config)
    schema = shape.model_json_schema()
    form = ("\n想清楚之后只输出一个JSON，字段名照抄：" + json.dumps(_sample(schema, schema.get("$defs", {})), ensure_ascii=False)) if think else ("\n只输出JSON：" + json.dumps(schema, ensure_ascii=False))
    messages = [{"role": "system", "content": system + form}, {"role": "user", "content": user}]
    why = ""
    for _ in range(2):
        if why and repair is not None:
            caller = Model(client, repair)
        said = messages if not why else [*messages, {"role": "user", "content": "上次的输出不能用：" + why + "。请按要求重写整个JSON。"}]
        reply = await steady(lambda said=said, caller=caller: caller.invoke(said, timeout=timeout))  # 时限要逐次传：0.1.23以前的SDK，写进配置里的时限只有头一次造共用的客户端时算数
        text = str(reply.content or "")
        try:
            return shape.model_validate_json(text[text.index("{"): text.rindex("}") + 1])
        except (ValueError, ValidationError) as error:
            why = "；".join(f"{'.'.join(map(str, e['loc']))} {e['msg']}" for e in error.errors()[:3]) if isinstance(error, ValidationError) else "不是完整的JSON"
    raise Unusable(why)
