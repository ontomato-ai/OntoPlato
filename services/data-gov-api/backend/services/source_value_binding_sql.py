"""Immutable source-DB JSON text conversion, shared by bootstrap and Alembic."""

DATA_SYNC_TRY_JSONB_SQL = r"""
CREATE OR REPLACE FUNCTION public.data_sync_try_jsonb(value text)
RETURNS jsonb
LANGUAGE plpgsql
IMMUTABLE STRICT PARALLEL SAFE SECURITY INVOKER
COST 1
SET search_path = pg_catalog
AS $function$
BEGIN
    RETURN value::jsonb;
EXCEPTION WHEN data_exception THEN
    RETURN to_jsonb(value);
END;
$function$;
REVOKE ALL ON FUNCTION public.data_sync_try_jsonb(text) FROM PUBLIC;
DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datagov_sync_reader') THEN
        GRANT EXECUTE ON FUNCTION public.data_sync_try_jsonb(text) TO datagov_sync_reader;
    END IF;
END;
$grant$;
"""
