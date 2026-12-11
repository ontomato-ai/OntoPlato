package io.ontomato.dataengine.productstorage;

import jakarta.annotation.PostConstruct;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
@DependsOn("jdbcInitDb")
class GovernedProductStorageSchema {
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
        db.execute("""
                CREATE INDEX IF NOT EXISTS governed_product_reference_target_idx
                ON governed_product_reference (domain_id, target_kind, target_id, source_kind, source_id)
                """);
        db.execute("""
                CREATE INDEX IF NOT EXISTS governed_product_reference_global_target_idx
                ON governed_product_reference (target_kind, target_id, domain_id, source_kind, source_id)
                """);
    }
}
