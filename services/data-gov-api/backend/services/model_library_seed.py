"""Model library seed helpers for system startup initialization."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from sqlalchemy import text

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_LIBRARY_SEED_SQL = REPO_ROOT / "IndustryTemplate" / "02-hangye" / "seed_industry_templates.sql"


def _strip_full_line_comments(statement: str) -> str:
    return "\n".join(
        line
        for line in statement.splitlines()
        if not line.lstrip().startswith("--")
    ).strip()


def _split_seed_sql_statements(sql: str) -> list[str]:
    """Split generated PostgreSQL seed SQL without breaking semicolons inside strings."""
    statements: list[str] = []
    buffer: list[str] = []
    in_single_quote = False
    index = 0

    while index < len(sql):
        char = sql[index]

        if char == "'":
            buffer.append(char)
            if in_single_quote and index + 1 < len(sql) and sql[index + 1] == "'":
                buffer.append(sql[index + 1])
                index += 2
                continue
            in_single_quote = not in_single_quote
            index += 1
            continue

        if char == ";" and not in_single_quote:
            statement = _strip_full_line_comments("".join(buffer))
            if statement and statement.upper() not in {"BEGIN", "COMMIT"}:
                statements.append(statement)
            buffer = []
            index += 1
            continue

        buffer.append(char)
        index += 1

    statement = _strip_full_line_comments("".join(buffer))
    if statement and statement.upper() not in {"BEGIN", "COMMIT"}:
        statements.append(statement)
    return statements


async def seed_builtin_model_library(db: Any, *, seed_path: Path = MODEL_LIBRARY_SEED_SQL) -> dict[str, Any]:
    """Ensure bundled industry model-library templates exist in PostgreSQL deployments.

    The generated seed SQL uses PostgreSQL-specific UPSERT and UPDATE...FROM syntax, so
    non-PostgreSQL test/development databases skip it deliberately.
    """
    bind = db.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "") or "unknown"
    if dialect != "postgresql":
        return {"status": "skipped", "reason": "unsupported_dialect", "dialect": dialect}

    if not seed_path.exists():
        return {"status": "skipped", "reason": "missing_seed_file", "path": str(seed_path)}

    statements = _split_seed_sql_statements(seed_path.read_text(encoding="utf-8-sig"))
    if not statements:
        return {"status": "skipped", "reason": "empty_seed_file", "path": str(seed_path)}

    try:
        for statement in statements:
            await db.execute(text(statement))
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Failed to seed builtin model library from %s", seed_path)
        raise

    return {"status": "seeded", "statement_count": len(statements), "path": str(seed_path)}
