"""求职任务与其独立事实记录。"""

from uuid import uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from proofpilot.core.datetime import utc_now
from proofpilot.core.db import Base as BusinessBase

# 契约版本：写入记录时使用的事实结构版本，供后续迁移与读取兼容判断使用。
PROOFPILOT_CONTRACT_VERSION = 1

MISSION_STATUSES = ("active", "paused", "completed", "archived")
MISSION_MODES = ("training", "practice")
MISSION_TRANSITIONS: dict[str, frozenset[str]] = {
    "active": frozenset({"paused", "completed", "archived"}),
    "paused": frozenset({"active", "completed", "archived"}),
    "completed": frozenset({"active", "archived"}),
    "archived": frozenset(),
}


def can_transition(current: str, target: str) -> bool:
    """按冻结迁移表判断状态切换；归档是终态。"""
    return target in MISSION_TRANSITIONS.get(current, frozenset())


# 面试会话状态由记录推导，不单独存表。answered/skipped/reviewed 是并列终态，
# 元组顺序只用于稳定展示，不代表状态推进方向。
INTERVIEW_STATES = ("idle", "awaiting_answer", "answered", "skipped", "reviewed")

# 预算分账：分钟、实测时长、token、费用、执行次数各自成账，不允许互相冒充。
BUDGET_ACCOUNTS = ("minutes", "elapsed_ms", "tokens", "cost_micros", "executions")
# 只有这四类账户有每日上限；实测时长只记录，不设限。
BUDGET_QUOTA_ACCOUNTS = frozenset({"minutes", "tokens", "cost_micros", "executions"})
BUDGET_STATES = ("reserved", "committed", "released")


RECORD_KINDS = frozenset(
    {
        "material",
        "material_parse_failure",
        "claim",
        "source",
        "evidence",
        "repository",
        "question",
        "answer",
        "skip",
        "hint",
        "attempt",
        "assessment",
        "cost",
        "action",
        "event",
        "notice",
        "studio_scan",
        "counterfactual_turn",
        "reference_eval",
    }
)


class Mission(BusinessBase):
    """拥有者隔离的准备任务，版本用于拒绝过时的页面操作。"""

    __tablename__ = "proofpilot_missions"
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(120), nullable=False)
    role = Column(String(40), nullable=False)
    # 岗位包标识与创建时钉住的目录版本；旧任务为 NULL，按旧文本读取，不做静默改名。
    role_id = Column(String(48), nullable=True, index=True)
    profile_revision = Column(String(32), nullable=True)
    jd = Column(Text, nullable=False, default="")
    interview_date = Column(String(10), nullable=False, default="")
    daily_minutes = Column(Integer, nullable=False, default=30)
    mode = Column(String(16), nullable=False, default="training")
    status = Column(String(16), nullable=False, default="active")
    version = Column(Integer, nullable=False, default=1)
    material_revision = Column(Integer, nullable=False, default=1)
    contract_version = Column(Integer, nullable=False, default=PROOFPILOT_CONTRACT_VERSION)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


class Record(BusinessBase):
    """材料、主张、来源与行为记录；同一请求不得重复产生事实。"""

    __tablename__ = "proofpilot_records"
    __table_args__ = (UniqueConstraint("mission_id", "request_id", name="uq_pp_record_request"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(32), nullable=False, index=True)
    request_id = Column(String(64), nullable=True)
    data = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class Receipt(BusinessBase):
    """不可复用的请求回执只保存哈希，删除材料不删除幂等事实。"""

    __tablename__ = "proofpilot_receipts"
    __table_args__ = (UniqueConstraint("mission_id", "request_id", name="uq_pp_receipt_request"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True)
    request_id = Column(String(64), nullable=False)
    fingerprint = Column(String(64), nullable=False)


class BudgetEntry(BusinessBase):
    """预算账本条目：一次预留、结算或释放，按账户分账且当天独立。

    金额随账户而异（分钟、毫秒、token、微元、次数），因此不允许跨账户相加；
    唯一键把同一请求的重复回调收敛到同一行，重复结算不会产生第二条消耗。
    """

    __tablename__ = "proofpilot_budget_entries"
    __table_args__ = (
        UniqueConstraint("mission_id", "idempotency_key", name="uq_pp_budget_key"),
        CheckConstraint("amount >= 0", name="ck_pp_budget_amount_non_negative"),
        Index("ix_pp_budget_mission_day_account", "mission_id", "day", "account"),
    )
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    mission_id = Column(String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False)
    day = Column(Date, nullable=False)
    account = Column(String(16), nullable=False)
    amount = Column(Integer, nullable=False, default=0)
    state = Column(String(12), nullable=False, default="reserved")
    idempotency_key = Column(String(96), nullable=False)
    detail = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)
