"""合并同步前后端部署时由 API 服务提供同一份已构建静态资源。"""
from pathlib import Path
import os

from fastapi import HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


def mount_ui(app):
    from .execution_role import execution_role
    if execution_role() == "worker":
        return  # 执行器继承 API 配置时也不能加载前端资源。
    configured = os.environ.get("DATA_SYNC_UI_ROOT", "")
    if not configured:
        return  # 旧部署仍可使用独立 nginx UI。
    root = Path(configured).resolve()
    if not (root / "index.html").is_file():
        raise RuntimeError("数据同步前端构建产物缺失")
    prefix = "/api/v1/plugins/remote-ui/remote.data_sync_service/ui"
    app.mount(prefix + "/assets", StaticFiles(directory=root / "assets"), name="sync-ui-assets")
    app.mount("/assets", StaticFiles(directory=root / "assets"), name="sync-direct-assets")

    async def page(path: str = ""):
        file = (root / path).resolve()
        if root not in file.parents and file != root:
            raise HTTPException(404)
        if file.is_file():
            return FileResponse(file)
        if Path(path).suffix:
            raise HTTPException(404)  # 缺失 JS chunk 不能返回 HTML 冒充成功。
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-store"})
    app.add_api_route(prefix + "/{path:path}", page, methods=["GET"], include_in_schema=False)
    app.add_api_route("/{path:path}", page, methods=["GET"], include_in_schema=False)
