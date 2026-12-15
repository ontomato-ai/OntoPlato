"""仅按来源类型声明恢复 SQL 关联键，不将普通数字文本猜成数值。"""
DATA_SYNC_TYPED_JSON_SQL = r"""
CREATE OR REPLACE FUNCTION public.data_sync_typed_json(payload jsonb, source_ref jsonb)
RETURNS jsonb LANGUAGE plpgsql IMMUTABLE SECURITY INVOKER
SET search_path = pg_catalog AS $function$
DECLARE entry record; tokens text[]; result jsonb := payload;
BEGIN
  IF source_ref #>> '{typed_values,contract}' IS DISTINCT FROM 'typed-values/v1' THEN
    RETURN payload;
  END IF;
  FOR entry IN SELECT key,value FROM jsonb_each_text(source_ref #> '{typed_values,types}') LOOP
    IF entry.value IN ('decimal','integer') THEN
      SELECT array_agg(replace(replace(token,'~1','/'),'~0','~') ORDER BY ordinal)
        INTO tokens FROM unnest(string_to_array(substr(entry.key,2),'/')) WITH ORDINALITY AS p(token,ordinal);
      result := jsonb_set(result,tokens,to_jsonb((payload #>> tokens)::numeric),false);
    END IF;
  END LOOP;
  RETURN result;
END;
$function$;
REVOKE ALL ON FUNCTION public.data_sync_typed_json(jsonb,jsonb) FROM PUBLIC;
DO $grant$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='datagov_sync_reader') THEN
    GRANT EXECUTE ON FUNCTION public.data_sync_typed_json(jsonb,jsonb) TO datagov_sync_reader;
  END IF;
END;
$grant$;
"""
