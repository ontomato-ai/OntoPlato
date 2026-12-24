package io.ontomato.dataengine.applications;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectReader;
import com.fasterxml.jackson.databind.json.JsonMapper;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import java.io.IOException;
import java.util.ArrayList;
import org.springframework.beans.factory.InitializingBean;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.context.annotation.DependsOn;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.core.io.Resource;
import org.springframework.core.io.support.PathMatchingResourcePatternResolver;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
@DependsOn("jdbcInitDb")
public class ApplicationCatalogUpgrade implements InitializingBean {
    private final JdbcTemplate db;
    public ApplicationCatalogUpgrade(JdbcTemplate db) { this.db = db; }
    public void afterPropertiesSet() {
        db.execute("""
            CREATE TABLE IF NOT EXISTS sys_application(id varchar(128) PRIMARY KEY,names jsonb NOT NULL,
                entry_path text NOT NULL,sort integer NOT NULL,groups jsonb NOT NULL,updated_at timestamptz NOT NULL);
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS domain_id varchar(128);
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS owner_service varchar(64);
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS owner_user_id varchar(128);
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS coauthor_ids jsonb NOT NULL DEFAULT '[]'::jsonb;
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS kind varchar(16);
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS descriptions jsonb;
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS icon varchar(64);
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS rail varchar(16);
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS category varchar(16) NOT NULL DEFAULT 'business';
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS entry jsonb;
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS schedule_adapter varchar(64);
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS release_id varchar(128);
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS panel_uses jsonb NOT NULL DEFAULT '[]'::jsonb;
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS panel_settings jsonb NOT NULL DEFAULT '{}'::jsonb;
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS allow_standalone boolean NOT NULL DEFAULT true;
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS allow_sharing boolean NOT NULL DEFAULT false;
            ALTER TABLE sys_application ADD COLUMN IF NOT EXISTS include_platform_agents_in_chat boolean;
            ALTER TABLE sys_application DROP COLUMN IF EXISTS page_skills;
            """);
        db.execute("""
            UPDATE sys_application AS app SET panel_uses = (
                SELECT jsonb_agg(
                    CASE WHEN use_item ? 'defaultAgentId' THEN (use_item - 'defaultAgentId') ||
                        CASE WHEN use_item ? 'defaultAgent' OR use_item->>'defaultAgentId' IS NULL THEN '{}'::jsonb
                            ELSE jsonb_build_object('defaultAgent', jsonb_build_object('kind', 'id', 'id', use_item->>'defaultAgentId'))
                        END
                    ELSE use_item END ORDER BY position)
                FROM jsonb_array_elements(app.panel_uses) WITH ORDINALITY AS uses(use_item, position)
            ) WHERE app.panel_uses @? '$[*].defaultAgentId';
            """);
        // Historical entries had no entry key; bind them to the stable main key.
        db.update("""
            UPDATE sys_application
            SET entry = entry || jsonb_build_object('entryKey', ?::text)
            WHERE kind IS NOT NULL AND entry IS NOT NULL
              AND entry->>'entryKey' IS NULL AND entry->>'renderer' IS DISTINCT FROM 'panels'
              AND panel_uses = '[]'::jsonb
            """, ApplicationCatalog.LEGACY_ENTRY_KEY);
        // Promote a confirmed legacy Metron product row (domain-scoped or older global row)
        // to built-in ownership so startup builtin reconciliation updates it instead of failing.
        int promotedMetron = db.update("""
            UPDATE sys_application
            SET domain_id = NULL,
                owner_service = 'data-engine',
                owner_user_id = NULL,
                kind = 'native'
            WHERE id = 'app-datagov-workbench'
              AND owner_service = 'workbench'
              AND kind = 'product'
              AND entry_path = '/applications/app-datagov-workbench'
            """);
        if (promotedMetron > 0) {
            db.execute("""
                DO $$
                BEGIN
                  IF to_regclass('public.object_policy_grant') IS NOT NULL THEN
                    DELETE FROM object_policy_grant
                    WHERE target_kind = 'ENTRY' AND target_key = 'app-datagov-workbench/datagov-overview';
                  END IF;
                END $$;
                """);
        }

    }
    @Component("applicationBuiltins")
    @DependsOn("applicationCatalogUpgrade")
    @Order(Ordered.HIGHEST_PRECEDENCE + 2)
    public static class Builtins implements ApplicationRunner {
        private static final ObjectReader DECLARATIONS = JsonMapper.builder()
            .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .disable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES)
            .build().readerFor(ApplicationCatalog.Builtin.class);

        private final ApplicationCatalog catalog;
        private final ApplicationEntryPolicies entryPolicies;

        @Autowired
        public Builtins(ApplicationCatalog catalog, ApplicationEntryPolicies entryPolicies) {
            this.catalog = catalog;
            this.entryPolicies = entryPolicies;
        }

        public Builtins(ApplicationCatalog catalog) {
            this(catalog, null);
        }

        @Override
        public void run(ApplicationArguments args) throws IOException {
            reconcile();
        }

        public void reconcileCatalog() throws IOException {
            var declarations = new ArrayList<ApplicationCatalog.Builtin>();
            for (var resource : new PathMatchingResourcePatternResolver().getResources("classpath*:applications/*.json"))
                declarations.add(readDeclaration(resource));
            catalog.reconcileBuiltins("data-engine", declarations);
        }

        public void reconcile() throws IOException {
            reconcileCatalog();
            if (entryPolicies != null) {
                entryPolicies.reconcileBuiltinEntryDependencies();
            }
        }

        static ApplicationCatalog.Builtin readDeclaration(Resource resource) throws IOException {
            try {
                return DECLARATIONS.readValue(resource.getInputStream());
            } catch (JsonProcessingException error) {
                throw new IOException(resource.getDescription() + ": " + error.getOriginalMessage(), error);
            }
        }
    }
}
