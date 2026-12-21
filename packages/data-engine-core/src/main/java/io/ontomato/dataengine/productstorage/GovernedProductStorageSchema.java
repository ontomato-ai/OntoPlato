package io.ontomato.dataengine.productstorage;

import jakarta.annotation.PostConstruct;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
@DependsOn("jdbcInitDb")
public class GovernedProductStorageSchema {
    private final JdbcTemplate db;

    GovernedProductStorageSchema(JdbcTemplate db) {
        this.db = db;
    }

    @PostConstruct
    void createTables() {
        ensureTables(db);
    }

    public static void ensureTables(JdbcTemplate db) {
        db.execute("""
                CREATE TABLE IF NOT EXISTS governed_product_object (
                    domain_id varchar(64) NOT NULL REFERENCES sys_domain(id) ON DELETE CASCADE,
                    kind varchar(32) NOT NULL,
                    id text NOT NULL,
                    owner_id text,
                    coauthor_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
                    owner_app_id text,
                    name text NOT NULL DEFAULT '',
                    status varchar(32) NOT NULL DEFAULT 'ACTIVE',
                    revision integer NOT NULL DEFAULT 1,
                    definition jsonb NOT NULL,
                    created_at timestamptz NOT NULL DEFAULT now(),
                    updated_at timestamptz NOT NULL DEFAULT now(),
                    PRIMARY KEY (domain_id, kind, id)
                )
                """);
        db.execute("ALTER TABLE governed_product_object ALTER COLUMN owner_id DROP NOT NULL");
        db.execute("ALTER TABLE governed_product_object ADD COLUMN IF NOT EXISTS coauthor_ids jsonb NOT NULL DEFAULT '[]'::jsonb");
        db.execute("ALTER TABLE governed_product_object ADD COLUMN IF NOT EXISTS owner_app_id text");
        db.execute("""
                DO $$ BEGIN
                    ALTER TABLE governed_product_object ADD COLUMN IF NOT EXISTS scope VARCHAR(16) NOT NULL DEFAULT 'domain';
                    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                        WHERE conrelid = 'governed_product_object'::regclass AND conname = 'governed_product_object_scope_check') THEN
                        ALTER TABLE governed_product_object ADD CONSTRAINT governed_product_object_scope_check
                            CHECK (scope IN ('domain', 'personal')),
                            ADD CONSTRAINT governed_product_object_personal_check
                            CHECK (scope = 'domain' OR (kind IN ('PANEL', 'PROJECTION') AND owner_id IS NOT NULL AND owner_id <> '' AND owner_app_id IS NULL AND coauthor_ids = '[]'::jsonb));
                    END IF;
                END $$;
                """);
        db.execute("""
                CREATE INDEX IF NOT EXISTS governed_product_object_personal_idx
                    ON governed_product_object (domain_id, owner_id, kind, updated_at DESC, id DESC) WHERE scope = 'personal'
                """);
        db.execute("""
                CREATE INDEX IF NOT EXISTS governed_product_object_domain_owner_app_idx
                ON governed_product_object (domain_id, owner_app_id) WHERE owner_app_id IS NOT NULL
                """);
        db.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS governed_product_object_shared_id_uidx
                ON governed_product_object (domain_id, id) WHERE kind IN ('PANEL', 'PROJECTION', 'COMPONENT')
                """);
        db.execute("""
                CREATE INDEX IF NOT EXISTS governed_product_object_domain_kind_updated_idx
                ON governed_product_object (domain_id, kind, updated_at DESC, id DESC)
                """);
        db.execute("""
                CREATE INDEX IF NOT EXISTS governed_product_object_domain_kind_name_idx
                ON governed_product_object (domain_id, kind, lower(name), id)
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS governed_product_reference (
                    domain_id varchar(64) NOT NULL REFERENCES sys_domain(id) ON DELETE CASCADE,
                    source_kind varchar(32) NOT NULL,
                    source_id text NOT NULL,
                    target_kind varchar(32) NOT NULL,
                    target_id text NOT NULL,
                    usage varchar(64) NOT NULL,
                    PRIMARY KEY (domain_id, source_kind, source_id, target_kind, target_id, usage),
                    FOREIGN KEY (domain_id, source_kind, source_id)
                        REFERENCES governed_product_object (domain_id, kind, id) ON DELETE CASCADE
                )
                """);
        db.update("DELETE FROM governed_product_reference WHERE target_kind = 'DASHBOARD_CARD'");
        db.execute("""
                CREATE INDEX IF NOT EXISTS governed_product_reference_target_idx
                ON governed_product_reference (domain_id, target_kind, target_id, source_kind, source_id)
                """);
        db.execute("""
                CREATE INDEX IF NOT EXISTS governed_product_reference_global_target_idx
                ON governed_product_reference (target_kind, target_id, domain_id, source_kind, source_id)
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS domain_component_package (
                    domain_id varchar(64) NOT NULL REFERENCES sys_domain(id) ON DELETE CASCADE,
                    name text NOT NULL,
                    version text NOT NULL,
                    digest varchar(64) NOT NULL,
                    release jsonb NOT NULL,
                    created_at timestamptz NOT NULL DEFAULT now(),
                    updated_at timestamptz NOT NULL DEFAULT now(),
                    PRIMARY KEY (domain_id, name)
                )
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS domain_component_package_file (
                    domain_id varchar(64) NOT NULL REFERENCES sys_domain(id) ON DELETE CASCADE,
                    package_name text NOT NULL,
                    path text NOT NULL,
                    content bytea NOT NULL,
                    PRIMARY KEY (domain_id, package_name, path),
                    FOREIGN KEY (domain_id, package_name)
                        REFERENCES domain_component_package (domain_id, name) ON DELETE CASCADE
                )
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS domain_component_package_member (
                    domain_id varchar(64) NOT NULL REFERENCES sys_domain(id) ON DELETE CASCADE,
                    package_name text NOT NULL,
                    kind varchar(32) NOT NULL DEFAULT 'COMPONENT' CHECK (kind = 'COMPONENT'),
                    component_id text NOT NULL,
                    declaration_id text NOT NULL,
                    files jsonb NOT NULL,
                    PRIMARY KEY (domain_id, component_id),
                    FOREIGN KEY (domain_id, package_name)
                        REFERENCES domain_component_package (domain_id, name) ON DELETE CASCADE,
                    FOREIGN KEY (domain_id, kind, component_id)
                        REFERENCES governed_product_object (domain_id, kind, id) ON DELETE CASCADE
                )
                """);
        db.execute("""
                CREATE INDEX IF NOT EXISTS domain_component_package_member_package_idx
                ON domain_component_package_member (domain_id, package_name, component_id)
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS platform_component_package (
                    name text PRIMARY KEY,
                    version text NOT NULL,
                    digest varchar(64) NOT NULL,
                    release jsonb NOT NULL,
                    created_at timestamptz NOT NULL DEFAULT now(),
                    updated_at timestamptz NOT NULL DEFAULT now()
                )
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS platform_component_package_member (
                    package_name text NOT NULL REFERENCES platform_component_package(name) ON DELETE CASCADE,
                    component_id text PRIMARY KEY
                )
                """);
        db.execute("""
                CREATE INDEX IF NOT EXISTS platform_component_package_member_package_idx
                ON platform_component_package_member (package_name, component_id)
                """);
        db.execute("""
                CREATE TABLE IF NOT EXISTS market_installation (
                    instance_id uuid PRIMARY KEY,
                    domain_id varchar(64) REFERENCES sys_domain(id),
                    facts jsonb NOT NULL
                )
                """);
        db.execute("""
                CREATE INDEX IF NOT EXISTS market_installation_domain_idx
                ON market_installation (domain_id)
                """);
    }
}
