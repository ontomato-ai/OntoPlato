"""Plugin registry API."""
import base64
import json
from io import BytesIO
import zipfile
from typing import Any, Dict
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.deps import get_current_identity
from app.exceptions import ForbiddenException
from app.schemas_base import BaseResponse
from app.services.authz import AuthorizationService
from plugins import plugin_manager
from plugins.package_service import plugin_package_service
from plugins.remote_service import remote_plugin_service
from services.data_sync_plugin_client import DataSyncPluginClient

router = APIRouter(prefix="/plugins", tags=["插件"])

LICENSE_PLUGIN_NAME = "builtin.product_license"
MAX_TARGET_PLUGIN_PACKAGE_BYTES = 50 * 1024 * 1024
# 目标插件（实施目标插件上传 / 公共模板 / 版本管理）的操作权限点。
# 2026-10-20：由"仅 is_superuser"改为按权限点判定——系统设置管理的授权即可操作，
# 与 `system_admin` 角色声明的权限一致（此前实施专家在项目「添加目标系统」里
# 三个插件按钮全部 403）。系统插件包（/plugins/packages*）仍保持超级管理员口径。
TARGET_PLUGIN_OPERATE_PERMISSION = "system.setting.manage"


def _format_byte_limit(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:g} KiB"
    return f"{size / 1024 / 1024:g} MiB"


class RemotePluginRegisterRequest(BaseModel):
    base_url: str | None = Field(default=None, description="独立服务插件根地址")
    manifest: Dict[str, Any] | None = Field(default=None, description="独立服务插件 manifest")


def _is_license_plugin(plugin_name: str) -> bool:
    return plugin_name == LICENSE_PLUGIN_NAME


def ensure_can_operate_plugin(plugin_name: str, current_user) -> None:
    if _is_license_plugin(plugin_name) and current_user.username != settings.LICENSE_PLUGIN_ADMIN_USERNAME:
        raise ForbiddenException("只有授权插件管理员可以操作授权插件")


async def get_plugin_operator(current_user=Depends(get_current_identity)):
    if current_user.username == settings.LICENSE_PLUGIN_ADMIN_USERNAME:
        return current_user
    if current_user.is_superuser:
        return current_user
    raise ForbiddenException("需要超级管理员权限")


async def get_target_plugin_operator(
    current_user=Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """目标插件（实施目标插件/公共模板/版本管理）的操作人。

    与系统插件包不同：目标插件属于**项目数据同步的实施动作**（项目工作台「添加目标系统」），
    执行人通常是实施专家而不是平台超管。2026-10-20 用户拍板：按权限点 `system.setting.manage`
    放行 —— 系统管理员/安全管理员等已授权角色可用，项目普通成员仍不可用；
    与 `system_admin` 角色「拥有全部权限」的声明保持一致（此前硬编码 is_superuser，
    导致角色里明明有该权限的实施专家三个按钮全部 403）。
    """

    if current_user.username == settings.LICENSE_PLUGIN_ADMIN_USERNAME:
        return current_user
    allowed = await AuthorizationService(db).has_permission(
        user=current_user,
        permission_code=TARGET_PLUGIN_OPERATE_PERMISSION,
        scope_type="system",
        scope_id=None,
    )
    if not allowed:
        raise ForbiddenException(f"缺少权限: {TARGET_PLUGIN_OPERATE_PERMISSION}")
    return current_user


def _unload_external_plugin(plugin_name: str, app) -> None:
    if any(item.manifest.name == plugin_name for item in plugin_manager.plugins):
        plugin_manager.deactivate_plugin(plugin_name, app=app)
    from services.connector_manager import connector_manager

    connector_manager.unregister_plugin_connectors(plugin_name)


def _activate_external_plugin(plugin_name: str, app) -> None:
    plugin_manager.activate_plugin(plugin_name, app=app)
    from services.connector_manager import connector_manager

    connector_manager.register_plugin_connectors(plugin_name)


def _assert_removable_external_plugin(plugin_name: str) -> None:
    """只有「上传安装的外部插件」可以删除。

    内置插件随平台发布，只能停用；独立服务插件走 ``/remote-services`` 入口注销。
    这里必须在任何状态变更**之前**判定，否则会出现"接口报错但插件已被停用"的
    半完成状态（内置授权插件被误停尤其危险）。
    """
    for item in plugin_package_service.available_plugins():
        if item["name"] != plugin_name:
            continue
        if item.get("source") != "external":
            raise HTTPException(
                status_code=400,
                detail="系统内置插件不可删除，如不需要请停用",
            )
        return
    raise HTTPException(status_code=404, detail=f"未安装的外部插件：{plugin_name}")


@router.get("", response_model=BaseResponse)
async def list_plugins():
    """Return enabled plugin capabilities for frontend composition."""
    manifest = plugin_manager.public_manifest()
    await remote_plugin_service.enrich_runtime_status(manifest.get("plugins", []))
    return BaseResponse.ok(data=manifest)


@router.get("/packages", response_model=BaseResponse)
async def list_plugin_packages(current_user=Depends(get_plugin_operator)):
    return BaseResponse.ok(
        data={
            "packages": plugin_package_service.list_packages(),
            "plugin_packages": plugin_package_service.list_package_groups(),
            "max_upload_bytes": settings.MAX_PLUGIN_PACKAGE_SIZE,
        }
    )


@router.get("/packages/template", response_model=BaseResponse)
async def download_plugin_template(current_user=Depends(get_plugin_operator)):
    try:
        content = plugin_package_service.build_public_template_archive()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return BaseResponse.ok(
        data={
            "filename": "datagov-plugin-template.zip",
            "content_type": "application/zip",
            "content_base64": base64.b64encode(content).decode("ascii"),
        }
    )


@router.get("/manual", response_model=BaseResponse)
async def download_plugin_manual(current_user=Depends(get_plugin_operator)):
    """单独下发《插件开发培训手册》——不想下整个模板包时也能拿到教程。"""
    try:
        content = plugin_package_service.build_manual_document()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return BaseResponse.ok(
        data={
            "filename": "插件开发培训手册.md",
            "content_type": "text/markdown; charset=utf-8",
            "content_base64": base64.b64encode(content).decode("ascii"),
        }
    )


@router.post("/packages/upload", response_model=BaseResponse)
async def upload_plugin_package(
    request: Request,
    file: UploadFile = File(...),
    plugin_name: str | None = Form(default=None),
    current_user=Depends(get_plugin_operator),
):
    max_size = settings.MAX_PLUGIN_PACKAGE_SIZE
    limit_label = _format_byte_limit(max_size)
    limit_detail = (
        f"插件包超过配置上限 {limit_label}"
        "（可通过环境变量 MAX_PLUGIN_PACKAGE_SIZE 调整）"
    )
    if file.size is not None and file.size > max_size:
        raise HTTPException(status_code=413, detail=limit_detail)
    content = await file.read(max_size + 1)
    if len(content) > max_size:
        raise HTTPException(status_code=413, detail=limit_detail)
    # 同一个上传入口识别同步扩展包；不能交给主服务 Python 插件加载器。
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            info = archive.getinfo('plugin.json') if 'plugin.json' in archive.namelist() else None
            manifest = json.loads(archive.read(info)) if info and info.file_size <= 16384 else {}
    except (ValueError, zipfile.BadZipFile, KeyError, RuntimeError):
        manifest = {}
    if isinstance(manifest, dict) and manifest.get('plugin_type') == 'data_sync_extension':
        if not current_user.is_superuser:
            raise ForbiddenException('数据同步扩展插件需要超级管理员权限')
        if plugin_name and plugin_name != manifest.get('name'):
            raise HTTPException(400, '插件身份与指定名称不一致')
        try:
            data = await DataSyncPluginClient().execution_package_request('POST', content=content, filename=file.filename or 'script-dag.zip')
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return BaseResponse.ok(message='数据同步扩展插件已上传并启用', data=data)
    # 安装前的启停状态快照：加载失败要回滚到它，而不是把半成品留在磁盘上。
    state_before = dict(plugin_package_service.load_state())
    try:
        plugin = plugin_package_service.install_package(
            file.filename or "plugin.zip",
            content,
            expected_plugin_name=plugin_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        already_loaded = any(
            item.manifest.name == plugin["name"]
            for item in plugin_manager.plugins
        )
        if already_loaded:
            _unload_external_plugin(plugin["name"], request.app)
        _activate_external_plugin(plugin["name"], request.app)
    except Exception as exc:  # noqa: BLE001 - 插件加载失败要回滚安装
        # 包已经铺到 external/ 了，但加载不了（没暴露 Plugin 类、import 期抛错…）。
        # 不回滚的话，坏包会留在磁盘上，**下次后端重启才炸** —— 炸的是整个后端
        # （连接器管理器在模块 import 期就会加载插件）。
        plugin_package_service.rollback_install(
            plugin["name"],
            str(plugin.get("version") or ""),
            state_before.get(plugin["name"]),
        )
        raise HTTPException(
            status_code=400,
            detail=f"插件加载失败，已撤销本次安装：{exc}",
        ) from exc
    return BaseResponse.ok(
        message=f"插件版本 {plugin.get('active_version') or plugin.get('version')} 已上传并切换运行",
        data={
            **plugin_manager.public_manifest(),
            "package": plugin,
            "plugin_packages": plugin_package_service.list_package_groups(),
        },
    )


@router.post("/packages/{plugin_name}/versions/{version}/activate", response_model=BaseResponse)
async def activate_plugin_version(
    plugin_name: str,
    version: str,
    request: Request,
    current_user=Depends(get_plugin_operator),
):
    state_before = dict(plugin_package_service.load_state().get(plugin_name) or {})
    previous_version = str(state_before.get("active_version") or "")
    try:
        plugin_package_service.activate_version(plugin_name, version)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        _unload_external_plugin(plugin_name, request.app)
        _activate_external_plugin(plugin_name, request.app)
    except Exception as exc:  # noqa: BLE001 - 切换失败要装回原版本
        # 切到的新版本加载不了：装回原来的运行版本，别把现场留在坏版本上。
        if previous_version and previous_version != version:
            try:
                plugin_package_service.activate_version(plugin_name, previous_version)
            except ValueError:
                pass
        raise HTTPException(
            status_code=400,
            detail=f"插件版本 {version} 加载失败，已切回原运行版本：{exc}",
        ) from exc
    return BaseResponse.ok(
        message=f"插件已切换到版本 {version}",
        data={
            **plugin_manager.public_manifest(),
            "plugin_packages": plugin_package_service.list_package_groups(),
        },
    )


@router.get("/packages/{plugin_name}/versions/{version}/download", response_model=BaseResponse)
async def download_plugin_version(
    plugin_name: str,
    version: str,
    current_user=Depends(get_plugin_operator),
):
    try:
        package = plugin_package_service.download_version(plugin_name, version)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return BaseResponse.ok(
        data={
            "filename": package["filename"],
            "content_type": package["content_type"],
            "content_base64": base64.b64encode(package["content"]).decode("ascii"),
        }
    )


@router.delete("/packages/{plugin_name}/versions/{version}", response_model=BaseResponse)
async def delete_plugin_version(
    plugin_name: str,
    version: str,
    current_user=Depends(get_plugin_operator),
):
    try:
        plugin_package_service.delete_version(plugin_name, version)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse.ok(
        message=f"插件版本 {version} 已删除",
        data={"plugin_packages": plugin_package_service.list_package_groups()},
    )


@router.delete("/packages/{plugin_name}", response_model=BaseResponse)
async def delete_external_plugin(
    plugin_name: str,
    request: Request,
    current_user=Depends(get_plugin_operator),
):
    # 先判定"能不能删"，再动状态。内置插件如果先被停用再报"未知外部插件"，
    # 会出现"接口报错但插件已经被停用"的半完成状态（授权插件被误停尤其危险）。
    _assert_removable_external_plugin(plugin_name)
    try:
        _unload_external_plugin(plugin_name, request.app)
        plugin_package_service.delete_plugin(plugin_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse.ok(
        message="外部插件及全部版本已删除",
        data={
            **plugin_manager.public_manifest(),
            "plugin_packages": plugin_package_service.list_package_groups(),
        },
    )


@router.delete("/remote-services/{plugin_name}", response_model=BaseResponse)
async def delete_remote_service_plugin(
    plugin_name: str,
    current_user=Depends(get_plugin_operator),
):
    """注销一个独立服务插件（只删注册信息，不影响远端服务本身）。"""
    try:
        remote_plugin_service.remove(plugin_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse.ok(
        message="独立服务插件已注销",
        data=plugin_manager.public_manifest(),
    )


@router.post("/target-packages/upload", response_model=BaseResponse)
async def upload_target_plugin_package(
    file: UploadFile = File(...),
    target_type: str | None = Form(default=None),
    current_user=Depends(get_target_plugin_operator),
):
    if file.size is not None and file.size > MAX_TARGET_PLUGIN_PACKAGE_BYTES:
        raise HTTPException(status_code=413, detail="目标插件包超过 50 MiB")
    content = await file.read()
    try:
        data = await DataSyncPluginClient().upload_target_plugin(
            filename=file.filename or "target-plugin.zip",
            content=content,
            expected_target_type=target_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse.ok(message="数据同步目标插件已安装并加载", data=data)


@router.get("/target-packages/template", response_model=BaseResponse)
async def download_target_plugin_template(current_user=Depends(get_target_plugin_operator)):
    try:
        data = await DataSyncPluginClient().download_target_plugin_template()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return BaseResponse.ok(data=data)


@router.get("/target-plugins", response_model=BaseResponse)
async def list_target_plugins(current_user=Depends(get_plugin_operator)):
    """目标插件清单（平台侧统一出口）。

    用户/浏览器不该知道目标插件是哪个独立服务提供的，也不该直连它的内部地址 ——
    这里由平台带内部凭据去取，前端只认这一个接口（插件化解耦，2026-10-16）。
    """
    try:
        data = await DataSyncPluginClient().list_target_plugins()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    items = data.get("items") if isinstance(data, dict) else data
    return BaseResponse.ok(data={"items": items if isinstance(items, list) else []})


@router.get('/sync-extensions', response_model=BaseResponse)
async def list_sync_extensions(current_user=Depends(get_plugin_operator)):
    try:
        item = await DataSyncPluginClient().execution_package_request()
    except ValueError as exc:
        raise HTTPException(502, str(exc)) from exc
    return BaseResponse.ok(data={'items': [item]})


@router.put('/sync-extensions/script-dag', response_model=BaseResponse)
async def configure_sync_extension(payload: Dict[str, bool], current_user=Depends(get_plugin_operator)):
    if not current_user.is_superuser:
        raise ForbiddenException('需要超级管理员权限')
    if type(payload.get('enabled')) is not bool:
        raise HTTPException(422, 'enabled 必须是布尔值')
    try:
        result = await DataSyncPluginClient().execution_package_request('PUT', enabled=payload['enabled'])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return BaseResponse.ok(data=result)


@router.delete('/sync-extensions/script-dag', response_model=BaseResponse)
async def uninstall_sync_extension(current_user=Depends(get_plugin_operator)):
    if not current_user.is_superuser:
        raise ForbiddenException('需要超级管理员权限')
    try:
        result = await DataSyncPluginClient().execution_package_request('DELETE')
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return BaseResponse.ok(data=result)


@router.post("/target-packages/{target_type}/versions/{version}/activate", response_model=BaseResponse)
async def activate_target_plugin_version(
    target_type: str,
    version: str,
    current_user=Depends(get_target_plugin_operator),
):
    try:
        data = await DataSyncPluginClient().target_plugin_package_action(
            "POST",
            f"/application/target-plugins/{quote(target_type, safe='')}/versions/{quote(version, safe='')}/activate",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse.ok(message=f"目标插件已切换到版本 {version}", data=data)


@router.get("/target-packages/{target_type}/versions/{version}/download", response_model=BaseResponse)
async def download_target_plugin_version(
    target_type: str,
    version: str,
    current_user=Depends(get_target_plugin_operator),
):
    try:
        data = await DataSyncPluginClient().target_plugin_package_action(
            "GET",
            f"/application/target-plugins/{quote(target_type, safe='')}/versions/{quote(version, safe='')}/download",
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return BaseResponse.ok(data=data)


@router.delete("/target-packages/{target_type}/versions/{version}", response_model=BaseResponse)
async def delete_target_plugin_version(
    target_type: str,
    version: str,
    current_user=Depends(get_target_plugin_operator),
):
    try:
        data = await DataSyncPluginClient().target_plugin_package_action(
            "DELETE",
            f"/application/target-plugins/{quote(target_type, safe='')}/versions/{quote(version, safe='')}",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse.ok(message=f"目标插件版本 {version} 已删除", data=data)


@router.delete("/target-packages/{target_type}", response_model=BaseResponse)
async def delete_external_target_plugin(
    target_type: str,
    current_user=Depends(get_target_plugin_operator),
):
    try:
        data = await DataSyncPluginClient().target_plugin_package_action(
            "DELETE",
            f"/application/target-plugins/{quote(target_type, safe='')}/package",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse.ok(message="外部目标插件及全部版本已删除", data=data)


@router.post("/remote-services", response_model=BaseResponse)
async def register_remote_service_plugin(
    body: RemotePluginRegisterRequest,
    current_user=Depends(get_plugin_operator),
):
    try:
        if body.manifest:
            plugin = remote_plugin_service.register_manifest(body.manifest)
        elif body.base_url:
            plugin = await remote_plugin_service.register_from_base_url(body.base_url)
        else:
            raise ValueError("请提供服务地址或 manifest")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"独立服务插件注册失败：{exc}") from exc
    return BaseResponse.ok(message="独立服务插件已注册", data={"plugin": plugin, **plugin_manager.public_manifest()})


@router.post("/{plugin_name}/enable", response_model=BaseResponse)
async def enable_plugin(plugin_name: str, request: Request, current_user=Depends(get_plugin_operator), db: AsyncSession = Depends(get_db)):
    ensure_can_operate_plugin(plugin_name, current_user)
    try:
        if any(item["name"] == plugin_name for item in remote_plugin_service.list_plugins()):
            remote_plugin_service.set_enabled(plugin_name, True)
            manifest = plugin_manager.public_manifest()
        else:
            manifest = plugin_manager.activate_plugin(plugin_name, app=request.app)
            from services.connector_manager import connector_manager

            connector_manager.register_plugin_connectors(plugin_name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if _is_license_plugin(plugin_name):
        from app.services.audit_service import AuditService
        await AuditService(db).log(action="license.plugin.enable", user_id=current_user.id,
            module="产品授权", new_value={"enabled": True},
            ip_address=request.client.host if request.client else None)
    return BaseResponse.ok(message="插件已启用并热加载生效", data=manifest)


@router.post("/{plugin_name}/disable", response_model=BaseResponse)
async def disable_plugin(plugin_name: str, request: Request, current_user=Depends(get_plugin_operator), db: AsyncSession = Depends(get_db)):
    ensure_can_operate_plugin(plugin_name, current_user)
    try:
        if any(item["name"] == plugin_name for item in remote_plugin_service.list_plugins()):
            remote_plugin_service.set_enabled(plugin_name, False)
            manifest = plugin_manager.public_manifest()
        else:
            manifest = plugin_manager.deactivate_plugin(plugin_name, app=request.app)
            from services.connector_manager import connector_manager

            connector_manager.unregister_plugin_connectors(plugin_name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if _is_license_plugin(plugin_name):
        from app.services.audit_service import AuditService
        await AuditService(db).log(action="license.plugin.disable", user_id=current_user.id,
            module="产品授权", new_value={"enabled": False},
            ip_address=request.client.host if request.client else None)
    return BaseResponse.ok(message="插件已停用并从运行时卸载", data=manifest)
