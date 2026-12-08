BEGIN;
ALTER VIEW public.data_sync_source_rows_v1 RENAME TO data_sync_source_rows_v1_before_r62;
CREATE VIEW public.data_sync_source_rows_v1 AS
SELECT * FROM public.data_sync_source_rows_v1_before_r62
UNION ALL
SELECT 82::bigint, 901::bigint, 'probe_customer', i::bigint,
       jsonb_build_object('customer_id', 'Z-' || i, 'name', ' Bulk ' || i || ' ')
FROM generate_series(1, 50000) AS f(i);
COMMIT;
