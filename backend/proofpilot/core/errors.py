"""领域异常契约与 HTTP 状态映射。"""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse


class DomainError(Exception):
    """保存业务消息及可选错误码，由 API 层统一转换为 HTTP 响应。"""

    http_status: int = 400

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class InvalidOperationError(DomainError):
    http_status = 400


class InvalidInputError(DomainError):
    http_status = 422


class PermissionDeniedError(DomainError):
    http_status = 403


class ResourceNotFoundError(DomainError):
    http_status = 404


class StateConflictError(DomainError):
    http_status = 409


class ContentTooLargeError(DomainError):
    http_status = 413


class OperationFailedError(DomainError):
    http_status = 500


class UpstreamError(DomainError):
    http_status = 502


class OperationTimeoutError(DomainError):
    http_status = 504


async def domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
    detail: dict[str, str] | str = {"message": exc.message, "code": exc.code} if exc.code else exc.message
    return JSONResponse(status_code=exc.http_status, content={"detail": detail, "message": exc.message, "code": exc.code})
