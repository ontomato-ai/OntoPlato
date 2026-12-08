"""remove legacy host-owned M3 configuration and job tables

Revision ID: 20260716_remove_host_m3_legacy
Revises: 20260716_remove_host_targets
Create Date: 2026-07-16 23:30:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260716_remove_host_m3_legacy"
down_revision = "20260716_remove_host_targets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    has_configs = bind.execute(sa.text("SELECT to_regclass('public.m3_configs')")).scalar() is not None
    if has_configs:
        if bind.execute(sa.text("SELECT to_regclass('data_sync.publish_targets')")).scalar() is None:
            raise RuntimeError("data_sync.publish_targets 不存在，不能迁移旧 M3 配置")
        bind.execute(sa.text("""
            INSERT INTO data_sync.publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,
             is_primary,is_active,last_test_status,created_at,updated_at)
            SELECT config.project_id,
                   'legacy_m3_config_' || config.id,
                   COALESCE(NULLIF(config.name,''), 'M3'),
                   'm3',config.endpoint,'basic',
                   jsonb_build_object(
                     'username',COALESCE(config.username,''),
                     'password_encrypted',COALESCE(config.password_encrypted,'')
                   )::text,
                   jsonb_build_object('company',COALESCE(config.company,''))::text,
                   CASE WHEN row_number() OVER (PARTITION BY config.project_id ORDER BY config.id)=1 THEN 1 ELSE 0 END,
                   CASE WHEN config.is_active THEN 1 ELSE 0 END,
                   'unknown',
                   COALESCE(config.created_at,now())::text,
                   COALESCE(config.updated_at,now())::text
            FROM public.m3_configs config
            ON CONFLICT (project_id,target_key) DO NOTHING
        """))
        legacy_count = int(bind.execute(sa.text("SELECT count(*) FROM public.m3_configs")).scalar() or 0)
        migrated_count = int(bind.execute(sa.text("""
            SELECT count(*) FROM public.m3_configs config
            WHERE EXISTS (
              SELECT 1 FROM data_sync.publish_targets target
              WHERE target.project_id=config.project_id
                AND target.target_key='legacy_m3_config_' || config.id
            )
        """)).scalar() or 0)
        if legacy_count != migrated_count:
            raise RuntimeError(
                f"旧 M3 配置迁移校验失败: legacy_count={legacy_count}, migrated_count={migrated_count}"
            )
    bind.execute(sa.text("DROP TABLE IF EXISTS public.m3_sync_logs"))
    bind.execute(sa.text("DROP TABLE IF EXISTS public.m3_sync_jobs"))
    bind.execute(sa.text("DROP TABLE IF EXISTS public.m3_configs"))


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.m3_configs (
          id serial PRIMARY KEY,
          project_id integer NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
          name varchar(100) NOT NULL,
          endpoint varchar(500) NOT NULL,
          company varchar(100) NOT NULL,
          username varchar(100) NOT NULL,
          password_encrypted text NOT NULL,
          is_active boolean DEFAULT true,
          created_at timestamp DEFAULT now(),
          updated_at timestamp DEFAULT now(),
          UNIQUE(project_id)
        )
    """))
    bind.execute(sa.text("""
        INSERT INTO public.m3_configs
        (project_id,name,endpoint,company,username,password_encrypted,is_active,created_at,updated_at)
        SELECT target.project_id,target.name,target.endpoint,
               COALESCE(NULLIF(target.config,'')::jsonb->>'company',''),
               COALESCE(NULLIF(target.auth_config,'')::jsonb->>'username',''),
               COALESCE(NULLIF(target.auth_config,'')::jsonb->>'password_encrypted',''),
               target.is_active=1,
               NULLIF(target.created_at,'')::timestamp,
               NULLIF(target.updated_at,'')::timestamp
        FROM data_sync.publish_targets target
        JOIN public.projects project ON project.id=target.project_id
        WHERE target.target_key LIKE 'legacy_m3_config_%'
        ON CONFLICT (project_id) DO NOTHING
    """))
    bind.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.m3_sync_jobs (
          id serial PRIMARY KEY,
          task_id varchar(64) NOT NULL UNIQUE,
          project_id integer NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
          m3_endpoint varchar(500) NOT NULL,
          m3_company varchar(100) NOT NULL,
          m3_username varchar(100) NOT NULL,
          m3_namespace varchar(100),
          files json NOT NULL DEFAULT '[]'::json,
          worker_count integer,
          batch_size integer,
          status varchar(50),
          progress integer,
          current_step varchar(100),
          total_files integer,
          processed_files integer,
          total_statements integer,
          processed_statements integer,
          failed_statements integer,
          file_stats json,
          error_message text,
          logs json,
          started_at timestamp,
          completed_at timestamp,
          created_at timestamp DEFAULT now(),
          updated_at timestamp DEFAULT now()
        )
    """))
    bind.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS public.m3_sync_logs (
          id serial PRIMARY KEY,
          task_id varchar(64) NOT NULL REFERENCES public.m3_sync_jobs(task_id) ON DELETE CASCADE,
          level varchar(20),
          message text,
          created_at timestamp DEFAULT now()
        )
    """))
