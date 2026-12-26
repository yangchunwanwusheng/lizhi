"""接口测试里的智能体服务都是替身，没有核前提这个入口。不去连它，免得每一轮白等一次。"""

import pytest


@pytest.fixture(autouse=True)
def no_premise_check(monkeypatch):
    from proofpilot.domain import premises

    async def unfinished(*_):
        return None

    monkeypatch.setattr(premises, "check", unfinished)
