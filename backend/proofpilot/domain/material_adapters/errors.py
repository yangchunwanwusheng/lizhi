"""材料解析的结构化失败；用户消息与机器可判定的原因分开。"""


class MaterialParseError(ValueError):
    """解析被拒绝的原因；retryable 表示用户修改文件后重试是否可能成功。"""

    def __init__(self, code: str, message: str, *, retryable: bool, detail: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.detail = detail

    def as_dict(self) -> dict:
        """跨进程传递可判定字段；detail 只用于测试与日志定位，不进用户消息。"""
        return {"code": self.code, "message": self.message, "retryable": self.retryable, "detail": self.detail}

    @classmethod
    def from_dict(cls, value: dict) -> "MaterialParseError":
        """从子进程输出重建异常，字段缺失时按不可重试的解析失败处理。"""
        return cls(
            str(value.get("code") or "parse_failed"),
            str(value.get("message") or "材料解析失败，请确认文件未损坏后重试"),
            retryable=bool(value.get("retryable")),
            detail=str(value.get("detail") or ""),
        )
