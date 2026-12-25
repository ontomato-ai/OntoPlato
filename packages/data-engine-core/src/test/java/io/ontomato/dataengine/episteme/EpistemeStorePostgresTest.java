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

    @Test void opportunityArchiveRequiresTheBusinessWriteAndCanPublishRecoverAndReplay() {
        String domain = "episteme-opportunity-" + UUID.randomUUID();
        var actor = new QueryAccessService.GrantUser("seller", domain);
        var ontology = mock(AdminService.class);
        var configs = mock(BusinessConfigService.class);
        when(configs.get(domain)).thenReturn(new BusinessConfig());
        var opportunityAttributes = new ArrayList<JSONObject>();
        for (String field : EpistemeActions.OPPORTUNITY_ARCHIVE_ATTRIBUTES) {
            opportunityAttributes.add(JSONObject.of("name", field, "showName", field, "type", "text", "enable", true));
        }
        opportunityAttributes.add(JSONObject.of("name", "id", "showName", "ID", "type", "varchar", "enable", true, "primaryKey", true));
        opportunityAttributes.add(JSONObject.of("name", "name", "showName", "Name", "type", "text", "enable", true));
        opportunityAttributes.add(JSONObject.of("name", "opportunity_code", "showName", "Code", "type", "varchar", "enable", true));
        opportunityAttributes.add(JSONObject.of("name", "notes", "showName", "Notes", "type", "text", "enable", true));
        var opportunityDefinition = JSONObject.of("className", "opportunity", "classDesc", "Opportunity", "attrs", opportunityAttributes);
        var rule = JSONObject.of("classDefs", JSONArray.of(JSONObject.of("name", "opportunity", "attrs", opportunityAttributes)), "classList", List.of("opportunity"),
            "relationshipDefs", new JSONObject(), "relationship_rule", new JSONObject());
        when(ontology.getPrettyJSONRule(domain)).thenReturn(rule);
        when(ontology.getJSONRule(domain)).thenReturn(Map.of("classDef", List.of(opportunityDefinition)));
        var schema = new EpistemeSchema(jdbc, ontology, configs);
        var authority = mock(EpistemeAuthority.class);
        var reads = mock(EpistemeReadService.class);
        var parser = mock(EpistemeParser.class);
        var actions = new EpistemeActions(jdbc, new DataSourceTransactionManager(dataSource), mock(ActionDao.class),
            mock(FunctionDao.class), ontology, authority, reads, mock(EpistemeExtraction.class));
        actions.setParser(parser);
        actions.setLangService((lang, key) -> key);
        String docs = EpistemeSchema.table(domain, "episteme_document");
        String versions = EpistemeSchema.table(domain, "episteme_version");
        String media = EpistemeSchema.table(domain, "episteme_media");
        String bindings = EpistemeSchema.table(domain, "episteme_attribute_document_binding");
        String mentions = EpistemeSchema.table(domain, "episteme_mention");
        String outbox = EpistemeSchema.table(domain, "episteme_opportunity_history_outbox");
        var parserOffline = new java.util.concurrent.atomic.AtomicBoolean(false);
        doAnswer(call -> {
            if (parserOffline.get()) throw new IllegalStateException("fixture parser outage");
            JSONObject body = call.getArgument(1);
            String version = body.getString("version_id");
            byte[] bytes = jdbc.queryForObject("SELECT bytes FROM " + media + " WHERE id=?", byte[].class, version);
            body.put("parser_version", "fixture");
            body.put("passages", JSONArray.of(JSONObject.of("id", "passage-" + version, "text",
                new String(bytes, java.nio.charset.StandardCharsets.UTF_8))));
            return null;
        }).when(parser).populate(any(), any(), any());
        thenReturnOpportunity(reads, authority, "old-pain", "");
        try {
            schema.install(domain);
            jdbc.update("INSERT INTO " + EpistemeSchema.table(domain, "episteme_space")
                + " (id,title,owner_id,labels,state) VALUES (?,?,?,?,?)", "space-test", "Archive", actor.getId(), "[]", "active");
            String creationMarker = "【商机创建回执】" + JSONObject.of("request_hash", "a".repeat(64)).toJSONString();
            var init = JSONObject.of("phase", "prepare", "origin_action_id", "create-action", "request_id", "create-1",
                "mutation_marker", creationMarker,
                "class_name", "opportunity", "object_id", "opp-for-archive", "space_id", "space-test",
                "document_title", EpistemeActions.opportunityArchiveTitle("EX-1", "opp-for-archive"), "attribute_names", EpistemeActions.OPPORTUNITY_ARCHIVE_ATTRIBUTES,
                "changes", new JSONArray(), "ensure_only", true);
            var prepared = JSONObject.from(actions.appendAttributeHistory(actor, init, "zh-CN"));
            assertEquals("pending", prepared.getString("status"));
            init.put("phase", "commit");
            assertThrows(IllegalStateException.class, () -> actions.appendAttributeHistory(actor, init, "zh-CN"));
            assertEquals(0, jdbc.queryForObject("SELECT COUNT(*) FROM " + docs, Integer.class));
            thenReturnOpportunity(reads, authority, "old-pain", creationMarker);
            var initial = JSONObject.from(actions.appendAttributeHistory(actor, init, "zh-CN"));
            String document = initial.getString("document_id");
            assertEquals("archive_ready", initial.getString("status"));
            assertEquals(EpistemeActions.opportunityArchiveTitle("EX-1", "opp-for-archive"),
                jdbc.queryForObject("SELECT title FROM " + docs + " WHERE id=?", String.class, initial.getString("document_id")));
            assertEquals(EpistemeActions.opportunityArchiveTitle("EX-1", "opp-for-archive"),
                jdbc.queryForObject("SELECT filename FROM " + versions + " WHERE id=?", String.class, initial.getString("version_id")));
            assertEquals(45, jdbc.queryForObject("SELECT COUNT(*) FROM " + bindings + " WHERE document_id=?", Integer.class, document));
            assertEquals(initial, JSONObject.from(actions.appendAttributeHistory(actor, init, "zh-CN")));
            assertEquals(1, jdbc.queryForObject("SELECT COUNT(*) FROM " + docs, Integer.class));
            var update = new JSONObject(init);
            String marker = "【普通信息修改 #0123456789abcdef0123456789abcdef】";
            update.put("phase", "prepare"); update.put("request_id", "page-edit-1"); update.put("origin_action_id", "edit-action");
            update.put("ensure_only", false); update.put("mutation_marker", marker);
            update.put("changes", JSONArray.of(JSONObject.of("attribute_name", "pain_points", "old_value", "old-pain",
                "new_value", null, "changed_at", "2026-12-25 12:00:00", "section_title", "Clear pain points", "source", "page")));
            actions.appendAttributeHistory(actor, update, "zh-CN");
            update.put("phase", "commit");
            assertThrows(IllegalStateException.class, () -> actions.appendAttributeHistory(actor, update, "zh-CN"));
            assertEquals(1, jdbc.queryForObject("SELECT COUNT(*) FROM " + versions, Integer.class));
            thenReturnOpportunity(reads, authority, null, marker + "\n" +
                JSONObject.of("archive_request_id", "page-edit-1", "fields", List.of("pain_points")).toJSONString());
            parserOffline.set(true);
            assertThrows(IllegalStateException.class, () -> actions.appendAttributeHistory(actor, update, "zh-CN"));
            assertEquals(1, jdbc.queryForObject("SELECT COUNT(*) FROM " + outbox + " WHERE state='pending'", Integer.class));
            assertEquals(initial.getString("version_id"), jdbc.queryForObject("SELECT current_version_id FROM " + docs + " WHERE id=?", String.class, document));
            parserOffline.set(false);
            // Advance only the test queue's retry clock; do not submit the business edit again.
            jdbc.update("UPDATE " + outbox + " SET updated_at=now() - interval '1 hour' WHERE state='pending'");
            var members = mock(io.ontomato.dataengine.service.agent.AgentExecutionAccess.class);
            when(members.requireMember(domain, "seller")).thenReturn(actor);
            var definitions = mock(io.ontomato.dataengine.service.ActionService.class);
            var editAction = new Action();
            editAction.setId("edit-action"); editAction.setDomainId(domain); editAction.setStatus(Action.STATUS_PUBLISHED);
            editAction.setTarget(new io.ontomato.dataengine.bean.action.ActionTarget("opportunity", "opp_id"));
            when(definitions.queryById("edit-action")).thenReturn(editAction);
            var actionAuth = mock(ActionAuthorization.class);
            when(actionAuth.requireExecution(any(), eq(editAction), any(), eq(ExecutionTarget.LIVE)))
                .thenReturn(new io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Admission(true, List.of()));
            var recovery = new OpportunityArchiveRecovery(jdbc, actions, authority, schema, members, definitions, actionAuth,
                mock(io.ontomato.dataengine.service.OntologyQueryService.class), "");
            recovery.recoverDomain(domain, JSONObject.of("spaceId", "space-test", "createActionId", "create-action", "updateActionId", "edit-action"));
            assertEquals(0, jdbc.queryForObject("SELECT COUNT(*) FROM " + outbox + " WHERE state='pending'", Integer.class));
            verify(members).requireMember(domain, "seller");
            var committed = JSONObject.from(actions.appendAttributeHistory(actor, update, "zh-CN"));
            assertEquals("history_appended", committed.getString("status"));
            assertEquals(document, committed.getString("document_id"));
            assertEquals(committed, JSONObject.from(actions.appendAttributeHistory(actor, update, "zh-CN")));
            assertEquals(2, jdbc.queryForObject("SELECT COUNT(*) FROM " + versions + " WHERE document_id=?", Integer.class, document));
            byte[] bytes = jdbc.queryForObject("SELECT bytes FROM " + media + " WHERE id=?", byte[].class, committed.getString("version_id"));
            String markdown = new String(bytes, java.nio.charset.StandardCharsets.UTF_8);
            assertTrue(markdown.contains("old-pain"));
            assertTrue(markdown.contains("新值：（未填写）"));
            assertTrue(markdown.contains("操作人：seller"));
            assertEquals(1, markdown.split("archive-event:", -1).length - 1);
            assertEquals(0, jdbc.queryForObject("SELECT COUNT(*) FROM " + outbox + " WHERE state='pending'", Integer.class));
            assertEquals(1, jdbc.queryForObject("SELECT COUNT(*) FROM " + mentions + " m JOIN "
                + EpistemeSchema.table(domain, "episteme_passage") + " p ON p.id=m.passage_id"
                + " WHERE m.document_id=? AND m.state='confirmed' AND p.version_id=?", Integer.class, document, committed.getString("version_id")));
            // A different existing opportunity has no document. Its first confirmed edit must not reuse this archive.
            String secondOpportunity = "opp-without-archive";
            var second = new JSONObject(update);
            second.put("object_id", secondOpportunity);
            second.put("document_title", EpistemeActions.opportunityArchiveTitle("EX-1", secondOpportunity));
            second.put("phase", "prepare"); second.put("request_id", "dialogue-edit-2");
            second.put("changes", JSONArray.of(
                JSONObject.of("attribute_name", "summary", "old_value", null, "new_value", "New summary",
                    "changed_at", "2026-12-25 12:01:00", "section_title", "Set summary", "source", "销售对话"),
                JSONObject.of("attribute_name", "pain_points", "old_value", null, "new_value", "New detail",
                    "changed_at", "2026-12-25 12:01:00", "section_title", "Set pain points", "source", "销售对话")));
            var noArchiveAccess = mock(QueryAccessService.Access.class);
            when(authority.access(any())).thenReturn(noArchiveAccess);
            when(reads.liveObject(noArchiveAccess, "opportunity", secondOpportunity))
                .thenReturn(JSONObject.of("properties", new JSONArray()));
            actions.appendAttributeHistory(actor, second, "zh-CN");
            when(reads.liveObject(noArchiveAccess, "opportunity", secondOpportunity)).thenReturn(JSONObject.of("properties", JSONArray.of(
                JSONObject.of("name", "opportunity_code", "value", "EX-1"),
                JSONObject.of("name", "notes", "value", marker + "\n" + JSONObject.of("archive_request_id", "dialogue-edit-2",
                    "fields", List.of("summary", "pain_points")).toJSONString()))));
            second.put("phase", "commit");
            var firstEdit = JSONObject.from(actions.appendAttributeHistory(actor, second, "zh-CN"));
            String secondDoc = firstEdit.getString("document_id");
            assertNotEquals(document, secondDoc);
            assertEquals(45, jdbc.queryForObject("SELECT COUNT(*) FROM " + bindings + " WHERE document_id=?", Integer.class, secondDoc));
            assertEquals(2, firstEdit.getIntValue("changes"));
            assertEquals(2, jdbc.queryForObject("SELECT COUNT(*) FROM " + docs, Integer.class));
            byte[] secondBytes = jdbc.queryForObject("SELECT bytes FROM " + media + " WHERE id=?", byte[].class, firstEdit.getString("version_id"));
            String firstEditMarkdown = new String(secondBytes, java.nio.charset.StandardCharsets.UTF_8);
            assertTrue(firstEditMarkdown.contains("New summary"));
            assertTrue(firstEditMarkdown.contains("New detail"));
            assertEquals(1, firstEditMarkdown.split("archive-event:", -1).length - 1);

            // Simulate a pre-existing confirmed Markdown document with no attribute bindings.
            jdbc.update("DELETE FROM " + bindings + " WHERE document_id=?", secondDoc);
            jdbc.update("DELETE FROM " + EpistemeSchema.table(domain, "episteme_opportunity_archive") + " WHERE document_id=?", secondDoc);
            jdbc.update("UPDATE " + docs + " SET title=? WHERE id=?", "Legacy.md", secondDoc);
            var adoption = new JSONObject(second);
            adoption.put("phase", "prepare"); adoption.put("request_id", "legacy-edit");
            adoption.put("changes", JSONArray.of(JSONObject.of("attribute_name", "summary", "old_value", "New summary", "new_value", "After adoption",
                "changed_at", "2026-12-25 12:02:00", "section_title", "Adopt archive", "source", "page")));
            when(reads.liveObject(noArchiveAccess, "opportunity", secondOpportunity)).thenReturn(JSONObject.of("properties", JSONArray.of(
                JSONObject.of("name", "opportunity_code", "value", "EX-1"),
                JSONObject.of("name", "summary", "value", "New summary"),
                JSONObject.of("name", "notes", "value", ""))));
            actions.appendAttributeHistory(actor, adoption, "zh-CN");
            when(reads.liveObject(noArchiveAccess, "opportunity", secondOpportunity)).thenReturn(JSONObject.of("properties", JSONArray.of(
                JSONObject.of("name", "opportunity_code", "value", "EX-1"),
                JSONObject.of("name", "notes", "value", marker + "\n" + JSONObject.of("archive_request_id", "legacy-edit",
                    "fields", List.of("summary")).toJSONString()))));
            adoption.put("phase", "commit");
            var adopted = JSONObject.from(actions.appendAttributeHistory(actor, adoption, "zh-CN"));
            assertEquals(secondDoc, adopted.getString("document_id"));
            assertEquals(EpistemeActions.opportunityArchiveTitle("EX-1", secondOpportunity),
                jdbc.queryForObject("SELECT title FROM " + docs + " WHERE id=?", String.class, secondDoc));
            assertEquals(45, jdbc.queryForObject("SELECT COUNT(*) FROM " + bindings + " WHERE document_id=?", Integer.class, secondDoc));
            assertEquals(2, jdbc.queryForObject("SELECT COUNT(*) FROM " + docs, Integer.class));

        } finally {
            jdbc.execute("DROP SCHEMA IF EXISTS \"" + EpistemeSchema.schema(domain) + "\" CASCADE");
        }
    }

    private static void thenReturnOpportunity(EpistemeReadService reads, EpistemeAuthority authority, String pain, String notes) {
        var access = mock(QueryAccessService.Access.class);
        when(authority.access(any())).thenReturn(access);
        var properties = new JSONArray();
        properties.add(JSONObject.of("name", "id", "value", "opp-for-archive"));
        properties.add(JSONObject.of("name", "name", "value", "Example"));
        properties.add(JSONObject.of("name", "opportunity_code", "value", "EX-1"));
        properties.add(JSONObject.of("name", "owner_emp_no", "value", "SELLER-1"));
        if (pain != null) properties.add(JSONObject.of("name", "pain_points", "value", pain));
        properties.add(JSONObject.of("name", "notes", "value", notes));
        when(reads.liveObject(access, "opportunity", "opp-for-archive")).thenReturn(JSONObject.of("properties", properties));
    }

    private static JSONObject write(EpistemeActions actions, Map<String, Action> definitions, QueryAccessService.GrantUser user,
            String operation, JSONObject payload, String key) {
        var action = definitions.get(EpistemeActions.actionId(user.getDomainId(), operation));
        return JSONObject.from(actions.execute(action, JSONObject.of("document_id", payload.getString("document_id"), "payload", payload.toJSONString(), "idempotency_key", key), "zh-CN", user, ExecutionTarget.LIVE, null));
    }
}
