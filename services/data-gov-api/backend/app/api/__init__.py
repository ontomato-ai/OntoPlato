"""API 模块"""

# Re-export all API routers for convenience
from app.api import (
    auth, projects, data_access, ontology,
    notifications, websocket, knowledge,
    quality, dashboard, modeling_inputs, support,
    ontology_validator,
)
from app.api.notifications import center_router as notification_center
