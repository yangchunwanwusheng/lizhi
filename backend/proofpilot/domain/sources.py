"""内容来源契约：来源分类、用途、审核状态与 revision。

来源是**事实登记**，不是能力判断。四类来源的准入强度不同：自己的项目材料可以
支撑主张，面经只能当提问素材，参考项目只能当对照。因此每条来源都要显式记录
``source_kind``（哪一类）、``purpose``（拿来做什么）、``review_status``（审核到
哪一步）和 ``revision``（内容版本）。

三条硬规则：

- 只有 ``reviewed`` 的来源能进入普通 catalog；未审核、已驳回的一律不进。
- 只有 ``reviewed`` 且用途为 ``claim_evidence`` 的来源能支撑能力结论；
  背景材料与面试题面不构成证据。
- 旧记录没有这些字段：读成 ``legacy``，**不冒充已审核**，但也**不追溯否定**
  已经发生的历史证据——历史报告照原样读，只是明确标注未审核。

审核状态与准入判断都在服务端。前端隐藏不是权限边界。
"""

# 四类来源：知识、面经、用户项目、参考项目。
IMPLEMENTATION_SUFFIXES = (".py", ".java", ".sql")

SOURCE_KINDS = {
    "knowledge": "通用知识与资料",
    "interview": "面经与他人经验",
    "user_project": "用户自己的项目材料",
    "reference_project": "参考仓库与公开实现",
}

# 用途决定这条来源能做什么：背景不能当证据，题面不能当实现证据。
SOURCE_PURPOSES = {
    "background": "背景参考，不支撑任何能力结论",
    "claim_evidence": "支撑用户主张的证据",
    "question_prompt": "只用于生成提问，不作为证据",
}

# draft 待审核、reviewed 已审核、rejected 已驳回；legacy 仅供旧记录读取。
REVIEW_STATES = ("draft", "reviewed", "rejected")
LEGACY_STATE = "legacy"

SOURCE_CONTRACT_VERSION = 1

# 只有这一种用途可以支撑能力结论。
EVIDENCE_PURPOSE = "claim_evidence"


def normalise(kind: str, purpose: str, *, revision: int = 1, review_status: str = "draft", **extra) -> dict:
    """构造写入来源记录的契约字段；枚举外的值直接拒绝，不做兜底猜测。"""
    if kind not in SOURCE_KINDS:
        raise ValueError(f"未知来源类型：{kind}")
    if purpose not in SOURCE_PURPOSES:
        raise ValueError(f"未知来源用途：{purpose}")
    if review_status not in REVIEW_STATES:
        raise ValueError(f"未知审核状态：{review_status}")
    if type(revision) is not int or revision < 1:
        raise ValueError("来源版本必须是正整数")
    return {
        "contract_version": SOURCE_CONTRACT_VERSION,
        "source_kind": kind,
        "purpose": purpose,
        "review_status": review_status,
        "revision": revision,
        **extra,
    }


def review_state(data: dict) -> str:
    """读取审核状态；旧记录缺字段时是 legacy，不是 reviewed。"""
    value = (data or {}).get("review_status")
    return value if value in REVIEW_STATES else LEGACY_STATE


def source_kind(data: dict) -> str | None:
    """读取来源类型；旧记录返回 None，由调用方按未知处理。"""
    value = (data or {}).get("source_kind")
    return value if value in SOURCE_KINDS else None


def purpose(data: dict) -> str | None:
    """读取用途；旧记录返回 None。"""
    value = (data or {}).get("purpose")
    return value if value in SOURCE_PURPOSES else None


def revision(data: dict) -> int:
    """读取内容版本；旧记录按 0 处理，表示「契约之前写入」。"""
    value = (data or {}).get("revision")
    return value if type(value) is int and value >= 1 else 0


def admitted_to_catalog(data: dict) -> bool:
    """能否进入普通 catalog：必须已审核，且类型与用途都登记过。

    旧记录一律不进：它们没有经过本契约的审核流程，不能因为「以前就在库里」
    就当作已审核内容对外展示。
    """
    return review_state(data) == "reviewed" and source_kind(data) is not None and purpose(data) is not None


def supports_evidence(data: dict) -> bool:
    """能否支撑能力结论：已审核 + 用途是 claim_evidence。

    背景材料、题面、未审核与已驳回的来源都不能支撑结论；这条判断只约束
    **新产生的**证据引用，不追溯否定已经落库的历史证据。
    """
    return admitted_to_catalog(data) and purpose(data) == EVIDENCE_PURPOSE


def is_comparison_reference(data: dict) -> bool:
    """识别仅供对照的背景参考，保留历史项目证据的用途。"""
    return source_kind(data) == "reference_project" and purpose(data) == "background"


def public_source(data: dict) -> dict:
    """对外投影：给出分类、用途、审核状态、版本与可入目录结果，不含正文副本。"""
    return {
        "source_kind": source_kind(data),
        "purpose": purpose(data),
        "review_status": review_state(data),
        "revision": revision(data),
        "catalog_admitted": admitted_to_catalog(data),
        "supports_evidence": supports_evidence(data),
    }


def required_review(kind: str) -> str:
    """某类来源进入 catalog 前需要达到的审核状态。

    用户自己的材料与参考项目可以直接作为证据候选（仍需审核）；知识与面经只
    用于背景和提问，即使审核通过也不升级成证据。
    """
    if kind not in SOURCE_KINDS:
        raise ValueError(f"未知来源类型：{kind}")
    return "reviewed"
