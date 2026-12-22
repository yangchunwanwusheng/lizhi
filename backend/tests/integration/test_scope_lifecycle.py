"""Issue #110：限制随项目走，清空、改写、删除保存后立刻生效。"""
from tests.integration.test_product_flow import client  # noqa: F401  复用隔离数据库夹具


def _body(base_id, exclusions, projects):
    return {"role": "后端", "base_id": base_id, "exclusions": exclusions, "projects": projects}


def _project(key, exclusions=""):
    return {"id": key, "name": key, "contribution": "我负责评测", "exclusions": exclusions}


async def test_mirrored_global_limit_is_removed_with_its_project(client):  # noqa: F811
    mid = (await client.post("proofpilot/missions", json={"title": "边界", "role": "后端开发"})).json()["id"]
    first = await client.put(f"studio/dossiers/{mid}", json=_body(
        None, "前端由队友负责", [_project("alpha", "前端由队友负责"), _project("beta")]))
    assert first.status_code == 200, first.text
    saved = (await client.get("studio/dossiers")).json()["items"][0]["profile"]
    # 同一句只在所属项目里出现一次
    assert saved["exclusions"] == "" and saved["projects"][0]["exclusions"] == "前端由队友负责"
    again = await client.put(f"studio/dossiers/{mid}", json=_body(
        first.json()["id"], "前端由队友负责", [_project("beta")]))
    assert again.status_code == 200, again.text
    saved = (await client.get("studio/dossiers")).json()["items"][0]["profile"]
    assert "队友" not in str(saved["exclusions"]) + str(saved["projects"])
