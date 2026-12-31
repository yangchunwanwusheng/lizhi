"""只有本项目超时退出的判题容器由回收器接管。"""
import json

import httpx
import pytest

from proofpilot.domain import sandbox_runner as runner


async def test_only_reap_our_finished_challenges(monkeypatch):
    monkeypatch.setattr(runner, "INSTANCE", "study-one")
    deleted = []

    def handle(request):
        if request.method == "GET":
            filters = json.loads(request.url.params["filters"])
            assert set(filters["label"]) == {"proofpilot.instance=study-one", "proofpilot.challenge=true"}
            own = {"State": "exited", "Created": 1, "Labels": {"proofpilot.instance": "study-one", "proofpilot.challenge": "true"}}
            return httpx.Response(200, json=[
                dict(own, Id="old"), dict(own, Id="gone"), dict(own, Id="new", Created=85),
                dict(own, Id="active", State="running"), dict(own, Id="unrelated", Labels={}),
                dict(own, Id="other", Labels={**own["Labels"], "proofpilot.instance": "study-two"}),
            ])
        assert request.method == "DELETE"
        assert "force" not in request.url.params
        deleted.append(request.url.path)
        return httpx.Response(404 if request.url.path.endswith("gone") else 204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://docker") as client:
        await runner.reap_finished(client, now=100)
    assert deleted == ["/containers/old", "/containers/gone"]


async def test_local_mode_has_no_cleaner(monkeypatch):
    monkeypatch.setenv("SANDBOX_MODE", "local")
    monkeypatch.setenv("PROOFPILOT_RUNNER_INSTANCE", "study-one")
    monkeypatch.setattr(runner.asyncio, "create_task", lambda *_: pytest.fail("started a Docker task"))
    async with runner.lifespan(None):
        pass
