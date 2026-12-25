"""Question validation references retain every distinct evidence source."""

from types import SimpleNamespace

from services.business_question_service import _validation_question_reference_groups


def _question(public_id: str, db_id: int):
    return SimpleNamespace(question_id=public_id, id=db_id)


def _item(question_id: str, evidence_path, *, coverage=0, answerability=0):
    return SimpleNamespace(
        question_id=question_id,
        evidence_path=evidence_path,
        coverage_score=coverage,
        answerability_score=answerability,
        ambiguity_notes="",
        validation_status="answerable",
    )


def test_same_target_keeps_multiple_authorized_evidence_sources_without_duplicate_rows():
    questions = {"q_1": _question("q_1", 41)}
    evidence_a = {
        "type": "attribute",
        "entity": "OrderItem",
        "attribute": "invoiceDate",
        "title": "订单明细发票日期",
        "source_id": "doc-a",
        "chunk_id": "chunk-1",
        "status": "supported",
    }
    evidence_b = {
        "type": "field_mapping",
        "entity": "OrderItem",
        "attribute": "invoiceDate",
        "title": "字段映射表",
        "source_id": "doc-b",
        "chunk_id": "chunk-7",
        "status": "supported",
    }
    groups = _validation_question_reference_groups(
        questions,
        [_item("q_1", [evidence_a, evidence_b, dict(evidence_a)], coverage=0.6, answerability=0.8)],
    )
    assert len(groups) == 1
    group = groups[0]
    assert group["target_type"] == "attribute"
    assert group["target_key"] == "OrderItem.invoiceDate"
    assert group["validation_status"] == "supported"
    assert group["confidence"] == 0.6
    assert group["evidence_refs"] == [evidence_a, evidence_b]
    assert group["evidence_types"] == ["attribute", "field_mapping"]


def test_distinct_targets_and_missing_status_remain_separate():
    questions = {"q_1": _question("q_1", 41)}
    missing = {
        "type": "缺失字段",
        "entity": "Customer",
        "attribute": "risk_level",
        "status": "missing",
        "reason": "当前本体和映射均未定义风险等级",
    }
    supported = {
        "type": "object",
        "entity": "Customer",
        "status": "supported",
    }
    groups = _validation_question_reference_groups(
        questions,
        [_item("q_1", [missing, supported], coverage=0.2, answerability=0.4)],
    )
    by_target = {(group["target_type"], group["target_key"]): group for group in groups}
    assert set(by_target) == {("attribute", "Customer.risk_level"), ("object", "Customer")}
    assert by_target[("attribute", "Customer.risk_level")]["validation_status"] == "missing"
    assert by_target[("attribute", "Customer.risk_level")]["missing_reason"] == "当前本体和映射均未定义风险等级"
    assert by_target[("object", "Customer")]["validation_status"] == "supported"