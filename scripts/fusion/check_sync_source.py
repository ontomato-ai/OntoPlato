#!/usr/bin/env python3
"""Read-only PostgreSQL source contract probe; run as the actual sync reader."""
import argparse
import json
import os

import psycopg


VIEWS = {
    'v1': ('project_id', 'datasource_id', 'table_name', 'row_index', 'row_data'),
    'v2': ('project_id', 'datasource_id', 'table_name', 'row_key', 'row_index', 'row_data',
           'row_hash', 'row_version', 'data_revision_id', 'row_state', 'source_row_ref'),
}
INTEGER = {'smallint', 'integer', 'bigint'}
TEXT = {'text', 'character varying'}
JSON_TYPES = {'json', 'jsonb'}
COLUMN_TYPES = {
    **dict.fromkeys(('project_id', 'datasource_id', 'row_index', 'row_version', 'data_revision_id'), INTEGER),
    **dict.fromkeys(('table_name', 'row_key', 'row_hash', 'row_state'), TEXT),
    **dict.fromkeys(('row_data', 'source_row_ref'), JSON_TYPES),
}
FUNCTIONS = ('public.data_sync_typed_json(jsonb,jsonb)', 'public.data_sync_try_jsonb(text)')


def check_source(conn, versions, relations=False):
    issues = []
    with conn.transaction():
        conn.execute('SET TRANSACTION READ ONLY')
        conn.execute("SET LOCAL statement_timeout = '5s'")
        for version in versions:
            name = f'public.data_sync_source_rows_{version}'
            columns = conn.execute('''SELECT a.attname, has_column_privilege(c.oid, a.attnum, 'SELECT'),
                       pg_catalog.format_type(COALESCE(NULLIF(t.typbasetype, 0), t.oid), NULL)
                FROM pg_catalog.pg_class c JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
                JOIN pg_catalog.pg_type t ON t.oid=a.atttypid
                WHERE c.oid=to_regclass(%s) AND c.relkind IN ('v','m') AND a.attnum>0 AND NOT a.attisdropped''', (name,)).fetchall()
            if not columns:
                issues.append({'object': name, 'issue': 'missing_view'})
                continue
            actual = {column: (selectable, data_type) for column, selectable, data_type in columns}
            for column in VIEWS[version]:
                obj = f'{name}.{column}'
                if column not in actual:
                    issues.append({'object': obj, 'issue': 'missing_column'})
                    continue
                selectable, data_type = actual[column]
                if not selectable:
                    issues.append({'object': obj, 'issue': 'select_denied'})
                if data_type not in COLUMN_TYPES[column]:
                    issues.append({'object': obj, 'issue': 'incompatible_type'})
        if not conn.execute("SELECT has_schema_privilege('public','USAGE')").fetchone()[0]:
            issues.append({'object': 'public', 'issue': 'schema_usage_denied'})
        if relations:
            for name in FUNCTIONS:
                row = conn.execute('''SELECT has_function_privilege(oid,'EXECUTE') FROM pg_catalog.pg_proc
                                     WHERE oid=to_regprocedure(%s)''', (name,)).fetchone()
                if not row or not row[0]:
                    issues.append({'object': name, 'issue': 'missing_function' if not row else 'execute_denied'})
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--view', choices=VIEWS, action='append', required=True)
    parser.add_argument('--relations', action='store_true')
    args = parser.parse_args()
    dsn = os.environ.get('DATA_SYNC_SOURCE_DATABASE_URL')
    if not dsn:
        parser.error('DATA_SYNC_SOURCE_DATABASE_URL is required')
    try:
        with psycopg.connect(dsn, connect_timeout=5, autocommit=True) as conn:
            issues = check_source(conn, dict.fromkeys(args.view), args.relations)
    except (psycopg.Error, ValueError):
        # Connection/driver errors can include endpoint or account details.
        issues = [{'issue': 'connection_or_catalog_check_failed'}]
    print(json.dumps({'ready': not issues, 'issues': issues}, ensure_ascii=False))
    return int(bool(issues))


if __name__ == '__main__':
    raise SystemExit(main())
