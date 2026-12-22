"""新能力共用的一次结构化提问。模型只产出内容，字段和引用由调用方核对。"""

import json
import os

from pydantic import BaseModel, ValidationError

from agents.retrieval import config_from_env


class Unusable(RuntimeError):
    """模型两次都没有给出可用结构。不回传正文。"""


def _structured(base: str) -> bool:
    from urllib.parse import urlsplit

    gateway = os.environ.get("DASHSCOPE_URL", "").strip().rstrip("/")
    return urlsplit(base).hostname in {"api.siliconflow.cn", "dashscope.aliyuncs.com"} or bool(gateway and base.startswith(gateway + "/"))


def plain_mode(base: str) -> dict:
    """关掉供应商的思考模式，换取可预期的延迟。不认识的地址不加私有参数。"""
    return {"enable_thinking": False} if _structured(base) else {}


def _strict(node):
    """供应商的严格模式要求每层对象写明必填项并禁止多余字段。"""
    if isinstance(node, dict):
        out = {k: _strict(v) for k, v in node.items() if k not in {"title", "default"}}
        if out.get("type") == "object" and "properties" in out:
            out.update(required=list(out["properties"]), additionalProperties=False)
        return out
    return [_strict(v) for v in node] if isinstance(node, list) else node


async def ask(system: str, user: str, shape: type[BaseModel], *, model: str = "", max_tokens: int = 900, temperature: float = 0.3, timeout: float = 30, think: int = 0):
    """返回通过shape校验的对象。格式不对时带着原因重写一次，再不行就明确失败。think是允许先想多少个token，0表示不想直接答。"""
    from openjiuwen.core.foundation.llm import Model, ModelRequestConfig

    client, request = config_from_env()
    extra = {}
    if _structured(client.api_base):
        extra = {
            **plain_mode(client.api_base),
            "response_format": {"type": "json_schema", "json_schema": {"name": shape.__name__.lower(), "strict": True, "schema": _strict(shape.model_json_schema())}},
        }
        if think:
            extra = {"enable_thinking": True, "extra_body": {"enable_thinking": True, "thinking_budget": think}}  # 供应商的思考模式不能和严格结构同时用
            max_tokens += think
    config = ModelRequestConfig(model=model or request.model_name, temperature=temperature, max_tokens=max_tokens, **extra)
    caller = Model(client.model_copy(update={"timeout": timeout}), config)
    messages = [{"role": "system", "content": system + "\n只输出JSON：" + json.dumps(shape.model_json_schema(), ensure_ascii=False)}, {"role": "user", "content": user}]
    why = ""
    for _ in range(2):
        reply = await caller.invoke(messages if not why else [*messages, {"role": "user", "content": "上次的输出不能用：" + why + "。请按要求重写整个JSON。"}])
        text = str(reply.content or "")
        try:
            return shape.model_validate_json(text[text.index("{"): text.rindex("}") + 1])
        except (ValueError, ValidationError) as error:
            why = "；".join(f"{'.'.join(map(str, e['loc']))} {e['msg']}" for e in error.errors()[:3]) if isinstance(error, ValidationError) else "不是完整的JSON"
    raise Unusable(why)
