"""带工具的智能体，干完一件事就拆掉。检查员和还原员共用这副架子。

次数有上限，办完就收尾，断网和限流接着刚才的地方再试，工具和会话用完即收回。
"""

import asyncio
import contextlib
import uuid

from openjiuwen.core.foundation.llm import ModelRequestConfig
from openjiuwen.core.foundation.tool import LocalFunction, ToolCard
from openjiuwen.core.single_agent import AgentCard, ReActAgent, ReActAgentConfig
from openjiuwen.core.single_agent.rail.base import AgentRail
from openjiuwen.harness.rails.model_anomaly_detection_rail import (
    ModelAnomalyDetectionRail,
)

from agents.ask import plain_mode
from agents.retrieval import config_from_env


class Budget(AgentRail):
    """办完就收尾。次数用完也收尾，不让模型一直试下去。"""

    def __init__(self, limit, settled):
        super().__init__()
        self.limit, self.settled, self.used = limit, settled, 0

    async def before_invoke(self, ctx):
        self.used = 0

    async def before_tool_call(self, ctx):
        self.used += 1
        if self.used > self.limit:
            ctx.request_force_finish({"output": "次数用完", "result_type": "answer"})

    async def after_tool_call(self, ctx):
        if self.settled():
            ctx.request_force_finish({"output": "办完了", "result_type": "answer"})


class Worker:
    """tools是[(名字, 说明, 参数, 函数)]。think是每一步允许先想多少个token，0表示直接答。"""

    def __init__(self, runner, name, duty, system, tools, *, limit, model="", think=0, temperature=0.2):
        self.runner, self.key, self.limit = runner, uuid.uuid4().hex, limit
        client, request = config_from_env()
        self.tools = [LocalFunction(ToolCard(id=f"lizhi_{call}_{self.key}", name=call, description=about, input_params=params), do) for call, about, params, do in tools]
        self.agent = ReActAgent(AgentCard(id=f"lizhi_{name}_{self.key}", name=name, description=duty))
        chosen, mode = model or request.model_name, plain_mode(client.api_base)
        if mode and think:
            mode = {"enable_thinking": True, "extra_body": {"enable_thinking": True, "thinking_budget": think}}
        self.agent.configure(ReActAgentConfig(
            model_client_config=client, model_config_obj=ModelRequestConfig(model=chosen, temperature=temperature, max_tokens=1500 + think, **mode),
            model_name=chosen, max_iterations=limit + 2, parallel_tool_calls=False, prompt_template=[{"role": "system", "content": system}]))

    def settled(self) -> bool:
        """这件事办完没有。"""
        raise NotImplementedError

    async def __aenter__(self):
        for tool in self.tools:
            self.runner.resource_mgr.add_tool(tool)
            self.agent.ability_manager.add(tool.card)
        await self.agent.register_rail(Budget(self.limit, self.settled))
        await self.agent.register_rail(ModelAnomalyDetectionRail(transient_max_retries=4, transient_base_delay_seconds=0.5))
        return self

    async def __aexit__(self, *_):
        for tool in self.tools:
            self.runner.resource_mgr.remove_tool(tool.card.id)
        with contextlib.suppress(Exception):
            await asyncio.shield(self.runner.release(self.key))

    async def tell_agent(self, query: str) -> None:
        """接着同一段对话往下说，所以它记得自己试过什么。"""
        await self.runner.run_agent(self.agent, {"query": query, "conversation_id": self.key}, session=self.key)
