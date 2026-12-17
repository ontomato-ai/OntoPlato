"""Commit tables prepared in the current Harness conversation to project file storage."""

import json
from pathlib import Path

from fastapi import UploadFile
from jsonschema import Draft202012Validator

from app.log_config import get_logger
from app.exceptions import NotFoundException
from app.models import User
from app.services.authz.constants import ACTIVE_USER_STATUSES
from app.services.authz.project_access import verify_project_access
from services.ai_runtime.workspace_paths import resolve_table_input_file, resolve_workspace_root
from services.file_storage import file_storage
from services.tools.assets import ToolAssetResolver

logger = get_logger(__name__)


async def _report_progress(callback, **event):
    if callable(callback):
        try:
            await callback(event)
        except Exception:
            logger.warning("Could not publish prepared table progress", exc_info=True)


def _requested_tables(payload, root):
    explicit = set(payload.get("_explicit_tool_arg_keys", payload))
    provided = explicit.intersection({"tables", "manifest_path"})
    if len(provided) != 1:
        raise ValueError("请显式提交 tables 或 manifest_path，两者任选一项")
    if "manifest_path" in provided:
        _, path = resolve_table_input_file(root, payload["manifest_path"])
        if path.suffix.lower() != ".json":
            raise ValueError("导入清单应为 UTF-8 JSON 文件")
        with path.open(encoding="utf-8-sig") as stream:
            manifest = json.load(stream)
        if not isinstance(manifest, dict) or set(manifest) != {"tables"}:
            raise ValueError("JSON 导入清单的顶层应为只含 tables 的对象")
        items = manifest["tables"]
    else:
        items = payload.get("tables")
    if not isinstance(items, list) or not items:
        raise ValueError("导入清单的 tables 至少需要一项")
    return items


async def adapter_import_prepared_tables(db, *, payload, session_id="", conversation=None):
    """ToolGateway supplies the authenticated actor, project, conversation and explicit args."""
    from services.prepared_table_import import import_prepared_table
    from services.prepared_table_reader import open_prepared_table_batch

    project_id = payload.get("project_id")
    user_id = payload.get("current_user_id")
    if not (project_id and user_id and session_id):
        return {"error": "缺少项目、当前用户或会话"}, "invalid_params", False
    if conversation and int(getattr(conversation, 'project_id', 0) or 0) != int(project_id):
        return {"error": "当前会话不能访问该项目"}, "forbidden", False
    user = await db.get(User, int(user_id))
    if not user or user.status not in ACTIVE_USER_STATUSES:
        return {"error": "当前账号不可访问系统"}, "forbidden", False
    try:
        await verify_project_access(int(project_id), user, db)
    except NotFoundException:
        return {"error": "当前账号不能访问该项目"}, "forbidden", False
    root = resolve_workspace_root(project_id, session_id, supplied_root=payload.get("workspace_root"))
    try:
        items = _requested_tables(payload, root)
    except (ValueError, OSError) as exc:
        return {"error": str(exc)}, "invalid_params", False
    receipts = []
    ungrouped_paths = {}
    for item in items:
        if isinstance(item, dict) and not item.get("source_group") and not item.get("datasource_id"):
            name, path = item.get("datasource_name"), item.get("file_path")
            if isinstance(name, str) and isinstance(path, str):
                try:
                    relative, _ = resolve_table_input_file(root, path)
                except ValueError:
                    continue  # The item below reports its own path error.
                ungrouped_paths.setdefault(name.strip(), set()).add(relative)
    archives = {}
    retained_keys = set()
    asset = ToolAssetResolver().resolve("import_prepared_tables")
    validator = Draft202012Validator(asset.input_schema["properties"]["tables"]["items"])
    progress = payload.get("runtime_progress_callback")
    with open_prepared_table_batch() as open_table:
        for position, item in enumerate(items, 1):
            issue = next(validator.iter_errors(item), None)
            if issue:
                name = item.get("table_name") if isinstance(item, dict) else None
                receipts.append({"success": False, "table_name": name or f"#{position}", "error": issue.message})
                continue
            table_name = item["table_name"]
            await _report_progress(progress, label="逐表导入", message=f"正在处理 {position}/{len(items)}：{table_name}")

            async def report_rows(count):
                await _report_progress(progress, phase="writing_rows",
                                       message=f"正在写入 {table_name}，已处理 {count:,} 行")

            relative = None
            try:
                relative, source = resolve_table_input_file(root, item["file_path"])
                if source.suffix.lower() not in {".xlsx", ".parquet", ".csv", ".tsv"}:
                    raise ValueError("请先将该文件整理为 Parquet、CSV、TSV 或单行表头的 XLSX")
                references = []
                for index, reference in enumerate(item.get("source_paths", [])):
                    try:
                        references.append(resolve_table_input_file(root, reference)[0])
                    except ValueError as exc:
                        raise ValueError(f"source_paths[{index}] 应指向提供业务内容的来源文件：{exc}") from exc
                group_by_origin = bool(relative.startswith("outputs/") and references and all(
                    path.startswith(("inputs/", "uploads/")) for path in references
                ))
                if (not group_by_origin and not item.get("source_group") and not item.get("datasource_id") and
                        len(ungrouped_paths.get(item.get("datasource_name", "").strip(), ())) > 1):
                    raise ValueError("多份文件使用同一数据源名称，请标明整理件的原件 source_paths 或指定 source_group。独立来源可分别指定分组或使用不同名称。")
                if relative not in archives:
                    # The working copy may be rewritten in a later turn. Snapshot its bytes
                    # once for the entire batch. The datasource owns the adopted copy.
                    with source.open("rb") as handle:
                        key, _, digest = await file_storage.save_upload_stream(
                            file=UploadFile(file=handle, filename=source.name),
                            project_id=project_id, module="data_access",
                            entity_type="prepared_tables", filename=source.name,
                        )
                    archives[relative] = (Path(key).as_posix(), digest)
                key, digest = archives[relative]
                group = (item.get("source_group") or "").strip() or None
                origin_name = Path(references[0]).stem if group_by_origin and len(references) == 1 else None
                receipt = await import_prepared_table(
                    db, project_id=int(project_id), user_id=int(user_id), open_table=open_table,
                    conversation_id=session_id, table_name=table_name,
                    datasource_name=item.get("datasource_name") or origin_name or group or source.stem,
                    source_group=group,
                    group_by_origin=group_by_origin,
                    table_comment=(item.get("table_comment") or "").strip() or None,
                    file_path=file_storage.resolve_file_path(key), workspace_path=relative,
                    source_paths=references or [relative], datasource_id=item.get("datasource_id"),
                    sheet_name=item.get("sheet_name"), expected_rows=item.get("expected_rows"),
                    column_metadata=item.get("column_metadata"), source_fingerprint=digest,
                    on_rows_written=report_rows if progress else None,
                )
                retained_keys.add(Path(receipt["object_key"]).as_posix())
                receipts.append(receipt)
            except (ValueError, OSError) as exc:
                await db.rollback()
                receipts.append({"success": False, "table_name": table_name, "error": str(exc)})
            except Exception:
                # A lost connection can leave the last commit indeterminate. Keep that copy
                # for recovery and let an idempotent retry reconcile the receipt.
                if relative in archives:
                    retained_keys.add(archives[relative][0])
                await db.rollback()
                logger.exception("Prepared table import failed for project=%s table=%r", project_id, table_name)
                receipts.append({"success": False, "table_name": table_name, "error": "入库异常，可重试该表"})

    for key, _ in archives.values():
        if key not in retained_keys:
            try:
                file_storage.resolve_file_path(key).unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove unused prepared table copy %s", key, exc_info=True)
    failed = [r["table_name"] for r in receipts if not r.get("success")]
    completed = [r for r in receipts if r.get("success")]
    datasource_ids = sorted({r["datasource_id"] for r in completed})
    verified_rows = sum(r["row_count"] for r in completed)
    summary = f"本批完成 {len(completed)}/{len(receipts)} 张表，涉及 {len(datasource_ids)} 个数据源，核对 {verified_rows:,} 行"
    if failed:
        names = "、".join(failed[:8])
        summary += f"。失败 {len(failed)} 张：{names}" + ("等，详见 failed_tables" if len(failed) > 8 else "")
    await _report_progress(progress, label="逐表导入", done=True, message=summary)
    data = {"success": not failed, "summary": summary, "failed_tables": failed,
            "datasource_ids": datasource_ids, "verified_rows": verified_rows, "tables": receipts}
    if completed:
        data["business_refresh_events"] = ["source_data_updated", "data_access_refreshed"]
    if failed:
        data["error"] = summary + "，请查看失败表的原因"
    return data, "failed" if failed else "completed", not failed
