"""Optional API route module.

Keep this file inert until the plugin genuinely needs an API.  When adding a
router, use FastAPI/APIRouter and the platform BaseResponse shape, enforce the
same identity/project permission boundary as core APIs, and register it from
Plugin.register().  Never expose a route merely as a shortcut around an
existing ToolGateway, authorization, or audit boundary.
"""
