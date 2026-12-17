-- Make the Data Governance product application visible in every domain (idempotent).
--
-- Application visibility is controlled by ENTRY grants in object_policy_grant.
-- Copying those grants to each domain exposes the application entry, while the
-- governance domain-to-project binding continues to isolate data.
--
-- Usage (platform PostgreSQL):
--   psql -U ontoplato -d ontoplato_engine -f ensure_datagov_app.sql
-- Run again after creating a domain.

BEGIN;

UPDATE sys_application
SET kind = 'product', domain_id = NULL,
    names = '{"zh-CN":"\u683c\u7269","en":"Metron"}'::json,
    rail = 'top', sort = 46,
    descriptions = '{"zh-CN":"\u672c\u4f53\u6570\u636e\u6cbb\u7406\u667a\u80fd\u4f53\uff1a\u628a\u6570\u636e\u6e90\u3001\u8bc1\u636e\u3001\u672c\u4f53\u5de5\u4f5c\u7a3f\u4e0e\u53d1\u5e03\u6536\u8fdb\u4e00\u4e2a\u667a\u80fd\u4f53\u5de5\u4f5c\u53f0\u3002","en":"Metron \u2014 ontology data governance agent: data sources, evidence, ontology drafts and releases in one agent workbench."}'::json,
    entry_path = '/applications/app-datagov-workbench',
    entry = jsonb_set(entry::jsonb, '{path}', '"/applications/app-datagov-workbench"'::jsonb)::json,
    panel_uses = jsonb_set(
        jsonb_set(
            jsonb_set(
                jsonb_set(panel_uses::jsonb, '{0,path}', '"/applications/app-datagov-workbench"'::jsonb),
                '{0,id}', '"datagov-workbench-main"'::jsonb),
            '{0,pageKey}', '"datagov-workbench-main"'::jsonb),
        '{0,names}', '{"zh-CN":"\u683c\u7269\u5de5\u4f5c\u53f0","en":"Metron workbench"}'::jsonb)::json
WHERE id = 'app-datagov-workbench';

-- The panel use id and pageKey must be <panelId>-main for the entry to resolve.
DELETE FROM object_policy_grant WHERE target_key = 'app-datagov-workbench/datagov-overview';

-- Use the home entry as the template for each domain member policy.
INSERT INTO object_policy_grant(domain_id, policy_id, target_kind, target_key, verb, scope)
SELECT domain_id, policy_id, 'ENTRY', 'app-datagov-workbench/datagov-workbench-main', 'ENTER', 'null'::jsonb
FROM object_policy_grant
WHERE target_key = 'home/home'
ON CONFLICT DO NOTHING;

INSERT INTO object_policy_grant(domain_id, policy_id, target_kind, target_key, verb, scope)
SELECT domain_id, policy_id, 'PANEL', 'datagov-workbench', 'USE', 'null'::jsonb
FROM object_policy_grant
WHERE target_key = 'home/home'
ON CONFLICT DO NOTHING;



-- Copy the domain-scoped panel definition so the entry resolves in every domain.
INSERT INTO governed_product_object(domain_id, kind, id, owner_id, name, status, revision, definition, created_at, updated_at)
SELECT d.id, p.kind, p.id, p.owner_id, p.name, p.status, p.revision, p.definition, now(), now()
FROM sys_domain d
CROSS JOIN LATERAL (
    SELECT * FROM governed_product_object
    WHERE kind = 'PANEL' AND id = 'datagov-workbench'
    ORDER BY domain_id LIMIT 1
) p
ON CONFLICT DO NOTHING;

-- Newer platforms use domain_rail_default for the default rail; append the governance app to
-- customized lists while preserving the administrator's existing order.
DO $$
DECLARE r RECORD;
BEGIN
  IF to_regclass('public.domain_rail_default') IS NULL THEN
    RETURN;
  END IF;
  FOR r IN SELECT domain_id, items FROM domain_rail_default LOOP
    IF NOT EXISTS (
      SELECT 1 FROM jsonb_array_elements(r.items) e
      WHERE e->>'kind' = 'application' AND e->>'id' = 'app-datagov-workbench'
    ) THEN
      UPDATE domain_rail_default
      SET items = r.items || '[{"kind":"application","id":"app-datagov-workbench"}]'::jsonb
      WHERE domain_id = r.domain_id;
    END IF;
  END LOOP;
END $$;

COMMIT;
