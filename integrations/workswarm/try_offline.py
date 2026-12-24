"""一条命令看完整流程：编排脚本是真的，代码真的会跑，三个角色和候选人用离线替身。不联网，不花钱。

用法：python try_offline.py
"""
import asyncio
import json
from pathlib import Path

from openjiuwen.agent_teams.workflow.engine import MockBackend
from openjiuwen.agent_teams.workflow.engine.runner import run_workflow

import substitute

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "mock-interview-swarm/scripts/workflow.py"


class Substitute(MockBackend):
    def _pick_raw(self, prompt, opts, schema_json, rng):
        return substitute.answer(opts["label"], prompt)


if __name__ == "__main__":
    args = json.loads((HERE / "example.json").read_text("utf-8"))
    result = asyncio.run(run_workflow(str(SCRIPT), args=args, backend=Substitute()))
    print("（面试官、核对员、复盘员和候选人都是离线替身，代码是真的跑了）\n")
    for turn in result["dialogue"]:
        print(turn["who"] + "：" + turn["text"])
    print("\n" + result["report"])
