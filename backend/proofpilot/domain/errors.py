"""ProofPilot 对外稳定业务错误码。"""

# 稳定业务错误码：进入 HTTP 响应 detail.code，供前端与其他域按语义分支，不依赖文案。
CODE_MISSION_NOT_FOUND = "proofpilot.mission.not_found"
CODE_JOB_NOT_FOUND = "proofpilot.job.not_found"
CODE_JOB_CANCELLED = "proofpilot.job.cancelled"
CODE_COMMAND_CONFLICT = "proofpilot.command.idempotency_conflict"
CODE_MISSION_NOT_ACTIVE = "proofpilot.mission.not_active"
CODE_MISSION_BUSY = "proofpilot.mission.busy"
CODE_INVALID_TRANSITION = "proofpilot.mission.invalid_transition"
CODE_ANSWER_CONFLICT = "proofpilot.question.already_answered"
CODE_CHALLENGE_ALREADY_SEEN = "proofpilot.challenge.already_seen"
# 来源/材料按「任务 + 用户」双重归属读取；跨任务与跨用户共用这一个错误码，
# 不区分「不存在」和「不属于你」，避免泄露他人记录是否存在。
CODE_SOURCE_NOT_FOUND = "proofpilot.source.not_found"
# 来源状态的非法流转（确认已驳回的来源、把非来源记录当来源确认）。
CODE_SOURCE_REVIEW_CONFLICT = "proofpilot.source.review_conflict"

# 受控后台作业失败码：经后台作业投影与任务 notice 向用户暴露脱敏可诊断原因，
# 不得泄露模型供应商响应正文、URL、凭据或内部栈信息。
CODE_MODEL_UNAVAILABLE = "proofpilot.model.unavailable"
CODE_MODEL_TIMEOUT = "proofpilot.model.timeout"
CODE_MODEL_BUSY = "proofpilot.model.busy"
CODE_MODEL_INVALID_RESULT = "proofpilot.model.invalid_result"
CODE_SANDBOX_UNAVAILABLE = "proofpilot.sandbox.unavailable"
CODE_REPOSITORY_RATE_LIMITED = "proofpilot.repository.rate_limited"
CODE_REPOSITORY_NOT_FOUND = "proofpilot.repository.not_found"
CODE_REPOSITORY_UNAVAILABLE = "proofpilot.repository.unavailable"
CODE_ACTION_FAILED = "proofpilot.action.failed"

CONTROLLED_JOB_ERROR_CODES = frozenset(
    {
        CODE_MODEL_UNAVAILABLE,
        CODE_MODEL_TIMEOUT,
        CODE_MODEL_BUSY,
        CODE_MODEL_INVALID_RESULT,
        CODE_SANDBOX_UNAVAILABLE,
        CODE_REPOSITORY_RATE_LIMITED,
        CODE_REPOSITORY_NOT_FOUND,
        CODE_REPOSITORY_UNAVAILABLE,
        CODE_ACTION_FAILED,
    }
)


def encode_controlled_job_error(code: str, message: str) -> str:
    """将白名单受控错误码与单行脱敏消息编码为可落库文本。"""
    if code not in CONTROLLED_JOB_ERROR_CODES:
        raise ValueError(f"未注册的受控作业错误码：{code}")
    cleaned = " ".join(str(message).split())
    if not cleaned:
        raise ValueError("受控作业失败文案不能为空")
    return f"[{code}] {cleaned}"


def parse_controlled_job_error_text(raw: str | None) -> tuple[str, str] | None:
    """只解析带白名单错误码前缀的受控单行文案，未知异常或内部信息一律拒绝。"""
    if not isinstance(raw, str) or not raw.startswith("["):
        return None
    closing = raw.find("]")
    if closing <= 1:
        return None
    code = raw[1:closing]
    if code not in CONTROLLED_JOB_ERROR_CODES:
        return None
    message = raw[closing + 1 :].strip()
    if not message or any(ch in message for ch in ("\r", "\n", "\x00")):
        return None
    return code, message


# 会改变任务状态的动作：合法性只由迁移表决定。
STATUS_ACTIONS = frozenset({"pause", "resume", "archive", "finish"})
