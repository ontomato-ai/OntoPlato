import os

import pytest


DATABASE_URL = os.getenv(
    "TEST_DATA_SYNC_SOURCE_DATABASE_URL",
    "postgresql://datagov:datagov@postgres:5432/datagov_test",
)


def test_source_pool_requires_an_explicit_postgresql_url():
    from app.sources.postgres import PostgresSourcePool

    with pytest.raises(ValueError, match="DATA_SYNC_SOURCE_DATABASE_URL"):
        PostgresSourcePool("")
    with pytest.raises(ValueError, match="PostgreSQL"):
        PostgresSourcePool("unsupported:///source")


def test_source_pool_forces_every_transaction_read_only():
    from app.sources.postgres import PostgresSourcePool

    pool = PostgresSourcePool(DATABASE_URL, min_size=1, max_size=1)
    try:
        with pool.connection() as connection:
            read_only = connection.execute(
                "show transaction_read_only"
            ).fetchone()["transaction_read_only"]
        assert read_only == "on"
    finally:
        pool.close()
