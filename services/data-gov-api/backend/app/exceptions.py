"""自定义异常定义"""
from typing import Any

from fastapi import HTTPException, status


class AppException(HTTPException):
    """应用异常基类"""

    def __init__(
        self,
        status_code: int,
        detail: Any,
        headers: dict = None
    ):
        super().__init__(status_code=status_code, detail=detail, headers=headers)


class NotFoundException(AppException):
    """资源不存在"""

    def __init__(self, resource: str, resource_id: int = None):
        detail = f"{resource} not found"
        if resource_id:
            detail = f"{resource} with id {resource_id} not found"
        super().__init__(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


class UnauthorizedException(AppException):
    """未授权"""

    def __init__(self, detail: str = "Not authenticated"):
        super().__init__(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


class ForbiddenException(AppException):
    """禁止访问"""

    def __init__(self, detail: str = "Not enough permissions"):
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


class BadRequestException(AppException):
    """请求错误"""

    def __init__(self, detail: str):
        super().__init__(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


class ConflictException(AppException):
    """资源冲突"""

    def __init__(self, detail: str):
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail=detail)


class ValidationException(AppException):
    """验证失败"""

    def __init__(self, detail: str):
        super().__init__(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


class InternalServerException(AppException):
    """服务器内部错误"""

    def __init__(self, detail: str = "Internal server error"):
        super().__init__(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail)


# 业务异常
class DataSourceConnectionError(AppException):
    """数据源连接失败"""

    def __init__(self, datasource_name: str, reason: str = None):
        detail = f"Failed to connect to data source: {datasource_name}"
        if reason:
            detail += f". Reason: {reason}"
        super().__init__(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail)


class OntologyValidationError(AppException):
    """本体验证失败"""

    def __init__(self, errors: list):
        detail = "Ontology validation failed"
        super().__init__(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"message": detail, "errors": errors}
        )


class LLMServiceError(AppException):
    """LLM 服务错误"""

    def __init__(self, detail: str = "LLM service error"):
        super().__init__(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail)


class M3ServiceError(AppException):
    """M3 服务错误"""

    def __init__(self, detail: str = "M3 service error"):
        super().__init__(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail)
