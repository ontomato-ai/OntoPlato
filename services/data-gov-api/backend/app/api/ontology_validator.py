"""
本体建模验证路由 - 12 条核心原则校验

遵循 PRD 中的软硬结合架构：
- 柔性节点（AI/LLM）：本体生成、语义理解
- 固化节点（纯代码）：12 条原则校验、格式验证
"""
from fastapi import APIRouter
from app.schemas import (
    OntologyValidationRequest,
    OntologyValidationResponse,
    BaseResponse)
from utils.validators.ontology_checker import ontology_checker
from app.log_config import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/ontology", tags=["本体建模（软硬结合）"])


@router.post("/validate", response_model=OntologyValidationResponse)
async def validate_ontology(request: OntologyValidationRequest) -> OntologyValidationResponse:
    """检查当前模型，不读取源数据，也不调用模型服务。

    十二项原则的名称、判断依据和是否计分由 GET /ontology/principles 返回。
    仅 P03、P04、P11 自动判定；其余九项为复核建议。结构错误单列。
    这里的结果不等同于关系来源认证、发布通过或可以同步。
    """
    report = ontology_checker.get_validation_report(request.ontology)

    return OntologyValidationResponse(
        is_valid=report["is_valid"],
        score=report["score"],
        quality_level=report["quality_level"],
        total_principles=report["total_principles"], scored_principles=report["scored_principles"],
        passed_principles=report["passed_principles"],
        failed_principles=report["failed_principles"],
        errors_by_level=report["errors_by_level"],
        errors=report["errors"],
        principles=report["principles"]
    )


@router.get("/principles", response_model=BaseResponse)
async def get_ontology_principles() -> BaseResponse:
    """获取 12 条核心建模原则定义"""
    return BaseResponse.ok(
        message="12 core ontology modeling principles",
        data={"principles": ontology_checker.PRINCIPLES}
    )
