"""Operation-scoped feedback. A release gate and a user's editing decision are not interchangeable."""

from __future__ import annotations

from hashlib import sha256
import hmac
import os
import time


def scope_feedback(impact):
    affected = [
        i for i in impact["new_dependencies"] if i.get("severity") == "blocking"
    ]
    return {
        "operation": "change_modeling_scope",
        "disposition": "needs_decision" if affected else "ready",
        "decision_code": "exclude_active_sources" if affected else None,
        "affected_count": len(affected),
        "affected_refs": affected,
        "message": f"本次调整会使 {len(affected)} 处正在使用的来源引用不再参与建模。不会删除映射。"
        if affected
        else "本次调整没有新增阻断性来源引用。",
        "choices": ["keep_source", "review_references", "apply_with_pending"]
        if affected
        else [],
    }


class DecisionSigningUnavailable(ValueError):
    pass


def _signing_key():
    from app.config import settings

    for value in (
        os.getenv("ONTOLOGY_MODELING_DECISION_HMAC_KEY"),
        os.getenv("ONTOLOGY_SAMPLE_EVIDENCE_HMAC_KEY"),
        settings.SECRET_KEY,
    ):
        if (
            value
            and len(value) >= 32
            and not value.lower().startswith(
                ("change_me", "change-me", "your-secret-key")
            )
        ):
            return value.encode()
    raise DecisionSigningUnavailable(
        "无法验证本次决定，请管理员配置建模决定签名密钥；本次未应用。"
    )


# Short-lived preview challenge (not an approval). Scope CAS makes a successful write single-use.
def decision_ref(project_id, actor_id, impact_hash, *, now=None):
    until = int(time.time() if now is None else now) + 900
    if not actor_id or not impact_hash:
        raise ValueError("缺少用户或影响预览")
    body = (
        f"ontology.modeling.decision.v1:{project_id}:{actor_id}:{impact_hash}:{until}"
    )
    return f"{until}." + hmac.new(_signing_key(), body.encode(), sha256).hexdigest()


def valid_decision_ref(ref, project_id, actor_id, impact_hash, *, now=None):
    if not actor_id or not ref or not impact_hash:
        return False
    try:
        expiry = int(ref.split(".", 1)[0])
        ts = int(time.time() if now is None else now)
        if not ts <= expiry <= ts + 900:
            return False
        expected = decision_ref(project_id, actor_id, impact_hash, now=expiry - 900)
        return hmac.compare_digest(ref.encode(), expected.encode())
    except (TypeError, ValueError, AttributeError):
        return False


async def lock_modeling_write(db, project_id, ontology_id=None):
    from sqlalchemy import select
    from app.models import Project, OntologyModel

    await db.execute(
        select(Project.id).where(Project.id == project_id).with_for_update()
    )
    if ontology_id:
        await db.execute(
            select(OntologyModel.id)
            .where(
                OntologyModel.id == ontology_id, OntologyModel.project_id == project_id
            )
            .with_for_update()
        )
