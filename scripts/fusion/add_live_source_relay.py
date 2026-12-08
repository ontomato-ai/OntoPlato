#!/usr/bin/env python3
"""Add the platform source-catalogue relay to the live panel module (175 domain A)."""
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
    if 'datagov:source-catalog' in module:
        print('panel already relays the source catalogue at revision', revision)
        return 0
    hook = "      } else if (event.data.type === 'datagov:sync-read') {"
    assert hook in module, 'sync branch missing'
    branch = '''      } else if (event.data.type === 'datagov:source-catalog') {
        void answerSourceCatalog(event);
'''
    relay = '''    async function answerSourceCatalog(event) {
      const data = event.data || {};
      if (data.type !== 'datagov:source-catalog') return;
      const requestId = data.requestId;
      if (typeof requestId !== 'string' || !/^[0-9a-f-]{20,80}$/.test(requestId)) return;
      const reply = (status, payload) => {
        if (!frame.value || event.source !== frame.value.contentWindow) return;
        event.source.postMessage({ type: 'datagov:source-catalog-result', token, requestId, status, data: payload }, origin);
      };
      try {
        const session = window.localStorage.getItem('data_agent_token');
        if (!session) return reply(401);
        const response = await fetch('/api/datagov-sources', { headers: { tk: session }, credentials: 'same-origin' });
        if (!response.ok) return reply(response.status);
        const body = await response.json();
        reply(200, Array.isArray(body.sources) ? body.sources : []);
      } catch {
        reply(503);
      }
    }

'''
    module = module.replace(hook, relay + hook, 1).replace(hook, branch + hook, 1)
    definition['content']['module'] = module
    material = {'panels': [{'id': 'datagov-workbench', 'mode': 'update', 'revision': revision, 'input': definition}]}
    (STAGE / 'live-panel-sources.json').write_text(json.dumps(material, ensure_ascii=False))
    print('material written for revision', revision, 'module bytes', len(module))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
