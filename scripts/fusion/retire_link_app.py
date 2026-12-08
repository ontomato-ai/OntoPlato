#!/usr/bin/env python3
"""Retire the duplicate global link app that points at the old governance platform (175 test).

Backs the row up as JSON, deletes it, and verifies the application catalogue no
longer lists it. Restore instructions are printed on success.
"""
import json
import pathlib
import subprocess

APP = 'data-governance'
STAGE = pathlib.Path('/data/ontoplato-fusion-test')
DB = 'ontoplato-fusion-test-postgres-1'
DBNAME = 'ontoplato_engine'


def psql(sql):
    return subprocess.check_output([
        'docker', 'exec', DB, 'psql', '-w', '-XAt', '-U', 'ontoplato', '-d', DBNAME, '-c', sql,
    ], text=True).strip()


def main():
    row = psql(f"select row_to_json(a)::text from sys_application a where id='{APP}'")
    if not row:
        print('link app already absent')
        return 0
    backup = STAGE / 'retired-data-governance-app.json'
    backup.write_text(row)
    assert json.loads(row)['id'] == APP
    psql(f"delete from sys_application where id='{APP}' and domain_id is null")
    remaining = psql(f"select count(*) from sys_application where id='{APP}'")
    if remaining != '0':
        raise SystemExit('delete did not take effect')
    print('retired', APP, 'backup', backup)
    print('restore: re-insert the saved row, or keep DATA_GOVERNANCE_URL empty to stop seeding')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
