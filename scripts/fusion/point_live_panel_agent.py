#!/usr/bin/env python3
"""Point the live panel's knowledge hand-off at the domain's governance agent (175 domain A)."""
import json
import pathlib
import subprocess

STAGE = pathlib.Path('/data/ontoplato-fusion-test')
DB = 'ontoplato-fusion-test-postgres-1'
GOVERNANCE_AGENT = '2d8d0066-b9f4-578a-8799-ef10197f931f'


def psql(sql):
    return subprocess.check_output([
        'docker', 'exec', DB, 'sh', '-c',
        'psql -w -XAt -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"', 'sh', sql,
    ], text=True).strip()


def main():
    owner = psql(f"select domain_id from assistant_agents where id='{GOVERNANCE_AGENT}'")
    assert owner == '641489841650000', owner
    definition = json.loads(psql("select definition::text from product_panels where id='datagov-workbench'"))
    revision = int(psql("select revision from product_panels where id='datagov-workbench'"))
    module = definition['content']['module']
    if 'GOVERNANCE_AGENT_ID' in module:
        print('panel already targets the governance agent at revision', revision)
        return 0
    old = "        const query = new URLSearchParams({ agentKind: 'knowledge-governance', prefill });"
    assert old in module, 'knowledge-draft branch changed'
    new = (f"        const query = new URLSearchParams({{ agentId: '{GOVERNANCE_AGENT}', agentKind: 'knowledge-governance', prefill }});")
    module = module.replace(old, new, 1)
    definition['content']['module'] = module
    material = {'panels': [{'id': 'datagov-workbench', 'mode': 'update', 'revision': revision, 'input': definition}]}
    (STAGE / 'live-panel-agent.json').write_text(json.dumps(material, ensure_ascii=False))
    print('material written for revision', revision)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
