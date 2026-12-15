-- 013 rebuilt work_item with DROP VIEW/CREATE VIEW, which discards the SELECT
-- grants already held by each domain's Praxis reader role. Multi-domain startups
-- apply ledger migrations without re-running per-domain reader provisioning, so
-- restore the grant from the sibling workflow_run view that keeps the same reader.

DO $$
DECLARE
  reader text;
BEGIN
  FOR reader IN
    SELECT DISTINCT grantee.rolname
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL aclexplode(c.relacl) acl
    JOIN pg_roles grantee ON grantee.oid = acl.grantee
    WHERE n.nspname = current_schema()
      AND c.relname = 'workflow_run'
      AND acl.privilege_type = 'SELECT'
      AND acl.grantee <> 0
  LOOP
    EXECUTE format('GRANT SELECT ON %I.work_item TO %I', current_schema(), reader);
  END LOOP;
END
$$;
