"""冻结的岗位包：role_id、能力状态与技能词表。

岗位描述工作方向，不是编程语言。语言偏好单列在 ``languages``，同一岗位下
可以换技术栈，不必再造一个新岗位。

目录随代码发布，用 ``PROFILE_REVISION`` 标注版本；任务在创建时把 revision
钉住，之后目录演进不改变已建任务的含义，也不会把旧任务字符串静默改写成新岗位。
"""

from copy import deepcopy

from proofpilot.domain.agent_challenges import AGENT_ALL_ENGINEERING_FAMILIES
from proofpilot.domain.agent_content import AGENT_E07_FAMILIES
from proofpilot.domain.challenges import TASKS
from proofpilot.domain.engineering_challenges import FAMILY

# 岗位包的版本号；内容有实质变化（增删岗位/技能/关联题族）时必须同时改这里。
PROFILE_REVISION = "2026-11-24.1"

# 历史目录快照：按 revision 保存已发布过的岗位包，供旧任务按自己的版本读取。
# 改版时必须把旧版整份搬进来——只改 PROFILE_REVISION 而不留快照，会让旧任务
# 读到新内容却标着旧版本号。

# 能力状态：planned 仅登记、preview 可用但未完成验收、available 可正式开放。
CAPABILITY_STATES = ("planned", "preview", "available")

PROFILE_HISTORY: dict[str, dict[str, dict]] = {
    "2026-11-04.1": {
        "agent-app-dev": {
            "title": "Agent 应用开发",
            "status": "preview",
            "summary": "用模型、工具与检索搭出可评测的应用闭环。",
            "languages": ["python"],
            # 关联题族：写在这里的标识必须真的存在于题库，否则岗位不开放。
            # 目前还没有 Agent 专属题族，所以只能 preview——这正是「内容就绪才能
            # available」的机制在起作用，不是漏配。
            "families": [],
            "skills": [
                {
                    "skill_id": "tool-calling",
                    "name": "工具调用与函数编排",
                    "aliases": ["tool calling", "function calling", "工具调用"],
                },
                {
                    "skill_id": "retrieval",
                    "name": "检索增强与知识接入",
                    "aliases": ["rag", "检索增强", "向量检索"],
                },
                {
                    "skill_id": "agent-evaluation",
                    "name": "Agent 评测与回归",
                    "aliases": ["评测", "eval", "回归集"],
                },
                {
                    "skill_id": "context-management",
                    "name": "提示与上下文管理",
                    "aliases": ["prompt", "上下文", "会话状态"],
                },
            ],
        },
        "ai-infra": {
            "title": "AI Infra",
            "status": "planned",
            "summary": "推理服务与训练基础设施；本轮仅作研究候选，不开放建任务。",
            "languages": [],
            "families": [],
            "skills": [
                {"skill_id": "serving", "name": "推理服务与吞吐", "aliases": ["推理服务", "serving", "吞吐"]},
            ],
        },
    }
}

_SNAPSHOT_2026_11_07_1 = deepcopy(PROFILE_HISTORY["2026-11-04.1"])
_SNAPSHOT_2026_11_07_1["agent-app-dev"]["skills"].extend(
    [
        {"skill_id": "programming-api", "name": "编程与 API 工程", "aliases": ["API 开发", "API 设计", "服务端开发", "API design"]},
        {"skill_id": "llm-structured-output", "name": "LLM 与结构化输出", "aliases": ["结构化输出", "JSON Schema", "structured output"]},
        {"skill_id": "permissions-recovery", "name": "权限、隔离与恢复", "aliases": ["权限隔离", "访问控制", "故障恢复", "access control"]},
        {
            "skill_id": "cost-observability",
            "name": "成本与可观测性",
            "aliases": ["token 成本", "可观测性", "链路追踪", "observability"],
        },
    ]
)
PROFILE_HISTORY["2026-11-07.1"] = _SNAPSHOT_2026_11_07_1

# 2026-11-19.1 关联 E07 首批两组可运行 Agent 题族，完整归档供历史任务按版本读取。
_SNAPSHOT_2026_11_19_1 = deepcopy(PROFILE_HISTORY["2026-11-07.1"])
_SNAPSHOT_2026_11_19_1["agent-app-dev"]["families"] = list(AGENT_E07_FAMILIES)
PROFILE_HISTORY["2026-11-19.1"] = _SNAPSHOT_2026_11_19_1

# 2026-11-19.2 关联 E07+E03 全部四类可运行 Agent 工程题族；因 C06 引用来源仍处 draft
# 且 D06 候选 Python 执行器未验收，岗位保持 preview，不提前宣称正式开放。
ROLE_PROFILES = deepcopy(PROFILE_HISTORY["2026-11-19.1"])
ROLE_PROFILES["agent-app-dev"]["families"] = list(AGENT_ALL_ENGINEERING_FAMILIES)
PROFILE_HISTORY["2026-11-19.2"] = deepcopy(ROLE_PROFILES)
ROLE_PROFILES["agent-app-dev"]["families"].append(FAMILY)


def profile(role_id: str) -> dict | None:
    """返回当前目录里岗位包的副本；未知岗位返回 None，由调用方决定如何拒绝。"""
    value = ROLE_PROFILES.get(role_id)
    return deepcopy(value) if value is not None else None


def profile_at(role_id: str, revision: str | None) -> dict | None:
    """按任务钉住的 revision 读取岗位包，取不到就返回 None。

    ``revision`` 为空时按当前版本读（兼容只写了 role_id 的记录）。历史版本必须
    在 ``PROFILE_HISTORY`` 里有整份快照；查不到时返回 None，让投影明确降级，
    而不是把当前内容重新贴上旧版本号。
    """
    if not revision or revision == PROFILE_REVISION:
        return profile(role_id)
    snapshot = PROFILE_HISTORY.get(revision)
    if snapshot is None:
        return None
    value = snapshot.get(role_id)
    return deepcopy(value) if value is not None else None


def task_families(role_id: str | None, revision: str | None) -> set[str]:
    """读取任务保存的岗位快照所声明的题族。"""
    value = profile_at(role_id, revision) if role_id else None
    return set((value or {}).get("families") or [])


def task_in_scope(task: dict, role_id: str | None, families: set[str], revision: str | None = None) -> bool:
    """未声明题族时沿用通用题，否则遵守快照与题目岗位约束。"""
    if task.get("introduced_revision") and revision and revision < task["introduced_revision"]:
        return False
    task_roles = task.get("role_ids") or []
    if families:
        return task["family_id"] in families and (not task_roles or role_id in task_roles)
    return not task_roles


def known_in_any_version(role_id: str) -> bool:
    """岗位是否在当前目录或任一历史快照中出现过，用于区分「已移除」与「无法还原」。"""
    if role_id in ROLE_PROFILES:
        return True
    return any(role_id in snapshot for snapshot in PROFILE_HISTORY.values())


def capability_state(role_id: str) -> str | None:
    """岗位当前的能力状态；未知岗位返回 None。"""
    value = ROLE_PROFILES.get(role_id)
    return value["status"] if value is not None else None


def known_families() -> set[str]:
    """题库里真实存在的题族标识，用来校验岗位声明的内容依赖。"""
    return {task["family_id"] for task in TASKS.values()}


def content_ready(role_id: str) -> bool:
    """岗位关联内容是否就绪。

    - 声明的题族必须全部存在于题库，写错一个就判定未就绪；
    - ``available`` 还要求至少关联一个题族——没有可评测内容就不能算正式开放；
    - ``preview`` 允许暂时没有专属题族，这是它区别于 ``available`` 的地方。
    """
    value = ROLE_PROFILES.get(role_id)
    if value is None:
        return False
    families = value.get("families") or []
    known = known_families()
    if any(family not in known for family in families):
        return False
    if value["status"] == "available":
        return bool(families)
    return True


def accepts_new_missions(role_id: str) -> bool:
    """只有 preview 与 available 能新建任务，且关联内容必须就绪。"""
    return capability_state(role_id) in {"preview", "available"} and content_ready(role_id)


def public_catalog() -> dict:
    """为创建入口提供当前目录；已有任务仍按其保存的版本读取。"""
    return {"revision": PROFILE_REVISION, "roles": catalog()}


def public_profile(role_id: str) -> dict | None:
    """对外投影：暴露技能标识与名称，不暴露匹配别名。"""
    value = profile(role_id)
    if value is None:
        return None
    return {
        "role_id": role_id,
        "profile_revision": PROFILE_REVISION,
        "title": value["title"],
        "status": value["status"],
        "content_ready": content_ready(role_id),
        "summary": value["summary"],
        "languages": list(value["languages"]),
        "families": list(value.get("families") or []),
        "skills": [{"skill_id": item["skill_id"], "name": item["name"]} for item in value["skills"]],
    }


def public_profile_at(role_id: str, revision: str | None) -> dict | None:
    """按任务钉住的版本给出岗位投影；语义与 ``public_profile`` 一致，只是取自历史快照。"""
    value = profile_at(role_id, revision)
    if value is None:
        return None
    return {
        "role_id": role_id,
        "profile_revision": revision or PROFILE_REVISION,
        "title": value["title"],
        "status": value["status"],
        "content_ready": all(family in known_families() for family in (value.get("families") or [])),
        "summary": value["summary"],
        "languages": list(value["languages"]),
        "families": list(value.get("families") or []),
        "skills": [{"skill_id": item["skill_id"], "name": item["name"]} for item in value["skills"]],
    }


def skill_vocabulary(role_id: str, revision: str | None = None) -> list[dict]:
    """岗位包自带的匹配词表：skill_id、显示名与别名。

    这是 JD 关联的输入，和 ``contracts.SKILL_TERMS`` 的旧词表分开：岗位包的技能
    才代表这个方向真正要考察的能力。版本取不到时返回空表，由调用方决定降级。
    """
    value = profile_at(role_id, revision)
    if value is None:
        return []
    return [{"skill_id": item["skill_id"], "name": item["name"], "aliases": list(item.get("aliases") or [])} for item in value["skills"]]


def catalog() -> list[dict]:
    """可对外展示的岗位目录，含 planned，便于排队岗位说明「尚未开放」。"""
    return [public_profile(role_id) for role_id in ROLE_PROFILES]
