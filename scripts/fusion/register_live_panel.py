#!/usr/bin/env python3
"""Register the platform-registered sync read and panel relay on the 175 test platform (domain A)."""
import json
import pathlib
import subprocess

STAGE = pathlib.Path('/data/ontoplato-fusion-test')
DB = 'ontoplato-fusion-test-postgres-1'
PROJECTION_ID = '78bed5a0-e5bb-40bf-b492-7160512135d0'


def psql(sql):
    return subprocess.check_output([
        'docker', 'exec', DB, 'sh', '-c',
        'psql -w -XAt -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"', 'sh', sql,
    ], text=True).strip()


def main():
    definition = json.loads(psql(f"select definition::text from product_panels where id='datagov-workbench'"))
    revision = int(psql(f"select revision from product_panels where id='datagov-workbench'"))
    module = definition['content']['module']
    if 'datagov:sync-read' in module:
        print('panel already relays sync reads at revision', revision)
        return 0
    anchor = '    function onMessage(event) {'
    hook = "      } else if (event.data.type === 'datagov:knowledge-draft' && phase.value === 'ready') {"
    assert anchor in module and hook in module

    relay = '''    async function answerSyncRead(event) {
      const data = event.data || {};
      if (data.type !== 'datagov:sync-read' || phase.value !== 'ready') return;
      const { operation, requestId, page, batchId } = data;
      if (typeof requestId !== 'string' || !/^[0-9a-f-]{20,80}$/.test(requestId)) return;
      const list = operation === 'list' && Number.isInteger(page) && page >= 1 && page <= 100;
      const detail = operation === 'detail' && typeof batchId === 'string' && /^[1-9]\\d{0,18}$/.test(batchId);
      if (!list && !detail) return;
      const reply = (status, payload) => {
        if (!frame.value || event.source !== frame.value.contentWindow) return;
        event.source.postMessage({ type: 'datagov:sync-result', token, requestId, status, data: payload }, origin);
      };
      try {
        const member = await panel.instance.memberContext('syncRecords');
        const state = await member.data.read('records', { request: list ? `/releases?page=${page}` : `/releases/${batchId}` });
        const field = state && state.status === 'ready' ? state.value?.fields?.data : null;
        if (!field || field.kind !== 'json' || !field.value || typeof field.value !== 'object') return reply(503);
        reply(200, field.value);
      } catch (error) {
        reply((error && error.status) || 503);
      }
    }

'''
    module = module.replace(anchor, relay + anchor, 1)
    module = module.replace(hook, '''      } else if (event.data.type === 'datagov:sync-read') {
        void answerSyncRead(event);
''' + hook, 1)
    definition['content']['module'] = module
    definition['manifest'] = {
        'state': {},
        'members': {'syncRecords': {'target': {'projectionId': PROJECTION_ID}}},
    }
    projection = json.loads((STAGE / 'host-build.oa9XCc/checks/rendered-sync-r15/projections' / f'{PROJECTION_ID}.json').read_text())
    material = {
        'projections': [{'id': PROJECTION_ID, 'mode': 'create', 'input': projection}],
        'panels': [{'id': 'datagov-workbench', 'mode': 'update', 'revision': revision, 'input': definition}],
    }
    (STAGE / 'live-panel-update.json').write_text(json.dumps(material, ensure_ascii=False))
    print('material written, module bytes', len(module))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
