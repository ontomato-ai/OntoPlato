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
    entry_path = '/applications/app-datagov-workbench',
    entry = jsonb_set(entry::jsonb, '{path}', '"/applications/app-datagov-workbench"'::jsonb)::json,
    panel_uses = jsonb_set(
        jsonb_set(
            jsonb_set(panel_uses::jsonb, '{0,path}', '"/applications/app-datagov-workbench"'::jsonb),
            '{0,id}', '"datagov-workbench-main"'::jsonb),
        '{0,pageKey}', '"datagov-workbench-main"'::jsonb)::json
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

COMMIT;
