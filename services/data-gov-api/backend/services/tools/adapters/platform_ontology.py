"""Tool adapter: pull the platform domain ontology into the current project."""

from __future__ import annotations

from services.platform_ontology.client import PlatformOntologyError
from services.platform_ontology.pull import pull_platform_ontology


async def adapter_pull_platform_ontology(db, *, payload, conversation=None, session_id: str = ""):
    """Read the platform schema of the reader's domain and merge it into the working model.

    The merge keeps local-only objects: a pull adds or refreshes what the platform owns and
    never deletes a project's own extension.
    """

    from services.tools.adapters.ontology import _current_model_scope

    _repo, project_id, ontology_id, _model, error = await _current_model_scope(db, payload, conversation)
    if error:
        return {"success": False, "error": error}, "invalid_params", False

    conversation_id = str(getattr(conversation, "conversation_id", "") or session_id or "").strip()
    user_id = getattr(conversation, "owner_user_id", None)
    try:
        data = await pull_platform_ontology(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            conversation_id=conversation_id,
            user_id=user_id,
            namespace=str(payload.get("namespace") or "").strip() or None,
        )
    except PlatformOntologyError as exc:
        return {"success": False, "error": str(exc)}, "failed", False

    ok = bool(data.get("success"))
    return data, "completed" if ok else "failed", ok
