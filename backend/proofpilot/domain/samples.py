"""契约样例：把「信息不全」的四种状态固化成可读的形状。

B/C/A 三条线读同一个任务详情，但真实数据经常是不完整的。这些样例给出四类
不完整状态下的**确定性形状**，让下游不用各自猜测，也防止把「缺信息」误当成
「能力差」或「成功」：

- ``no_jd``：没有 JD 原文，无法判断技能匹配，因此不给技能结论；
- ``no_project``：没有任何项目证据，报告只能说明「无证据」，不能给分；
- ``source_invalid``：部分来源已失效，标注降级，不把缺失记成失败；
- ``unknown_usage``：供应商没回报用量，费用记为未知而不是 0 元。

样例是纯数据，不含真实用户内容，也不参与运行时逻辑。
"""

from proofpilot.domain import sources

# 样例共用的字段说明：下游按 ``notes`` 判断这条状态该怎么读。
_NO_CONCLUSION = "缺少必要事实，不产生能力结论"

SAMPLE_NAMES = ("no_jd", "no_project", "source_invalid", "unknown_usage")


def _budget(*, minutes_used: int, cost_known: bool) -> dict:
    """预算投影样例；价格未知时 ``committed`` 是 None，不是 0。"""
    return {
        "accounts": {
            "minutes": {"limit": 30, "committed": minutes_used, "remaining": 30 - minutes_used},
            "tokens": {"limit": 120_000, "committed": 1500, "remaining": 118_500},
            "cost_micros": {
                "limit": 2_000_000,
                "committed": 2000 if cost_known else None,
                "remaining": 1_998_000 if cost_known else None,
            },
        },
        "pricing": {"known": cost_known, "source": "deploy-config" if cost_known else "unknown"},
    }


def _source(*, kind: str, purpose: str, review: str, admitted: bool) -> dict:
    """来源视图样例，字段与 ``sources.public_source`` 一致。"""
    return {
        "source_kind": kind,
        "purpose": purpose,
        "review_status": review,
        "revision": 1,
        "catalog_admitted": admitted,
        "supports_evidence": admitted and purpose == sources.EVIDENCE_PURPOSE,
    }


def no_jd() -> dict:
    """没有 JD 原文：技能关联为空，计划只按题库与已确认事实推进。"""
    return {
        "name": "no_jd",
        "notes": "未提供 JD 原文，无法判断岗位技能匹配；不推断缺口，也不因此降低评价。",
        "jd": "",
        "skill_links": [],
        "conclusions": [],
        "reason": _NO_CONCLUSION,
    }


def no_project() -> dict:
    """没有任何项目证据：报告说明「证据为空」，不给能力分数。"""
    return {
        "name": "no_project",
        "notes": "没有任何来源与证据，报告只陈述事实，不给出能力结论。",
        "sources": [],
        "evidence_count": 0,
        "conclusions": [],
        "reason": _NO_CONCLUSION,
    }


def source_invalid() -> dict:
    """部分来源失效：已失效的退出目录，剩余来源照常展示，缺的不记成失败。"""
    return {
        "name": "source_invalid",
        "notes": "一条参考项目来源已被驳回、另一条用户项目仍有效；缺失不等于能力差。",
        "sources": [
            _source(kind="reference_project", purpose="claim_evidence", review="rejected", admitted=False),
            _source(kind="user_project", purpose="claim_evidence", review="reviewed", admitted=True),
        ],
        "degraded": True,
        "conclusions": [],
        "reason": "部分来源不可用，只按仍有效的事实陈述，不推断缺失部分。",
    }


def unknown_usage() -> dict:
    """供应商未回报用量：token 与费用记为未知，不写 0 元也不写估算值。"""
    return {
        "name": "unknown_usage",
        "notes": "供应商未回报用量，费用与 token 记为未知；未知不等于免费。",
        "metrics": {"usage_reported": False, "missing_usage": ["tokens", "cost_micros"]},
        "budget": _budget(minutes_used=8, cost_known=False),
        "conclusions": [],
        "reason": "用量未知，不做费用结论，也不把未知当作 0 消耗。",
    }


_BUILDERS = {
    "no_jd": no_jd,
    "no_project": no_project,
    "source_invalid": source_invalid,
    "unknown_usage": unknown_usage,
}


def build(name: str) -> dict:
    """按名字取一个样例副本；未知名字直接拒绝，避免下游读到手写变体。"""
    if name not in _BUILDERS:
        raise ValueError(f"未知契约样例：{name}")
    return _BUILDERS[name]()


def all_samples() -> list[dict]:
    """全部样例，供文档与测试遍历。"""
    return [build(name) for name in SAMPLE_NAMES]
