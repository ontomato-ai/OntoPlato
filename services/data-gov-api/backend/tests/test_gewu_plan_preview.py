"""Manual canvas data must stay separate from any historical isolated session."""
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from fastapi import HTTPException
from app.api.ontology import modeling_drafts as api
from services import ontology_modeling_draft as drafts


class GeWuPlanPreview(IsolatedAsyncioTestCase):
    async def test_private_session_cannot_be_read_by_id_or_another_user(self):
        current = dict(draft_exists=True, draft=dict(ontology_id=9, project_id=7, created_by=4,
                                                    draft_key="gewu-session-local", revision=2))
        with patch.object(drafts, 'read_draft', AsyncMock(return_value=current)):
            req = api.DraftRefRequest(project_id=7, ontology_id=9, draft_key="gewu-session-local")
            self.assertTrue(await api.verify_session_ref(AsyncMock(), req, 9, 4))
            with self.assertRaises(HTTPException):
                await api.verify_session_ref(AsyncMock(), req, 9, 5)
            req.draft_id, req.draft_key = 21, ""
            with self.assertRaises(HTTPException):
                await api.verify_session_ref(AsyncMock(), req, 9, 4)

    async def test_manual_canvas_and_historical_session_are_separate(self):
        user = SimpleNamespace(id=4, is_superuser=True)
        with (patch.object(api, "verify_project_access", AsyncMock()),
              patch.object(api, "verify_session_ref", AsyncMock(side_effect=[True, False])),
              patch.object(api, "apply_draft", AsyncMock(return_value={"success": True})) as apply):
            isolated = api.DraftApplyRequest(project_id=7, ontology_id=9, draft_key="gewu-session-local")
            self.assertEqual((await api.apply_modeling_draft(9, isolated, user, AsyncMock())).code, 403)
            apply.assert_not_awaited()
            manual = api.DraftApplyRequest(project_id=7, ontology_id=9, draft_key="manual_canvas")
            self.assertEqual((await api.apply_modeling_draft(9, manual, user, AsyncMock())).code, 200)
            apply.assert_awaited_once()
