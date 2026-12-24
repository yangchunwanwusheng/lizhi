"""平台 API 与受控后台执行失败的结构化分类，沿 jobs 失败路径向用户呈现可读原因。"""

from proofpilot.domain.errors import (
    CODE_ACTION_FAILED,
    CODE_REPOSITORY_NOT_FOUND,
    CODE_REPOSITORY_RATE_LIMITED,
    CODE_REPOSITORY_UNAVAILABLE,
    CONTROLLED_JOB_ERROR_CODES,
    encode_controlled_job_error,
    parse_controlled_job_error_text,
)


class PlatformError(ValueError):
    """平台读取或受控执行失败的基类；消息直接面向用户，不包含内部细节。"""

    code: str = CODE_REPOSITORY_UNAVAILABLE

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code

    def to_controlled_job_error(self) -> str | None:
        """提供给后台作业执行器的无耦合编码入口，保证 worker 无需反向依赖适配器。"""
        return format_controlled_job_error(self)


class RateLimitedError(PlatformError):
    """平台限流：携带建议等待秒数，不静默重试，避免伪装为扫描完成。"""

    code = CODE_REPOSITORY_RATE_LIMITED
    detour = True  # 换一条不走接口的路还能读到

    def __init__(self, platform: str, retry_after: int | None):
        self.retry_after = retry_after
        hint = f"建议约 {retry_after} 秒后重试" if retry_after else "请稍后重试"
        super().__init__(f"{platform}接口已限流，{hint}；本次未保存任何证据")


class PlatformUnavailableError(PlatformError):
    """平台不可用或返回非预期内容：明确失败，不产出半截证据。detour为真表示换一条不走接口的路还可能读到。"""

    code = CODE_REPOSITORY_UNAVAILABLE

    def __init__(self, message: str, *, detour: bool = False) -> None:
        super().__init__(message)
        self.detour = detour


class RepositoryNotFoundError(PlatformError):
    """仓库在平台上不存在或无权匿名读取。"""

    code = CODE_REPOSITORY_NOT_FOUND


class ActionFailureError(PlatformError):
    """模型服务或隔离执行器的面向用户受控失败，保留稳定错误码且不外泄内部细节。"""

    code = CODE_ACTION_FAILED


def format_controlled_job_error(error: object) -> str | None:
    """将受控异常格式化为可安全落库与投影的单行编码文案。"""
    if not isinstance(error, PlatformError):
        return None
    code = getattr(error, "code", None)
    if code not in CONTROLLED_JOB_ERROR_CODES:
        return None
    text = " ".join(str(error).split())
    if not text:
        return None
    if not isinstance(error, ActionFailureError) and "原有记录仍保留" not in text:
        text = f"{text.rstrip('。')}。原有记录仍保留，可稍后重试。"
    return encode_controlled_job_error(code, text)


def parse_controlled_job_error(error: object) -> tuple[str, str] | None:
    """从受控异常实例或编码字符串提取 ``(code, text)``；非受控异常返回 ``None``。"""
    formatted = format_controlled_job_error(error)
    if formatted is not None:
        return parse_controlled_job_error_text(formatted)
    if isinstance(error, str):
        return parse_controlled_job_error_text(error)
    return None
