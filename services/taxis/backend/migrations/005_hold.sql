ALTER TABLE work ADD COLUMN held boolean NOT NULL DEFAULT false;
CREATE OR REPLACE VIEW taxis_work_v1 AS
 SELECT id::varchar,project_id::varchar,work_key,status,held::int AS held FROM work;
