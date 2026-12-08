#!/usr/bin/env python3
"""Add the platform conversation hand-off to the live panel module (175 domain A)."""
import json
import pathlib
import subprocess

STAGE = pathlib.Path('/data/ontoplato-fusion-test')
DB = 'ontoplato-fusion-test-postgres-1'


def psql(sql):
    return subprocess.check_output([
        'docker', 'exec', DB, 'sh', '-c',
        'psql -w -XAt -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"', 'sh', sql,
    ], text=True).strip()


def main():
    definition = json.loads(psql("select definition::text from product_panels where id='datagov-workbench'"))
    revision = int(psql("select revision from product_panels where id='datagov-workbench'"))
    module = definition['content']['module']
    if 'datagov:chat-open' in module:
        print('panel already hands chat to the platform at revision', revision)
        return 0
    hook = "      } else if (event.data.type === 'datagov:knowledge-draft' && phase.value === 'ready') {"
    assert hook in module, 'knowledge-draft branch not found'
    branch = '''      } else if (event.data.type === 'datagov:chat-open' && phase.value === 'ready') {
        const prompt = typeof event.data.prompt === 'string' ? event.data.prompt.slice(0, 4000).trim() : '';
        if (!prompt) return;
        const query = new URLSearchParams({ prefill: prompt, agentKind: 'knowledge-governance' });
        void panel.navigate(`/agents/chat?${query}`).catch(() => {});
'''
    module = module.replace(hook, branch + hook, 1)
    definition['content']['module'] = module
    material = {'panels': [{'id': 'datagov-workbench', 'mode': 'update', 'revision': revision, 'input': definition}]}
    (STAGE / 'live-panel-chat.json').write_text(json.dumps(material, ensure_ascii=False))
    print('material written, module bytes', len(module))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
