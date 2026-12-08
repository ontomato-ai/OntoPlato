"""Load the AI Runtime API module without importing the broad ``app.api`` package."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType


_MODULE_NAME = "_datagov_ai_runtime_api_worker"


def backend_root_path() -> Path:
    return Path(__file__).resolve().parents[2]


def ensure_backend_root_on_sys_path() -> Path:
    backend_root = backend_root_path()
    root_text = str(backend_root)
    if root_text not in sys.path:
        sys.path.insert(0, root_text)
    return backend_root


def load_ai_runtime_api_module() -> ModuleType:
    """Return the worker-safe AI Runtime API module singleton."""
    backend_root = ensure_backend_root_on_sys_path()
    module_path = backend_root / "app" / "api" / "ai_runtime.py"

    existing_module = sys.modules.get(_MODULE_NAME)
    if existing_module is not None:
        return existing_module

    spec = importlib.util.spec_from_file_location(_MODULE_NAME, module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load AI Runtime module from {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MODULE_NAME] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        if sys.modules.get(_MODULE_NAME) is module:
            sys.modules.pop(_MODULE_NAME, None)
        raise
    return module
