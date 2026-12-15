"""A DM owner must not need SYSOBJECTS SELECT merely to use its own schema."""
import pytest

from app.targets.plugins.dm.driver import ensure_dm_schema


class Cursor:
    def __init__(self, *, missing=False, switch_error=None, create_error=None, post_create_error=None):
        self.missing = missing
        self.switch_error = switch_error
        self.create_error = create_error
        self.post_create_error = post_create_error
        self.created = False
        self.statements = []
        self.closed = False
    def execute(self, statement):
        self.statements.append(statement)
        if "sysobjects" in statement.lower():
            raise RuntimeError("[CODE:-5504]No select privilege on object [SYSOBJECTS]")
        if statement.startswith("alter session"):
            if self.created and self.post_create_error:
                raise self.post_create_error
            if self.switch_error:
                raise self.switch_error
            if self.missing and not self.created:
                raise RuntimeError("[CODE:-2103]Invalid schema name")
        elif statement.startswith("create schema"):
            if self.create_error:
                raise self.create_error
            self.created = True
    def close(self): self.closed = True


class Connection:
    def __init__(self, cursor): self.value = cursor
    def cursor(self): return self.value


def test_existing_own_schema_switch_needs_no_system_catalog_select():
    cursor = Cursor()
    ensure_dm_schema(Connection(cursor), "OWNED_SCHEMA", "OWNED_USER")
    assert cursor.statements == ['alter session set current_schema = "OWNED_SCHEMA"']
    assert cursor.closed


def test_only_confirmed_missing_schema_is_created_then_selected():
    cursor = Cursor(missing=True)
    ensure_dm_schema(Connection(cursor), 'OWNED"SCHEMA', 'OWNED"USER')
    assert cursor.statements == ['alter session set current_schema = "OWNED""SCHEMA"',
        'create schema "OWNED""SCHEMA" authorization "OWNED""USER"', 'alter session set current_schema = "OWNED""SCHEMA"']


@pytest.mark.parametrize("error", [RuntimeError("[CODE:-5504]No access to schema"), RuntimeError("[CODE:-70028]Socket disconnected"), RuntimeError("schema does not exist but error code unknown")])
def test_access_or_connection_or_unknown_failure_never_attempts_schema_creation(error):
    cursor = Cursor(switch_error=error)
    with pytest.raises(RuntimeError, match="切换失败") as caught:
        ensure_dm_schema(Connection(cursor), "OWNED_SCHEMA", "OWNED_USER")
    assert caught.value.__cause__ is error
    assert len(cursor.statements) == 1 and cursor.closed


def test_missing_schema_creation_failure_is_not_swallowed_by_exist_word():
    error = RuntimeError("[CODE:-5504]Authorization object does not exist or no permission")
    cursor = Cursor(missing=True, create_error=error)
    with pytest.raises(RuntimeError, match="不存在且创建失败") as caught:
        ensure_dm_schema(Connection(cursor), "OWNED_SCHEMA", "OWNED_USER")
    assert caught.value.__cause__ is error
    assert len(cursor.statements) == 2 and cursor.closed


def test_created_schema_must_be_selected_successfully():
    cursor = Cursor(missing=True, post_create_error=RuntimeError("[CODE:-5504]No access"))
    with pytest.raises(RuntimeError, match="创建后切换失败"):
        ensure_dm_schema(Connection(cursor), "OWNED_SCHEMA", "OWNED_USER")
    assert len(cursor.statements) == 3 and cursor.closed
