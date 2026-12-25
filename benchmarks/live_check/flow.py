"""启动砺知的工作流，顺便记下每次调模型用了多少词元、有没有被拒。由run.py启动，不单独用。

    python flow.py <端口> <记到哪个文件>
"""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))  # 在services/jiuwen里启动
import server
import uvicorn
from openjiuwen.core.runner.callback import LLMCallEvents, get_callback_framework

NO_USE = ("quota", "billing", "arrearage", "budget", "api key", "api_key")  # 没钱了、密钥不对，再试也一样


async def main(port, path):
    with open(path, "a", encoding="utf-8", buffering=1) as out:
        async def asked(**_):
            out.write('{"asked": 1}\n')

        async def used(usage=None, **_):
            out.write(json.dumps({"input": getattr(usage, "input_tokens", 0), "output": getattr(usage, "output_tokens", 0)}) + "\n")

        async def failed(error=None, **_):
            said, status = str(error).lower(), None
            while error is not None and status is None:
                status, error = getattr(error, "status_code", None), error.__cause__
            out.write(json.dumps({"refused": status in (401, 402, 403) or any(w in said for w in NO_USE), "status": status}) + "\n")

        calls = get_callback_framework()
        await calls.register(LLMCallEvents.LLM_INPUT, asked)
        await calls.register(LLMCallEvents.LLM_OUTPUT, used)
        await calls.register(LLMCallEvents.LLM_CALL_ERROR, failed)
        await uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning", access_log=False)).serve()


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]), sys.argv[2]))
