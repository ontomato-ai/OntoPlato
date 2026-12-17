package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

class EpistemeStorePostgresTest extends PostgresTestDatabase {
    @Test void migratesAttributeDocumentBindingsFromClassScopeToPerInstanceKeys() {
        String domain = "episteme-binding-instance-" + UUID.randomUUID();
        var ontology = mock(AdminService.class);
        var configs = mock(BusinessConfigService.class);
        var configuration = new BusinessConfig();
        when(configs.get(domain)).thenReturn(configuration);
        var rule = JSONObject.of("classDefs", new JSONArray(), "classList", new JSONArray(), "relationshipDefs", new JSONObject());
        when(ontology.getPrettyJSONRule(domain)).thenReturn(rule);
        doAnswer(call -> { configuration.setEpisteme(call.getArgument(0)); return null; })
            .when(configs).setEpisteme(any(), eq(domain));
        var schema = new EpistemeSchema(jdbc, ontology, configs);
        String binding = EpistemeSchema.table(domain, "episteme_attribute_document_binding");
        try {
            schema.install(domain);
            jdbc.execute("ALTER TABLE " + binding + " DROP CONSTRAINT episteme_attribute_document_binding_pkey, DROP COLUMN object_id");
            jdbc.execute("ALTER TABLE " + binding + " ADD PRIMARY KEY (class_name,attribute_name)");
            jdbc.update("INSERT INTO " + binding + " (class_name,attribute_name,document_id,space_id,created_by) VALUES (?,?,?,?,?)",
                "Customer", "profile", "legacy-doc", "space", "user");

            assertTrue(schema.inspectDrift(domain).needsInstall());
            assertTrue(schema.inspectDrift(domain).newlyAddedColumnsByTable().containsKey("episteme_attribute_document_binding"));
            schema.install(domain);
            assertFalse(schema.inspectDrift(domain).needsInstall());
            assertEquals("", jdbc.queryForObject("SELECT object_id FROM " + binding + " WHERE class_name='Customer'", String.class));

            jdbc.update("INSERT INTO " + binding + " (class_name,object_id,attribute_name,document_id,space_id,created_by) VALUES (?,?,?,?,?,?)",
                "Customer", "customer-a", "profile", "customer-a-doc", "space", "user");
            jdbc.update("INSERT INTO " + binding + " (class_name,object_id,attribute_name,document_id,space_id,created_by) VALUES (?,?,?,?,?,?)",
                "Customer", "customer-b", "profile", "customer-b-doc", "space", "user");
            assertEquals("customer-a-doc", jdbc.queryForObject("SELECT document_id FROM " + binding
                + " WHERE class_name='Customer' AND object_id='customer-a' AND attribute_name='profile'", String.class));
            assertEquals("customer-b-doc", jdbc.queryForObject("SELECT document_id FROM " + binding
                + " WHERE class_name='Customer' AND object_id='customer-b' AND attribute_name='profile'", String.class));
        } finally {
            jdbc.execute("DROP SCHEMA IF EXISTS \"" + EpistemeSchema.schema(domain) + "\" CASCADE");
        }
    }

    @Test void replacesLegacyFileHashUniquenessWithoutDiscardingExistingVersions() {
        String domain = "episteme-chunking-" + UUID.randomUUID();
        var ontology = mock(AdminService.class);
        var configs = mock(BusinessConfigService.class);
        var configuration = new BusinessConfig();
        when(configs.get(domain)).thenReturn(configuration);
        var rule = new JSONObject();
        when(ontology.getPrettyJSONRule(domain)).thenReturn(rule);
        doAnswer(call -> { configuration.setEpisteme(call.getArgument(0)); return null; })
            .when(configs).setEpisteme(any(), eq(domain));
        var schema = new EpistemeSchema(jdbc, ontology, configs);
        String version = EpistemeSchema.table(domain, "episteme_version");
        String schemaName = EpistemeSchema.schema(domain);
        try {
            schema.install(domain);
            jdbc.execute("DROP INDEX " + schemaName + ".episteme_version_chunking_hash");
            jdbc.execute("CREATE UNIQUE INDEX episteme_version_hash ON " + version + " (document_id,file_hash)");
            jdbc.update("INSERT INTO " + version + " (id,document_id,file_hash) VALUES (?,?,?)", "v1", "doc", "same-source");

            assertTrue(schema.inspectDrift(domain).needsInstall());
            schema.install(domain);
            String settings = JSONObject.of("maxLength", 500, "overlap", 50, "strategy", "parent-child").toJSONString();
            jdbc.update("INSERT INTO " + version + " (id,document_id,file_hash,chunking_json) VALUES (?,?,?,?)",
                "v2", "doc", "same-source", settings);
            assertThrows(org.springframework.dao.DuplicateKeyException.class,
                () -> jdbc.update("INSERT INTO " + version + " (id,document_id,file_hash,chunking_json) VALUES (?,?,?,?)",
                    "duplicate", "doc", "same-source", settings));
            assertEquals(List.of("v1", "v2"), jdbc.queryForList("SELECT id FROM " + version + " ORDER BY id", String.class));
        } finally {
            jdbc.execute("DROP SCHEMA IF EXISTS " + schemaName + " CASCADE");
        }
    }

    @Test void defaultSpaceIsIdempotentAndPreservesExistingContentAndOwnership() {
        String domain = "episteme-bootstrap-" + UUID.randomUUID();
        var ontology = mock(AdminService.class);
        var configs = mock(BusinessConfigService.class);
        when(configs.get(domain)).thenReturn(new BusinessConfig());
        when(ontology.getPrettyJSONRule(domain)).thenReturn(new JSONObject());
        var schema = new EpistemeSchema(jdbc, ontology, configs);
        try {
            schema.install(domain);
            schema.initializeDefaultSpace(domain, "admin-1");
            var before = jdbc.queryForMap("SELECT * FROM " + EpistemeSchema.table(domain, "episteme_space"));
            schema.initializeDefaultSpace(domain, "admin-2");
            assertEquals(List.of(before), jdbc.queryForList("SELECT * FROM " + EpistemeSchema.table(domain, "episteme_space")));

            jdbc.update("DELETE FROM " + EpistemeSchema.table(domain, "episteme_space"));
            jdbc.update("INSERT INTO " + EpistemeSchema.table(domain, "episteme_space")
                    + " (id,title,owner_id,labels,state) VALUES ('custom','Custom','owner','[]','active')");
            schema.initializeDefaultSpace(domain, "admin-1");
            assertEquals(List.of("custom"), jdbc.queryForList("SELECT id FROM "
                    + EpistemeSchema.table(domain, "episteme_space"), String.class));
        } finally {
            jdbc.execute("DROP SCHEMA IF EXISTS \"" + EpistemeSchema.schema(domain) + "\" CASCADE");
        }
    }

    @Test void immutableVersionsIdempotentActionsAndAtomicPublication() {
        String domain = "episteme-test-" + UUID.randomUUID();
        var user = new QueryAccessService.GrantUser("owner", domain);
        var ontology = mock(AdminService.class);
        when(ontology.getPrettyJSONRule(domain)).thenReturn(JSONObject.of("classDefs", new JSONArray(), "classList", new JSONArray(), "relationshipDefs", new JSONObject()));
        var storedConfig = new BusinessConfig();
        storedConfig.setDataAdapter("postgresql");
        var configs = mock(BusinessConfigService.class);
        when(configs.get(domain)).thenReturn(storedConfig);
        doAnswer(call -> { storedConfig.setEpisteme(call.getArgument(0)); return null; })
                .when(configs).setEpisteme(any(), eq(domain));
        var schema = new EpistemeSchema(jdbc, ontology, configs);
        var authority = mock(EpistemeAuthority.class);
        var dao = mock(ActionDao.class); var functions = mock(FunctionDao.class);
        var definitions = new java.util.HashMap<String, Action>();
        when(dao.queryById(anyString())).thenAnswer(call -> {
            var action = definitions.get(call.getArgument(0));
            return action == null ? null : new Object[]{action, action.getFunction().getId()};
        });
        when(functions.queryById(anyString())).thenAnswer(call -> definitions.values().stream().map(Action::getFunction)
            .filter(function -> function.getId().equals(call.getArgument(0))).findFirst().orElse(null));
        when(dao.saveDraft(any(), any())).thenAnswer(call -> { Action action = call.getArgument(0); definitions.put(action.getId(), action); return action; });
        var actions = new EpistemeActions(jdbc, new DataSourceTransactionManager(dataSource), dao, functions, ontology, authority, mock(EpistemeReadService.class), mock(EpistemeExtraction.class));
        actions.setLangService((lang, key) -> key);
        try {
            schema.install(domain);
            assertEquals("postgresql", storedConfig.getDataAdapter());
            assertNull(storedConfig.getMultiDataSource());
            assertNotNull(storedConfig.getEpisteme());
            assertEquals(EpistemeSchema.schema(domain), storedConfig.getEpisteme().getSchema());
            verify(configs, never()).set(any(), anyString());
            actions.install(user);
            var space = write(actions, definitions, user, "save-space", JSONObject.of("title", "Maintenance"), "space");
            var upload = JSONObject.of("space_id", space.get("id"), "title", "Pump manual", "filename", "manual.txt", "bytes", Base64.getEncoder().encodeToString("Pump A".getBytes()));
            var registered = write(actions, definitions, user, "register", upload, "upload");
            assertEquals(registered, write(actions, definitions, user, "register", upload, "upload"));
            assertThrows(IllegalArgumentException.class, () -> write(actions, definitions, user, "register", JSONObject.of("different", true), "upload"));
            var document = registered.getString("document_id"); var version = registered.getString("version_id");
            var duplicate = new JSONObject(upload); duplicate.put("document_id", document);
            assertTrue(write(actions, definitions, user, "register", duplicate, "duplicate").getBooleanValue("duplicate"));
            assertEquals(1, jdbc.queryForObject("SELECT COUNT(*) FROM " + EpistemeSchema.table(domain, "episteme_version"), Integer.class));
            var passage = JSONObject.of("id", "p1", "text", "Pump A", "lineage_id", "lineage-1", "location", JSONObject.of("kind", "text", "start", 0, "end", 6));
            var parsed = JSONObject.of("document_id", document, "version_id", version, "parse_revision", 1, "parser_version", "test-1", "run_ref", UUID.randomUUID().toString(), "passages", JSONArray.of(passage));
            write(actions, definitions, user, "submit-parsed", parsed, "parse");
            var publish = JSONObject.of("document_id", document, "version_id", version, "revision", 0);
            assertThrows(IllegalArgumentException.class, () -> write(actions, definitions, user, "publish", publish, "premature-publish"));
            write(actions, definitions, user, "index", JSONObject.of("document_id", document, "version_id", version), "index");
            write(actions, definitions, user, "publish", publish, "publish");
            assertThrows(IllegalArgumentException.class, () -> write(actions, definitions, user, "publish", publish, "stale-publish"));
            var broken = new JSONObject(parsed); broken.put("parse_revision", 2); broken.put("passages", JSONArray.of(JSONObject.of("id", "p2", "text", "Partial"), passage));
            assertThrows(RuntimeException.class, () -> write(actions, definitions, user, "submit-parsed", broken, "bad-parse"));
            assertEquals(1, jdbc.queryForObject("SELECT COUNT(*) FROM " + EpistemeSchema.table(domain, "episteme_passage"), Integer.class));
            assertEquals(version, jdbc.queryForObject("SELECT current_version_id FROM " + EpistemeSchema.table(domain, "episteme_document") + " WHERE id=?", String.class, document));
            jdbc.update("INSERT INTO " + EpistemeSchema.table(domain, "episteme_extraction") + " (id,document_id,labels) VALUES (?,?,?)", "trace", document, "[]");
            write(actions, definitions, user, "save-space", JSONObject.of("id", space.get("id"), "title", "Protected space", "labels", List.of("restricted"), "revision", space.getIntValue("revision")), "protect-space");
            assertEquals("[\"restricted\"]", jdbc.queryForObject("SELECT labels FROM " + EpistemeSchema.table(domain, "episteme_passage") + " WHERE id='p1'", String.class));
            assertEquals("[\"restricted\"]", jdbc.queryForObject("SELECT labels FROM " + EpistemeSchema.table(domain, "episteme_extraction") + " WHERE id='trace'", String.class));
            assertThrows(IllegalArgumentException.class, () -> write(actions, definitions, user, "update-document",
                JSONObject.of("document_id", document, "revision", 2, "effective_from", "2026-12-02T00:00:00Z", "effective_to", "2026-12-01T00:00:00Z"), "invalid-window"));
            write(actions, definitions, user, "offline", JSONObject.of("document_id", document, "version_id", "unrelated-selection", "revision", 2), "offline");
            assertEquals("offline", jdbc.queryForObject("SELECT state FROM " + EpistemeSchema.table(domain, "episteme_document") + " WHERE id=?", String.class, document));
            assertEquals(version, jdbc.queryForObject("SELECT current_version_id FROM " + EpistemeSchema.table(domain, "episteme_document") + " WHERE id=?", String.class, document));
            jdbc.update("INSERT INTO " + EpistemeSchema.table(domain, "episteme_assertion")
                + " (id,document_id,passage_id,subject_class,subject_id,predicate,value_json,state,labels) VALUES (?,?,?,?,?,?,?,?,?)",
                "claim", document, "p1", "Pump", "A", "description", "\"Pump A\"", "confirmed", "[\"restricted\"]");
            var secondUpload = new JSONObject(upload); secondUpload.put("document_id", document);
            secondUpload.put("bytes", Base64.getEncoder().encodeToString("Pump A\nAdded".getBytes()));
            assertThrows(io.ontomato.dataengine.service.OwnerRefusal.class,
                () -> write(actions, definitions, user, "register", secondUpload, "upload-while-offline"));
            write(actions, definitions, user, "publish", JSONObject.of("document_id", document, "version_id", version,
                "revision", 3, "reactivate", true), "reactivate");
            var second = write(actions, definitions, user, "register", secondUpload, "upload-two").getString("version_id");
            write(actions, definitions, user, "submit-parsed", JSONObject.of("document_id", document, "version_id", second,
                "parse_revision", 1, "parser_version", "test", "run_ref", "run-two", "passages", JSONArray.of(
                    JSONObject.of("id", "p2", "text", "Pump A", "lineage_id", "new-lineage", "location", new JSONObject()),
                    JSONObject.of("id", "p3", "text", "Added", "lineage_id", "lineage-3", "location", new JSONObject()))), "parse-two");
            assertEquals("lineage-1", jdbc.queryForObject("SELECT lineage_id FROM " + EpistemeSchema.table(domain, "episteme_passage") + " WHERE id='p2'", String.class));
            write(actions, definitions, user, "index", JSONObject.of("document_id", document, "version_id", second), "index-two");
            write(actions, definitions, user, "publish", JSONObject.of("document_id", document, "version_id", second, "revision", 4), "publish-two");
            assertEquals("confirmed", jdbc.queryForObject("SELECT state FROM " + EpistemeSchema.table(domain, "episteme_assertion") + " WHERE passage_id='p2'", String.class));
            assertEquals("claim", jdbc.queryForObject("SELECT origin_assertion_id FROM " + EpistemeSchema.table(domain, "episteme_assertion") + " WHERE passage_id='p2'", String.class));
            write(actions, definitions, user, "offline", JSONObject.of("document_id", document, "revision", 5), "offline-two");
            assertEquals("evidence_lost", jdbc.queryForObject("SELECT state FROM " + EpistemeSchema.table(domain, "episteme_assertion") + " WHERE passage_id='p2'", String.class));
        } finally {
            jdbc.execute("DROP SCHEMA IF EXISTS \"" + EpistemeSchema.schema(domain) + "\" CASCADE");
        }
    }

    @Test void startupReconcilerHealsDriftedSchemaAndIsIdempotentOnRealPostgres() {
        String installedDomain = "episteme-reconcile-" + UUID.randomUUID();

        var storedRules = new HashMap<String, JSONObject>();
        storedRules.put(installedDomain, JSONObject.of("classDefs", new JSONArray(), "classList", new JSONArray(), "relationshipDefs", new JSONObject()));

        var ontology = mock(AdminService.class);
        when(ontology.getPrettyJSONRule(anyString())).thenAnswer(call -> JSON.parseObject(storedRules.get(call.getArgument(0)).toJSONString()));
        doAnswer(call -> { storedRules.put(call.getArgument(1), JSON.parseObject(((JSONObject) call.getArgument(0)).toJSONString())); return null; })
                .when(ontology).setPrettyJSONRule(any(), anyString());

        var storedConfigs = new HashMap<String, BusinessConfig>();
        var installedCfg = new BusinessConfig();
        installedCfg.setDataAdapter("postgresql");
        storedConfigs.put(installedDomain, installedCfg);

        var configs = mock(BusinessConfigService.class);
        when(configs.get(anyString())).thenAnswer(call -> storedConfigs.get(call.getArgument(0)));
        doAnswer(call -> { storedConfigs.get(call.getArgument(1)).setEpisteme(call.getArgument(0)); return null; })
                .when(configs).setEpisteme(any(), anyString());

        var schema = new EpistemeSchema(jdbc, ontology, configs);

        try {
            // Install current schema first, then simulate pre-9edb4d8d drift (dropped columns + dropped new table).
            schema.install(installedDomain);
            assertTrue(schema.isInstalled(installedDomain));
            assertFalse(schema.inspectDrift(installedDomain).needsInstall());

            jdbc.execute("ALTER TABLE " + EpistemeSchema.table(installedDomain, "episteme_passage")
                    + " DROP COLUMN \"kind\", DROP COLUMN \"structure_json\"");
            jdbc.execute("DROP TABLE " + EpistemeSchema.table(installedDomain, "episteme_qa"));

            var managedPost = new SysPost();
            managedPost.setId("managed-post");
            managedPost.setDomainId(installedDomain);
            managedPost.setPostName(EpistemeGovernance.READ_POLICY_NAME);
            managedPost.setPostType(PolicyTypes.BUSINESS_DATA);
            managedPost.setFullData(0);

            var customPost = new SysPost();
            customPost.setId("custom-post");
            customPost.setDomainId(installedDomain);
            customPost.setPostName("Custom Knowledge Reader");
            customPost.setPostType(PolicyTypes.BUSINESS_DATA);
            customPost.setFullData(0);

            var dataRowsByPost = new HashMap<String, List<SysDataPermission>>();
            var managedRows = new ArrayList<SysDataPermission>();
            for (var entry : EpistemeSchema.TABLES.entrySet()) {
                if ("episteme_qa".equals(entry.getKey())) continue;
                JSONObject cols = new JSONObject();
                for (String c : entry.getValue().keySet()) {
                    if ("episteme_passage".equals(entry.getKey()) && Set.of("kind", "structure_json").contains(c)) continue;
                    cols.put(c, 1);
                }
                var row = new SysDataPermission();
                row.setId("m-" + entry.getKey());
                row.setPostId("managed-post");
                row.setClassName(entry.getKey());
                row.setDataType(2);
                row.setPermission(cols.toJSONString());
                managedRows.add(row);
            }
            dataRowsByPost.put("managed-post", managedRows);

            // Custom policy authorizes episteme_passage without old column "heading_path" (admin unchecked it)
            // and without newly added columns "kind" and "structure_json".
            var customPassageRow = new SysDataPermission();
            customPassageRow.setId("c-passage");
            customPassageRow.setPostId("custom-post");
            customPassageRow.setClassName("episteme_passage");
            customPassageRow.setDataType(2);
            customPassageRow.setPermission("{\"id\":1,\"text\":1,\"labels\":1}");
            dataRowsByPost.put("custom-post", new ArrayList<>(List.of(customPassageRow)));

            var posts = mock(SysPostDao.class);
            when(posts.queryList(argThat(c -> c != null && Integer.valueOf(PolicyTypes.OBJECT).equals(c.getPostType()))))
                    .thenReturn(List.of());
            when(posts.queryList(argThat(c -> c != null && Integer.valueOf(PolicyTypes.BUSINESS_DATA).equals(c.getPostType()))))
                    .thenReturn(List.of(managedPost, customPost));

            var dataPermissions = mock(PostPermissionSvc.class);
            when(dataPermissions.getAllDataPermissionByPostId(anyString(), eq(installedDomain)))
                    .thenAnswer(call -> List.copyOf(dataRowsByPost.getOrDefault(call.getArgument(0), List.of())));
            when(dataPermissions.saveOrUpdateDataPermission(any(), eq(installedDomain))).thenAnswer(call -> {
                SysDataPermission saved = call.getArgument(0);
                List<SysDataPermission> list = dataRowsByPost.computeIfAbsent(saved.getPostId(), ignored -> new ArrayList<>());
                list.removeIf(existing -> existing.getClassName().equals(saved.getClassName())
                        && existing.getDataType().equals(saved.getDataType()));
                list.add(saved);
                return saved.getId() == null ? "generated-" + saved.getClassName() : saved.getId();
            });

            var actions = mock(EpistemeActions.class);
            when(actions.enabledOperations()).thenReturn(EpistemeActions.OPERATIONS);
            when(actions.reconcile(eq(installedDomain), anyString()))
                    .thenReturn(new EpistemeActions.ReconcileResult(Map.of(), List.of(), List.of()));

            var governance = new EpistemeGovernance(mock(PostSvc.class), posts, mock(SysRolePostRltDao.class),
                    mock(ActionAuthorization.class), mock(JdbcAuthorizationStore.class), mock(SysRoleDao.class),
                    dataPermissions, actions, mock(ApplicationEntryPolicies.class));

            var domains = mock(SysDomainDao.class);
            var d1 = new SysDomain(); d1.setId(installedDomain);
            when(domains.queryList(any())).thenReturn(List.of(d1));

            var workflow = mock(EpistemeWorkflow.class);
            when(workflow.reconcile(eq(installedDomain), anyString(), any()))
                    .thenReturn(new EpistemeWorkflow.ReconcileResult("wf", false, List.of()));

            var tx = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
            var reconciler = new EpistemeStartupReconciler(
                    domains, mock(SysRoleDao.class), mock(SysRoleUserRltDao.class),
                    schema, actions, governance, workflow, jdbc, tx);

            // First startup run heals missing table/columns and updates both policies appropriately.
            clearInvocations(ontology, configs, dataPermissions);
            reconciler.reconcileAllDomains();

            assertFalse(schema.inspectDrift(installedDomain).needsInstall());
            // Verify physical columns and table restored in PostgreSQL.
            assertEquals(0, jdbc.queryForObject("SELECT COUNT(*) FROM " + EpistemeSchema.table(installedDomain, "episteme_qa"), Integer.class));
            assertDoesNotThrow(() -> jdbc.queryForList("SELECT kind, structure_json FROM " + EpistemeSchema.table(installedDomain, "episteme_passage")));
            // Managed policy gained episteme_qa and new passage columns.
            assertTrue(dataRowsByPost.get("managed-post").stream().anyMatch(r -> "episteme_qa".equals(r.getClassName())));
            var managedPassage = dataRowsByPost.get("managed-post").stream()
                    .filter(r -> "episteme_passage".equals(r.getClassName())).findFirst().orElseThrow();
            JSONObject managedPassageJson = JSON.parseObject(managedPassage.getPermission());
            assertEquals(1, managedPassageJson.getIntValue("kind"));
            assertEquals(1, managedPassageJson.getIntValue("structure_json"));
            // Custom policy gained ONLY newly added columns, kept unchecked "heading_path" absent, and did NOT get episteme_qa.
            assertTrue(dataRowsByPost.get("custom-post").stream().noneMatch(r -> "episteme_qa".equals(r.getClassName())));
            var customPassage = dataRowsByPost.get("custom-post").stream()
                    .filter(r -> "episteme_passage".equals(r.getClassName())).findFirst().orElseThrow();
            JSONObject customPassageJson = JSON.parseObject(customPassage.getPermission());
            assertEquals(1, customPassageJson.getIntValue("kind"));
            assertEquals(1, customPassageJson.getIntValue("structure_json"));
            assertFalse(customPassageJson.containsKey("heading_path"));

            // Second startup run must perform zero writes.
            clearInvocations(ontology, configs, dataPermissions);
            reconciler.reconcileAllDomains();
            verify(ontology, never()).setPrettyJSONRule(any(), anyString());
            verify(configs, never()).set(any(), anyString());
            verify(configs, never()).setEpisteme(any(), anyString());
            verify(dataPermissions, never()).saveOrUpdateDataPermission(any(), anyString());

            // Presence of config.episteme is the sole installation signal: even if the PG schema is
            // dropped externally, isInstalled remains true and startup reconciler recreates it.
            jdbc.execute("DROP SCHEMA \"" + EpistemeSchema.schema(installedDomain) + "\" CASCADE");
            assertTrue(schema.isInstalled(installedDomain));
            assertTrue(schema.inspectDrift(installedDomain).needsInstall());
            reconciler.reconcileAllDomains();
            assertFalse(schema.inspectDrift(installedDomain).needsInstall());
            assertEquals(0, jdbc.queryForObject("SELECT COUNT(*) FROM " + EpistemeSchema.table(installedDomain, "episteme_document"), Integer.class));
        } finally {
            jdbc.execute("DROP SCHEMA IF EXISTS \"" + EpistemeSchema.schema(installedDomain) + "\" CASCADE");
        }
    }

    @Test void provisionProposedTypeAndPropertyStoreMetadataInEpistemeBlockWithoutMutatingBusinessSources() {
        String domain = "episteme-proposal-" + UUID.randomUUID();
        var storedRule = JSONObject.of(
                "classDefs", JSONArray.of(JSONObject.of("name", "existing_biz", "attrs",
                        JSONArray.of(JSONObject.of("name", "id", "type", "varchar", "enable", true, "primaryKey", true)))),
                "classList", JSONArray.of("existing_biz"),
                "relationshipDefs", new JSONObject());
        var ontology = mock(AdminService.class);
        when(ontology.getPrettyJSONRule(domain)).thenAnswer(call -> JSON.parseObject(storedRule.toJSONString()));
        doAnswer(call -> {
            JSONObject updated = call.getArgument(0);
            storedRule.clear();
            storedRule.putAll(JSON.parseObject(updated.toJSONString()));
            return null;
        }).when(ontology).setPrettyJSONRule(any(), eq(domain));

        var config = new BusinessConfig();
        config.setDataAdapter("postgresql");
        var configs = mock(BusinessConfigService.class);
        when(configs.get(domain)).thenReturn(config);
        doAnswer(call -> { config.setEpisteme(call.getArgument(0)); return null; })
                .when(configs).setEpisteme(any(), eq(domain));

        var schema = new EpistemeSchema(jdbc, ontology, configs);
        try {
            schema.install(domain);
            assertThrows(IllegalArgumentException.class, () -> schema.provisionProposedType(domain, "existing_biz"));
            schema.provisionProposedType(domain, "proposed_fact");
            schema.provisionProposedProperty(domain, "proposed_fact", "score", "double");

            assertEquals("postgresql", config.getDataAdapter());
            assertNull(config.getMultiDataSource());
            assertEquals(List.of("proposed_fact"), config.getEpisteme().getManagedClasses());
            assertDoesNotThrow(() -> jdbc.queryForList(
                    "SELECT id, score FROM \"" + EpistemeSchema.schema(domain) + "\".\"proposed_fact\""));
            assertThrows(IllegalArgumentException.class,
                    () -> schema.provisionProposedProperty(domain, "existing_biz", "score", "double"));
            verify(configs, never()).set(any(), anyString());
        } finally {
            jdbc.execute("DROP SCHEMA IF EXISTS \"" + EpistemeSchema.schema(domain) + "\" CASCADE");
        }
    }

    private static JSONObject write(EpistemeActions actions, Map<String, Action> definitions, QueryAccessService.GrantUser user,
            String operation, JSONObject payload, String key) {
        var action = definitions.get(EpistemeActions.actionId(user.getDomainId(), operation));
        return JSONObject.from(actions.execute(action, JSONObject.of("document_id", payload.getString("document_id"), "payload", payload.toJSONString(), "idempotency_key", key), "zh-CN", user, ExecutionTarget.LIVE, null));
    }
}
