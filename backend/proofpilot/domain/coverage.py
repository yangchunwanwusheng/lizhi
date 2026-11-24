"""岗位技能证据对照：JD 提及的技能映射到证据阶梯，只做定性分层不产生匹配分数。

三档：measured（该技能题族有实测作答——至少一次 correct/incorrect 的有效测量，附族级
三态判定）> mentioned（无有效测量，项目主张或面试回答原文提及）> unrecorded（系统内无
任何记录）。执行超时/系统错误等未评价作答不构成测量，不能把题族撑进实测档；提及不等于
掌握，实测未判定也如实展示为暂不可判定；纯投影，无持久化与提交链路变更。

技能词表与详情、策略共用 ``contracts.jd_skill_links``：有 role_id 的当前岗位用岗位包
版本化词表，旧文本任务退回旧词表，版本不可还原时明确报 vocabulary_unavailable 而不
拿旧词表冒充。``vocabulary_status()`` 单独给出这一状态，供报告区别"没 JD / 没命中 /
词表不可用"三种空结果。
"""

from proofpilot.domain.contracts import jd_skill_links, match_skills_in_text, skill_terms
from proofpilot.domain.portfolio import SCORED_OUTCOMES

# 旧词表技能词到题族技能名的映射，与 policy.TASK_REQUIREMENTS 的技能集合同源（反向）。
# 岗位包新词表（tool-calling / retrieval 等）暂无挑战题族，映射不到就只做提及/无记录分层。
# java 不映射到"消息幂等"：幂等题族测量的是幂等设计（对应 idempotency），不是 Java 语言
# 本身；Java 行只能依据真正测量 Java 的题族或材料提及降档，不借幂等族判定冒充实测。
CHALLENGE_SKILL_BY_JD_SKILL = {
    "python": "Python 边界条件",
    "sql": "SQL 连接语义",
    "idempotency": "消息幂等",
}


def _links(mission) -> dict:
    """与详情/策略同一入口取版本化 JD 技能关联，避免第二套词表口径。"""
    return jd_skill_links(
        getattr(mission, "jd", ""),
        getattr(mission, "role", ""),
        role_id=getattr(mission, "role_id", None),
        profile_revision=getattr(mission, "profile_revision", None),
    )


def vocabulary_status(mission) -> dict:
    """返回对照的词表状态与原因，让报告区别三种空结果而不是一律显示"没提及"。"""
    links = _links(mission)
    return {"status": links["status"], "reason": links["reason"], "vocabulary": links["vocabulary"]}


def project_jd_skill_coverage(mission, records: list[dict], family_groups: list[dict]) -> list[dict]:
    """对岗位提及的每个技能给出证据阶梯；空列表的含义见 vocabulary_status(mission)。

    records 必须是调用方已做可见性过滤的发生顺序记录（与报告同一口径），实战未结束
    时 practice 回答已隐藏，不会在这里泄露。版本不可还原时返回空列表，报告同时输出
    vocabulary_unavailable 状态，不退回旧词表出对照。
    """
    jd_skills = _links(mission)["skills"]
    if not jd_skills:
        return []
    verdict_by_skill = _verdict_by_challenge_skill(family_groups)
    terms = skill_terms(getattr(mission, "role_id", None), getattr(mission, "profile_revision", None))
    mentioned_by_skill = _mentioned_record_ids(records, {item["skill_id"] for item in jd_skills}, terms)
    result = []
    for item in jd_skills:
        skill_id = item["skill_id"]
        challenge_skill = CHALLENGE_SKILL_BY_JD_SKILL.get(skill_id)
        verdict = verdict_by_skill.get(challenge_skill)
        mentioned = sorted(mentioned_by_skill.get(skill_id, []))
        measured = verdict is not None and verdict["has_valid_measurement"]
        if measured:
            # 只有族内存在 correct/incorrect 的有效测量才算实测档；仅有执行超时等
            # 未评价作答的族不能把该技能撑进 measured（与 portfolio 判定同一口径）。
            tier = "measured"
            record_ids = verdict["record_ids"]
            verdict_status = verdict["status"]
            evidence_count = verdict["evidence_count"]
        elif mentioned:
            tier = "mentioned"
            record_ids = mentioned
            verdict_status = None
            evidence_count = 0
        else:
            tier = "unrecorded"
            record_ids = []
            verdict_status = None
            evidence_count = 0
        result.append(
            {
                "skill_id": skill_id,
                "term": item["name"],
                "quotes": [evidence["quote"] for evidence in item["evidence"]],
                "challenge_skill": challenge_skill,
                "tier": tier,
                # 判定状态只随实测档透出：未构成有效测量的族判定（undetermined）
                # 对无实测/无记录的行没有含义，置空避免"未记录却有判定"的矛盾展示。
                "verdict_status": verdict_status,
                "evidence_count": evidence_count,
                "record_ids": record_ids,
                "author": "rule",
                "note": _note(tier, verdict, challenge_skill),
            }
        )
    return result


def _verdict_by_challenge_skill(family_groups: list[dict]) -> dict[str, dict]:
    """按挑战技能聚合族级判定、作答记录与有效测量事实。

    当前每个技能只有一个题族；聚合顺序（attained 优先于 not_attained，再优先于
    undetermined）是为将来一技能多族预留的确定性规则，出现多族时需在决策记录复述。
    has_valid_measurement 表示族内至少一次 correct/incorrect 作答：执行超时等未评价
    作答不构成测量（portfolio.classify_attempt 同一口径），不能作为实测档依据。
    """
    merged: dict[str, dict] = {}
    order = {"attained": 0, "not_attained": 1, "undetermined": 2}
    for family in family_groups:
        verdict = family.get("verdict") or {}
        measured = _has_valid_measurement(family)
        for skill in family["skills"]:
            current = merged.get(skill)
            missing = list(family.get("missing_conditions") or [])
            if current is None:
                merged[skill] = {
                    "status": verdict.get("status", "undetermined"),
                    "evidence_count": verdict.get("evidence_count", 0),
                    "record_ids": list(family["record_ids"]),
                    "missing_conditions": missing,
                    "has_valid_measurement": measured,
                }
                continue
            if order[verdict.get("status", "undetermined")] < order[current["status"]]:
                current["status"] = verdict.get("status", "undetermined")
            current["evidence_count"] += verdict.get("evidence_count", 0)
            current["record_ids"] = _dedupe(current["record_ids"] + family["record_ids"])
            # 多族聚合时保留全部缺因，文案才不会把污染族说成只是证据不足。
            current["missing_conditions"] = _dedupe(current["missing_conditions"] + missing)
            current["has_valid_measurement"] = current["has_valid_measurement"] or measured
    return merged


def _has_valid_measurement(family: dict) -> bool:
    """族内是否至少有一次 correct/incorrect 的有效测量。

    只看四个分区的逐条 outcome，与 portfolio.SCORED_OUTCOMES 同一口径：
    not_evaluated / system_error / invalid_submission / unknown 都不算测量。
    """
    for partition in ("training", "transfer", "unadmitted_retest", "independent_retest"):
        for outcome in (family.get(partition) or {}).get("outcomes") or []:
            if outcome.get("outcome") in SCORED_OUTCOMES:
                return True
    return False


def _mentioned_record_ids(
    records: list[dict],
    skill_ids: set[str],
    terms: dict[str, tuple[str, tuple[str, ...]]] | None,
) -> dict[str, list[str]]:
    """在项目主张与面试回答原文里匹配岗位技能词，返回 skill_id 到记录 id 列表。

    与 JD 提取共用同一版本化词表（按任务的 role_id/profile_revision 解析）；词表
    不可还原时返回空映射，不退回旧词表。``terms`` 由调用方解析一次复用，避免逐条
    记录重复取词表。
    """
    if terms is None:
        return {}
    mentioned: dict[str, list[str]] = {}
    for record in records:
        if record["kind"] not in {"claim", "answer"}:
            continue
        text = record["data"].get("text")
        if not isinstance(text, str) or not text:
            continue
        for item in match_skills_in_text(text, terms):
            if item["skill_id"] in skill_ids:
                mentioned.setdefault(item["skill_id"], []).append(record["id"])
    return mentioned


def _note(tier: str, verdict: dict | None, challenge_skill: str | None) -> str:
    """阶梯说明文案；判定状态沿用 identifiability 的三态语义，不产生能力分数。"""
    if challenge_skill is None:
        if tier == "mentioned":
            return "仅在项目主张或面试回答中被提及；提及不等于掌握，独立实操能力尚未测量，当前题库未覆盖。"
        return "岗位提及但系统内暂无任何记录；当前题库未覆盖该技能。"
    if tier == "measured":
        if verdict["status"] == "attained":
            return "有实测作答，复测判定达标；明细以报告技能区为准。"
        if verdict["status"] == "not_attained":
            return "有实测作答，复测判定未达标。"
        missing = verdict.get("missing_conditions") or []
        if not missing:
            # 族内尚无复测作答（missing_conditions 为空）与"做了复测但证据量不足"是
            # 两种事实；对只做过训练题的用户说"已答过的复测题不可重做"是误导。
            return "有实测作答，但尚未做独立复测，暂不可判定。"
        # 区分"证据不足"与"被污染"：与族级 missing_conditions 同一事实，不说成同一种。
        contaminated = bool(set(missing) - {"insufficient_clean_observations"})
        if contaminated:
            return "有实测作答，但提示暴露或作答条件不满足，暂不可判定；缺因见技能区。"
        return "有实测作答，但干净复测证据数量不足，暂不可判定；已答过的复测题不可重做。"
    if tier == "mentioned":
        return "无实测作答，仅在项目主张或面试回答中被提及；提及不等于掌握。"
    if verdict is not None:
        # 题族存在但族内作答均未构成有效测量（执行超时等未评价作答）：
        # 不能说"暂无任何记录"，也不能说"有实测作答"。
        return "有作答记录，但均未构成有效测量，暂不能作为该技能的实测证据。"
    return "岗位提及但系统内暂无任何记录；可从专项训练与独立复测开始积累证据。"


def _dedupe(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))
