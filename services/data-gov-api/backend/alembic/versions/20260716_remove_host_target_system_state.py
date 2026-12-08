"""move target-system ownership to the data-sync plugin

Revision ID: 20260716_remove_host_targets
Revises: 20260715_doc_chunks_nullable_ds
Create Date: 2026-07-16 14:10:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260716_remove_host_targets"
down_revision = "20260715_doc_chunks_nullable_ds"
branch_labels = None
depends_on = None


def _scalar(sql: str) -> int:
    return int(op.get_bind().execute(sa.text(sql)).scalar() or 0)


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("CREATE SCHEMA IF NOT EXISTS data_sync"))
    bind.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS data_sync.publish_targets (
          id bigserial PRIMARY KEY,
          project_id bigint NOT NULL,
          target_key text NOT NULL,
          name text NOT NULL,
          target_type text NOT NULL,
          endpoint text NOT NULL,
          auth_type text NOT NULL,
          auth_config text NOT NULL DEFAULT '{}',
          config text NOT NULL DEFAULT '{}',
          is_primary integer NOT NULL DEFAULT 0,
          is_active integer NOT NULL DEFAULT 1,
          last_test_status text DEFAULT 'unknown',
          created_at text NOT NULL,
          updated_at text NOT NULL,
          UNIQUE(project_id,target_key)
        )
    """))
    bind.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS data_sync.namespaces (
          id bigserial PRIMARY KEY,
          project_id bigint NOT NULL,
          name text NOT NULL,
          display_name text,
          description text,
          target_id bigint,
          is_default integer NOT NULL DEFAULT 0,
          is_active integer NOT NULL DEFAULT 1,
          config text NOT NULL DEFAULT '{}',
          created_at text NOT NULL,
          updated_at text NOT NULL,
          UNIQUE(project_id,name)
        )
    """))

    has_legacy_targets = bind.execute(sa.text("SELECT to_regclass('public.publish_targets')")).scalar() is not None
    has_legacy_namespaces = bind.execute(sa.text("SELECT to_regclass('public.m3_namespaces')")).scalar() is not None
    if has_legacy_targets:
        legacy_count = _scalar("SELECT count(*) FROM public.publish_targets")
        bind.execute(sa.text("""
        INSERT INTO data_sync.publish_targets
        (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,
         is_primary,is_active,last_test_status,created_at,updated_at)
        SELECT project_id,target_key,name,target_type,endpoint,auth_type,
               COALESCE(auth_config, '{}'::json)::text,
               COALESCE(config, '{}'::json)::text,
               CASE WHEN is_primary THEN 1 ELSE 0 END,
               CASE WHEN is_active THEN 1 ELSE 0 END,
               last_test_status,
               COALESCE(created_at, now())::text,
               COALESCE(updated_at, now())::text
        FROM public.publish_targets
        ON CONFLICT (project_id,target_key) DO NOTHING
        """))
        plugin_count = _scalar("""
        SELECT count(*)
        FROM public.publish_targets legacy
        WHERE EXISTS (
            SELECT 1 FROM data_sync.publish_targets plugin
            WHERE plugin.project_id=legacy.project_id AND plugin.target_key=legacy.target_key
        )
        """)
        if plugin_count != legacy_count:
            raise RuntimeError(
                f"主服务目标配置迁移校验失败: legacy_count={legacy_count}, plugin_count={plugin_count}"
            )

    if has_legacy_namespaces:
        if has_legacy_targets:
            bind.execute(sa.text("""
        INSERT INTO data_sync.namespaces
        (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
        SELECT ns.project_id,ns.name,ns.display_name,ns.description,plugin.id,
               CASE WHEN ns.is_default THEN 1 ELSE 0 END,
               CASE WHEN ns.is_active THEN 1 ELSE 0 END,
               COALESCE(ns.config, '{}'::json)::text,
               COALESCE(ns.created_at, now())::text,
               COALESCE(ns.updated_at, now())::text
        FROM public.m3_namespaces ns
        LEFT JOIN public.publish_targets legacy ON legacy.id=ns.target_id
        LEFT JOIN data_sync.publish_targets plugin
          ON plugin.project_id=legacy.project_id AND plugin.target_key=legacy.target_key
        ON CONFLICT (project_id,name) DO NOTHING
            """))
        else:
            bind.execute(sa.text("""
                INSERT INTO data_sync.namespaces
                (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
                SELECT project_id,name,display_name,description,NULL,
                       CASE WHEN is_default THEN 1 ELSE 0 END,
                       CASE WHEN is_active THEN 1 ELSE 0 END,
                       COALESCE(config, '{}'::json)::text,
                       COALESCE(created_at, now())::text,
                       COALESCE(updated_at, now())::text
                FROM public.m3_namespaces
                ON CONFLICT (project_id,name) DO NOTHING
            """))
        legacy_namespace_count = _scalar("SELECT count(*) FROM public.m3_namespaces")
        plugin_namespace_count = _scalar("""
        SELECT count(*)
        FROM public.m3_namespaces legacy
        WHERE EXISTS (
            SELECT 1 FROM data_sync.namespaces plugin
            WHERE plugin.project_id=legacy.project_id AND plugin.name=legacy.name
        )
        """)
        if plugin_namespace_count != legacy_namespace_count:
            raise RuntimeError(
                "主服务命名空间迁移校验失败: "
                f"legacy_count={legacy_namespace_count}, plugin_count={plugin_namespace_count}"
            )

    bind.execute(sa.text("""
        DO $$
        DECLARE item record;
        BEGIN
          FOR item IN
            SELECT conrelid::regclass AS relation_name, conname
            FROM pg_constraint
            WHERE contype='f'
              AND confrelid IN (
                SELECT cls.oid
                FROM pg_class cls
                JOIN pg_namespace ns ON ns.oid=cls.relnamespace
                WHERE ns.nspname='public' AND cls.relname IN ('publish_targets','m3_namespaces')
              )
          LOOP
            EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', item.relation_name, item.conname);
          END LOOP;
        END $$;
    """))
    bind.execute(sa.text("DROP TABLE IF EXISTS public.m3_namespaces"))
    bind.execute(sa.text("DROP TABLE IF EXISTS public.publish_targets"))


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS publish_targets (
          id serial PRIMARY KEY,
          project_id integer NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          target_key varchar(100) NOT NULL,
          name varchar(200) NOT NULL,
          target_type varchar(50) NOT NULL,
          endpoint varchar(1000) NOT NULL,
          auth_type varchar(50) NOT NULL DEFAULT 'basic',
          auth_config json NOT NULL DEFAULT '{}'::json,
          config json NOT NULL DEFAULT '{}'::json,
          is_primary boolean DEFAULT false,
          is_active boolean DEFAULT true,
          last_test_status varchar(50),
          last_tested_at timestamp,
          created_by integer REFERENCES users(id) ON DELETE SET NULL,
          updated_by integer REFERENCES users(id) ON DELETE SET NULL,
          created_at timestamp DEFAULT now(),
          updated_at timestamp DEFAULT now(),
          UNIQUE(project_id,target_key)
        )
    """))
    bind.execute(sa.text("""
        INSERT INTO publish_targets
        (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,
         is_primary,is_active,last_test_status,created_at,updated_at)
        SELECT plugin.project_id,plugin.target_key,plugin.name,plugin.target_type,plugin.endpoint,plugin.auth_type,
               COALESCE(NULLIF(plugin.auth_config,''),'{}')::json,
               COALESCE(NULLIF(plugin.config,''),'{}')::json,
               plugin.is_primary=1,plugin.is_active=1,plugin.last_test_status,
               NULLIF(plugin.created_at,'')::timestamp,NULLIF(plugin.updated_at,'')::timestamp
        FROM data_sync.publish_targets plugin
        JOIN projects project ON project.id=plugin.project_id
        ON CONFLICT (project_id,target_key) DO NOTHING
    """))
    bind.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS m3_namespaces (
          id serial PRIMARY KEY,
          project_id integer NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          name varchar(100) NOT NULL,
          display_name varchar(200),
          description text,
          target_id integer REFERENCES publish_targets(id) ON DELETE SET NULL,
          is_default boolean DEFAULT false,
          is_active boolean DEFAULT true,
          config json NOT NULL DEFAULT '{}'::json,
          created_by integer REFERENCES users(id) ON DELETE SET NULL,
          created_at timestamp DEFAULT now(),
          updated_at timestamp DEFAULT now(),
          UNIQUE(project_id,name)
        )
    """))
    bind.execute(sa.text("""
        INSERT INTO m3_namespaces
        (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
        SELECT ns.project_id,ns.name,ns.display_name,ns.description,host_target.id,
               ns.is_default=1,ns.is_active=1,
               COALESCE(NULLIF(ns.config,''),'{}')::json,
               NULLIF(ns.created_at,'')::timestamp,NULLIF(ns.updated_at,'')::timestamp
        FROM data_sync.namespaces ns
        JOIN projects project ON project.id=ns.project_id
        LEFT JOIN data_sync.publish_targets plugin_target ON plugin_target.id=ns.target_id
        LEFT JOIN publish_targets host_target
          ON host_target.project_id=plugin_target.project_id AND host_target.target_key=plugin_target.target_key
        ON CONFLICT (project_id,name) DO NOTHING
    """))
