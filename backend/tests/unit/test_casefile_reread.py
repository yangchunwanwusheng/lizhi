"""更正分工以后再读一次仓库：照新分工读到的代码可以接着问，更正前读的不再用。"""

from types import SimpleNamespace

import pytest

from proofpilot.domain import casefile, interview_catalog, withheld

OLD, NEW = "我负责订单提交和超时重试。", "我只写了超时重试，提交是同事做的。"
PROFILE = {"role": "后端开发", "company": "", "jd": "", "goal": ""}


def corrected(read=("s1",), text=NEW):
    since = {"of": sorted(withheld.mark(one) for one in (OLD, "", text)), **({"read": list(read)} if read is not None else {})}
    return {"project:p-p1": SimpleNamespace(state="on", text=text, since=since)}


def material(scan, contribution=OLD):
    piece = {"path": "jobs/retry.py", "line": 3, "excerpt": "def retry(): ..."}
    return {"origin": "repository", "commit": "c1", "scan_id": scan, "dossier": {"projects": [{"id": "p1", "name": "订单台", "contribution": contribution, "repository_scan": scan}]},
            "project_sources": {"p-p1": {"scan_id": scan, "version": "c1", "pieces": [piece]}}, "code_audits": [{"claim": contribution, "evidence": [piece]}], "code_evidence": [piece]}


@pytest.mark.parametrize(("scan", "read", "contribution", "asked"), [
    ("s1", ("s1",), OLD, False),  # 更正之前读的，对应旧分工
    ("s2", ("s1",), OLD, True),  # 更正之后又读了一次，档案里还是旧说法
    ("s2", ("s1",), NEW, True),  # 新说法也写进了档案
    ("s1", ("s1",), NEW, False),  # 只改了档案，代码还是照旧分工挑的
    ("s2", None, OLD, False),  # 不知道更正时读过哪些，就不用
])
def test_code_read_again_after_the_correction_can_be_asked_about(scan, read, contribution, asked):
    source, choices = material(scan, contribution), corrected(read)
    plan, _ = casefile._overlay({"profile": PROFILE, "material": source}, (), choices)
    entry = interview_catalog.catalog_for(plan).entry("p-p1")
    assert entry.contribution == NEW and bool(entry.code) is asked
    _, seen = casefile._settled(PROFILE, source, choices, view="plan")
    assert bool(seen["project_sources"]) is asked and bool(seen["code_evidence"]) is asked
    assert seen["dossier"]["projects"][0]["contribution"] == NEW
