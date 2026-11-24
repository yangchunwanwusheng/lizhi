"""ProofPilot 命令与外部结果的运行时边界，以及面试会话状态的共享判据。"""

import re

from proofpilot.domain import roles
from proofpilot.core.errors import InvalidInputError, StateConflictError

# 岗位选择的稳定错误码：前端按语义分支，不依赖文案。
CODE_ROLE_UNKNOWN = "proofpilot.role.unknown"
CODE_ROLE_UNAVAILABLE = "proofpilot.role.not_available"
CODE_ROLE_CONFLICT = "proofpilot.role.conflict"
CODE_ROLE_IMMUTABLE = "proofpilot.role.immutable"

# 回答与跳过都结束问题的等待状态；跳过是未作答事实，不参与能力测量。
RESOLVED_QUESTION_KINDS = frozenset({"answer", "skip"})
ASSESSMENT_FIELD_NAMES = frozenset({"summary", "verdict", "evidence_ids", "strengths", "gaps", "next_step", "uncertainty"})


def assessment_text_value(value):
    """将历史评估中的裸字段名占位项视为缺失。"""
    if isinstance(value, str) and value.strip().casefold() in ASSESSMENT_FIELD_NAMES:
        return None
    return value


def assessment_text_items(value) -> list[str]:
    """过滤旧评估中的裸字段名占位项，保留正常文字。"""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item.strip() and assessment_text_value(item) is not None]


def disputed_question_ids(records) -> set:
    """任一回答版本提出质疑时，整题的自动反馈暂不作为结论。"""
    return {
        row["data"].get("question_id")
        for row in records
        if row["data"].get("question_id")
        and (
            (row["kind"] == "answer" and row["data"].get("question_disputed") is True)
            or (row["kind"] == "event" and row["data"].get("action") == "dispute_question")
        )
    }


def superseded_assessment_job_ids(records) -> set:
    """题目存疑后，关联评估继续结算但不再阻塞新的练习。"""
    disputed = disputed_question_ids(records)
    answers = {row["id"] for row in records if row["kind"] == "answer" and row["data"].get("question_id") in disputed}
    return {
        row["data"].get("job_id")
        for row in records
        if row["kind"] == "action"
        and row["data"].get("action") == "assess"
        and (row["data"].get("input") or {}).get("target_id") in answers
        and row["data"].get("job_id")
    }


def latest_undisputed_answers(records) -> list[dict]:
    """按问题取最后一次回答；无题目关联的旧回答仍分别保留。"""
    disputed = disputed_question_ids(records)
    latest = {}
    for index, record in enumerate(records):
        if record["kind"] != "answer":
            continue
        question = record["data"].get("question_id")
        if question not in disputed:
            latest[question or index] = record
    return list(latest.values())


def resolved_question_ids(records) -> set:
    """返回已处理（已回答或已跳过）的问题 id 集合。

    计划推进、会话状态与后续动作共用这一判据，避免各处只认 answer
    而让跳过后的页面留在「等待回答」的假状态。
    """
    # 脏记录缺 question_id 时返回 None；不把它当成一个可匹配的问题 id，
    # 避免未来新增消费者把 None 误当成已处理的问题。
    return {row["data"].get("question_id") for row in records if row["kind"] in RESOLVED_QUESTION_KINDS and row["data"].get("question_id")}


def interview_state(records) -> str:
    """从已落库记录推导面试会话状态，不单独存表，刷新后由同一推导恢复。

    最新问题被跳过时返回 ``skipped``：未作答不是回答，也不伪装成能力观察。
    """
    questions = [row for row in records if row["kind"] == "question"]
    if not questions:
        return "idle"
    latest = questions[-1]["id"]
    handled = [row for row in records if row["kind"] in RESOLVED_QUESTION_KINDS and row["data"].get("question_id") == latest]
    if not handled:
        return "awaiting_answer"
    record = handled[-1]
    if record["kind"] == "skip":
        return "skipped"
    reviewed = any(row["kind"] == "assessment" and row["data"].get("target_id") == record["id"] for row in records)
    return "reviewed" if reviewed else "answered"


def resolve_role(role_id: str | None, role_text: str | None) -> dict:
    """把建任务的岗位选择解析成要写入任务的字段。

    - 只给 ``role_id``：校验岗位存在且已开放，钉住当前目录版本；
    - 只给 ``role`` 文本：按旧契约写入，``role_id`` 与版本留空——不把旧文本
      静默映射成新岗位，旧任务与历史报告照原样读取；
    - 两者都给且互相矛盾：拒绝，避免同一请求出现两种岗位。

    岗位目录与状态判断都在服务端，前端隐藏不是权限边界。
    """
    if role_id:
        value = roles.profile(role_id)
        if value is None:
            raise InvalidInputError("岗位不存在", code=CODE_ROLE_UNKNOWN)
        if not roles.accepts_new_missions(role_id):
            raise StateConflictError("该岗位尚未开放，暂不能创建任务", code=CODE_ROLE_UNAVAILABLE)
        text = (role_text or "").strip()
        if text and text != value["title"]:
            raise InvalidInputError("岗位标识与岗位名称不一致", code=CODE_ROLE_CONFLICT)
        return {"role": value["title"], "role_id": role_id, "profile_revision": roles.PROFILE_REVISION}
    text = (role_text or "").strip()
    if not text:
        raise InvalidInputError("请选择岗位", code=CODE_ROLE_CONFLICT)
    if len(text) > 40:
        raise InvalidInputError("岗位名称过长", code=CODE_ROLE_CONFLICT)
    return {"role": text, "role_id": None, "profile_revision": None}


# JD 关联契约的版本：命中区间与状态语义变化时必须同时改这里。
JD_CONTRACT_VERSION = 1


def skill_terms(role_id: str | None = None, profile_revision: str | None = None) -> dict[str, tuple[str, tuple[str, ...]]] | None:
    """按任务身份解析词表映射；与 JD 提取、提及检测共用同一来源。

    有 ``role_id`` 时用岗位包词表，版本不可还原时返回 ``None``（调用方不得退回旧
    词表）；旧文本任务返回 ``SKILL_TERMS``。返回 ``{skill_id: (显示名, 别名元组)}``。
    """
    if role_id:
        vocabulary = roles.skill_vocabulary(role_id, profile_revision)
        if not vocabulary:
            return None
        return {item["skill_id"]: (item["name"], tuple(item["aliases"])) for item in vocabulary}
    return SKILL_TERMS


def match_skills_in_text(text: str, terms: dict[str, tuple[str, tuple[str, ...]]]) -> list[dict]:
    """按给定词表在任意原文里找命中；与 JD 提取共用同一匹配实现与「命中」定义。"""
    return _match_terms(text, "", terms)


def jd_skill_links(jd: str, role: str = "", *, role_id: str | None = None, profile_revision: str | None = None) -> dict:
    """JD 原文与技能词表的关联，只给命中区间，不下能力结论。

    三条规则：

    - 有 ``role_id`` 时用**岗位包自己的词表**匹配（工具调用、检索增强、Agent 评测
      等），这些才是该方向真正要考察的能力；旧文本任务没有岗位包，退回旧词表；
    - 岗位版本取不到词表时明确返回 ``vocabulary_unavailable``，不拿旧词表冒充；
    - ``conclusions`` 恒为空——原文命中不是能力认定。

    其余三态互斥：``no_text`` 表示没提供 JD（不能因此判定技能缺口）、
    ``no_match`` 表示有原文但没命中词表、``needs_confirmation`` 表示有命中待确认。
    """
    text = (jd or "").strip()
    terms = skill_terms(role_id, profile_revision)
    if terms is None:
        return {
            "contract_version": JD_CONTRACT_VERSION,
            "status": "vocabulary_unavailable",
            "vocabulary": "role_package",
            "role_id": role_id,
            "profile_revision": profile_revision,
            "skills": [],
            "conclusions": [],
            "reason": "岗位目录版本无法还原，不能按该岗位词表判断；不退回旧词表冒充。",
        }
    used = "role_package" if role_id else "legacy"
    if not text:
        return {
            "contract_version": JD_CONTRACT_VERSION,
            "status": "no_text",
            "vocabulary": used,
            "role_id": role_id,
            "profile_revision": profile_revision,
            "skills": [],
            "conclusions": [],
            "reason": "未提供 JD 原文，无法判断技能匹配；不推断缺口。",
        }
    hits = _match_terms(jd, role or "", terms)
    return {
        "contract_version": JD_CONTRACT_VERSION,
        "status": "needs_confirmation" if hits else "no_match",
        "vocabulary": used,
        "role_id": role_id,
        "profile_revision": profile_revision,
        "skills": hits,
        "conclusions": [],
        "reason": "命中只是原文提及，需用户确认后才作为准备方向；不构成能力结论。",
    }


# 词表只表达明确提及的技术；不从语言名称推断具体工程能力。
SKILL_TERMS = {
    "python": ("Python", ("python",)),
    "sql": ("SQL / 关系数据库", ("sql", "mysql", "postgresql", "postgres", "sqlite", "数据库")),
    "java": ("Java", ("java",)),
    "idempotency": ("幂等", ("幂等", "idempotency", "idempotent")),
}


def extract_jd_skills(jd: str, role: str = "") -> list[dict]:
    """抽取待确认候选；区间为 Unicode code point 的左闭右开偏移。"""
    return _match_terms(jd, role, SKILL_TERMS)


def _match_terms(jd: str, role: str, terms: dict[str, tuple[str, tuple[str, ...]]]) -> list[dict]:
    """按给定词表在 JD 与岗位文本里找命中，返回带原文区间的候选。

    ``terms`` 是 ``{skill_id: (显示名, 别名元组)}``；岗位包与旧词表都用这一个
    实现，避免两套匹配规则产生不一致的「命中」定义。
    """
    result = []
    for skill_id, (name, aliases) in terms.items():
        evidence = []
        for field, text in (("jd", jd), ("role", role)):
            for alias in aliases:
                pattern = re.escape(alias)
                if alias.isascii():
                    # 数字版本可紧贴技术名，完整 token 边界仍拒绝 JavaScript / Java11Script。
                    pattern = r"(?<![a-zA-Z0-9_])" + pattern + r"(?:[0-9]+(?:\.[0-9]+)*)?(?![a-zA-Z0-9_]|\.[0-9])"
                for match in re.finditer(pattern, text, re.IGNORECASE):
                    evidence.append({"field": field, "quote": match.group(), "start": match.start(), "end": match.end()})
        if evidence:
            result.append({"skill_id": skill_id, "name": name, "status": "needs_confirmation", "evidence": evidence})
    return result


# 隔离执行器报告的终态：只有 completed 代表测试真的跑完，其余都是未评价。
EXECUTION_COMPLETED = "completed"
EXECUTION_NOT_EVALUATED = frozenset({"invalid_source", "timeout", "error", "invalid_output"})


def attempt_outcome(task: dict, execution: dict) -> dict:
    """把隔离执行结果合并进题族契约，产出可入库的作答事实。

    只有 ``execution == "completed"`` 才可能构成能力判断：源码不合格、超时、
    执行错误与输出污染都属于「没有测出成绩」，保留 ``passed=False`` 但不写
    ``incorrect``，避免把系统或格式问题算成答错。

    可执行题与选择题共用同一组字段名（family_id / split / skill /
    grade_version / hint_level / independent_retest / status / error_type），
    这样同一张 attempt 记录只有一种形状。
    """
    code = execution.get("execution")
    evaluated = code == EXECUTION_COMPLETED
    passed = evaluated and bool(execution.get("passed"))
    if not evaluated and code not in EXECUTION_NOT_EVALUATED:
        # 未知终态按「未评价」处理：宁可少给一个结论，也不构造能力失败。
        code = "error"
    outcome = {
        "passed": passed,
        "tests": list(execution.get("tests") or []),
        "feedback": execution.get("feedback", ""),
        "execution": code,
        "status": "not_evaluated" if not evaluated else ("correct" if passed else "incorrect"),
        "error_type": None if evaluated and passed else ("tests_failed" if evaluated else code or "unknown"),
        "family_id": task.get("family_id", ""),
        "split": task.get("split", ""),
        "skill": task.get("skill", ""),
        "phase": task.get("phase", ""),
        "grade_version": task.get("grade_version", ""),
        "hint_level": task.get("hint_level", 0),
        "independent_retest": bool(task.get("independent_retest")),
        "difficulty": task.get("difficulty", ""),
        "minutes": task.get("expected_minutes", 8),
        "scope": "固定题库在受限容器中的实际测试结果；不代表任意仓库执行安全或完整工程能力",
    }
    if task.get("sql_skills"):
        outcome["sql_skills"] = list(task["sql_skills"])
        if task.get("requires_issue"):
            outcome["retry_without_measurement"] = not evaluated and not outcome["tests"]
        observed = execution.get("sql_observations")
        outcome["sql_observations"] = {
            skill: observed[skill]
            for skill in task["sql_skills"]
            if evaluated and isinstance(observed, dict) and observed.get(skill) in ("matched", "mismatched", "unobserved")
        }
    if "output" in execution:
        # 执行失败时的截断输出是给用户排错的，不参与成绩判断。
        outcome["output"] = execution["output"]
    return outcome


def validate_command(action: str, payload: dict) -> None:
    """在查询、预算和副作用前拒绝非法载荷，不把 JSON 对象转换成用户正文。"""
    fields = {
        "pause": set(),
        "resume": set(),
        "archive": set(),
        "finish": set(),
        "interview": {"track", "claim_id", "comparison_ids"},
        "add_material": {"text"},
        "confirm_material": {"record_id", "text"},
        "delete_record": {"record_id"},
        "confirm_source": {"record_id"},
        "answer": {"question_id", "text", "question_disputed"},
        "reanswer": {"question_id", "text", "question_disputed"},
        "skip": {"question_id"},
        "dispute_question": {"question_id", "text"},
        "hint": {"task_id", "question_id"},
        "issue_challenge": {"task_id"},
        "submit": {"task_id", "source", "answer"},
        "repository": {"url", "claim_ids", "source_kind"},
        "assess": {"target_id"},
    }
    if action not in fields or not isinstance(payload, dict) or set(payload) - fields[action]:
        raise InvalidInputError("操作名称或字段无效", code="proofpilot.command.invalid")
    for field, value in payload.items():
        if field == "track":
            valid = value in {"project_deep_dive", "foundational", "reference_compare"} if isinstance(value, str) else False
        elif field == "source_kind":
            valid = isinstance(value, str) and value in {"user_project", "reference_project"}
        elif field == "comparison_ids":
            valid = (
                isinstance(value, list)
                and len(value) == 2
                and all(isinstance(item, str) and 0 < len(item) <= 64 for item in value)
                and value[0] != value[1]
            )
        elif field == "answer":
            valid = type(value) is int
        elif field == "question_disputed":
            valid = type(value) is bool
        elif field == "claim_ids":
            valid = (
                isinstance(value, list) and 0 < len(value) <= 100 and all(isinstance(item, str) and 0 < len(item) <= 64 for item in value)
            )
        else:
            valid = isinstance(value, str)
            if valid and field.endswith("_id"):
                valid = 0 < len(value) <= 64
        if not valid:
            raise InvalidInputError(f"{field} 的格式无效", code="proofpilot.command.invalid")
    required = {
        "add_material": {"text"},
        "confirm_material": {"record_id", "text"},
        "delete_record": {"record_id"},
        "confirm_source": {"record_id"},
        "answer": {"question_id", "text"},
        "reanswer": {"question_id", "text"},
        "dispute_question": {"question_id", "text"},

        "issue_challenge": {"task_id"},
        "submit": {"task_id"},
        "repository": {"url", "claim_ids"},
        "assess": {"target_id"},
    }
    if required.get(action, set()) - set(payload):
        raise InvalidInputError("操作缺少必需字段", code="proofpilot.command.invalid")
    if action == "interview" and ("comparison_ids" in payload or "claim_id" in payload):
        if payload.get("track") != "reference_compare" or not {"claim_id", "comparison_ids"} <= payload.keys():
            raise InvalidInputError("请选择同一主张的两段源码进行对照", code="proofpilot.command.invalid")
    if action == "hint" and len(payload) != 1:
        raise InvalidInputError("请选择一个问题或练习请求提示", code="proofpilot.command.invalid")


def validate_result(kind: str, value: dict, *, allowed_ids: set[str] | None = None) -> dict:
    """只有类型明确、引用在授权快照内的外部结果可以发布。"""
    if kind not in {"question", "assessment", "attempt", "repository"} or not isinstance(value, dict):
        raise ValueError("业务结果类型无效")
    if kind == "assessment":
        value = dict(value)
        for field in ("summary", "uncertainty"):
            item = value.get(field)
            if not isinstance(item, str) or not item.strip():
                raise ValueError("评估反馈正文无效")
            if assessment_text_value(item) is None:
                raise ValueError("评估结果包含字段名占位项")
        next_step = value.get("next_step")
        if not isinstance(next_step, str) or (next_step != "" and not next_step.strip()):
            raise ValueError("评估反馈正文无效")
        if next_step and assessment_text_value(next_step) is None:
            raise ValueError("评估结果包含字段名占位项")
        for field in ("strengths", "gaps"):
            items = value.get(field)
            if not isinstance(items, list) or any(not isinstance(item, str) for item in items):
                raise ValueError("评估反馈列表格式无效")
            value[field] = assessment_text_items(items)
    if kind in {"question", "assessment"}:
        text_field = "question" if kind == "question" else "summary"
        text = value.get(text_field)
        citations = value.get("evidence_ids")
        if not isinstance(text, str) or not text.strip() or len(text) > 10000:
            raise ValueError("业务结果正文无效")
        if (
            not isinstance(citations, list)
            or not 1 <= len(citations) <= 8
            or any(not isinstance(item, str) or not item for item in citations)
        ):
            raise ValueError("业务结果引用格式无效")
        if allowed_ids is not None and not set(citations).issubset(allowed_ids):
            raise ValueError("业务结果引用超出授权证据快照")
        if kind == "assessment" and (
            not isinstance(value.get("verdict"), str) or value["verdict"] not in {"supported", "contradicted", "insufficient"}
        ):
            raise ValueError("评估结论类型无效")
        return value
    elif kind == "attempt":
        if type(value.get("passed")) is not bool:
            raise ValueError("作答结果必须明确通过或未通过")
        if "tests" in value and not isinstance(value["tests"], list):
            raise ValueError("测试结果格式无效")
        if "status" in value and value["status"] not in {"correct", "incorrect", "not_evaluated"}:
            raise ValueError("作答状态类型无效")
        if value.get("status") == "not_evaluated" and value.get("passed"):
            raise ValueError("未评价的作答不能记为通过")
        return value
    else:
        if not isinstance(value.get("commit"), str) or not value["commit"] or not isinstance(value.get("evidence"), list):
            raise ValueError("仓库结果缺少固定版本或证据列表")
        for item in value["evidence"]:
            if not isinstance(item, dict) or not all(isinstance(item.get(key), str) for key in ("path", "excerpt")):
                raise ValueError("仓库证据片段格式无效")
        return value
