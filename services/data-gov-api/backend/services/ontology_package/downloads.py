"""Persistent downloads for generated ontology packages."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any, Dict

from services.file_storage import file_storage


def persist_export_artifact(*, result: Any, project_id: int) -> Dict[str, Any]:
    """Copy a temporary export into persistent storage for notification downloads."""
    download_id = uuid.uuid4().hex
    filename = Path(str(result.filename or "ontology-migration.dgpkg")).name
    relative_dir = Path(str(project_id)) / "ontology-packages" / download_id
    target_dir = file_storage.base_path / relative_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / filename
    shutil.copy2(result.path, target_path)
    return {
        "download_id": download_id,
        "path": relative_dir.joinpath(filename).as_posix(),
        "filename": filename,
        "bytes": int(result.bytes or target_path.stat().st_size),
    }
