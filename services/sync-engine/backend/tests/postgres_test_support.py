from __future__ import annotations

import os
from typing import Any


DATABASE_URL = os.getenv(
    "TEST_DATA_SYNC_DATABASE_URL",
    "postgresql://datagov:datagov@127.0.0.1:15432/datagov_test",
)


def reset_main_database(main: Any, schema: str) -> None:
    from app.persistence.runtime import close_postgres_runtime

    close_postgres_runtime()
    main.settings.DATA_SYNC_DATABASE_URL = DATABASE_URL
    main.settings.DATA_SYNC_DB_SCHEMA = schema
    main.postgres_runtime().reset_schema()
    main.init_db()


def drop_main_database(main: Any) -> None:
    from app.persistence.runtime import close_postgres_runtime

    runtime = main.postgres_runtime()
    runtime.drop_schema()
    close_postgres_runtime()
