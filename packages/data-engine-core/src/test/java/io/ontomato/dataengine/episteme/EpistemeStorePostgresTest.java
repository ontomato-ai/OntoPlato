package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;

class EpistemeStorePostgresTest extends PostgresTestDatabase {
    @Test void immutableVersionsIdempotentActionsAndAtomicPublication() {
        String domain = "episteme-test-" + UUID.randomUUID();
        var user = new QueryAccessService.GrantUser("owner", domain);
        var ontology = mock(AdminService.class);
        when(ontology.getPrettyJSONRule(domain)).thenReturn(JSONObject.of("classDefs", new JSONArray(), "classList", new JSONArray(), "relationshipDefs", new JSONObject()));
        var configs = mock(BusinessConfigService.class);
        when(configs.get(domain)).thenReturn(new BusinessConfig());
        var database = new JdbcProps(); database.setUrl(System.getenv("ONTOMATO_TEST_POSTGRES_URL"));
        database.setUsername(System.getenv("ONTOMATO_TEST_POSTGRES_USER")); database.setPassword(System.getenv("ONTOMATO_TEST_POSTGRES_PASSWORD"));
        var schema = new EpistemeSchema(jdbc, ontology, configs, database);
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
        try {
            schema.install(domain);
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
            write(actions, definitions, user, "save-space", JSONObject.of("id", space.get("id"), "title", "Protected space", "labels", List.of("restricted")), "protect-space");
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
            var second = write(actions, definitions, user, "register", secondUpload, "upload-two").getString("version_id");
            write(actions, definitions, user, "submit-parsed", JSONObject.of("document_id", document, "version_id", second,
                "parse_revision", 1, "parser_version", "test", "run_ref", "run-two", "passages", JSONArray.of(
                    JSONObject.of("id", "p2", "text", "Pump A", "lineage_id", "new-lineage", "location", new JSONObject()),
                    JSONObject.of("id", "p3", "text", "Added", "lineage_id", "lineage-3", "location", new JSONObject()))), "parse-two");
            assertEquals("lineage-1", jdbc.queryForObject("SELECT lineage_id FROM " + EpistemeSchema.table(domain, "episteme_passage") + " WHERE id='p2'", String.class));
            write(actions, definitions, user, "index", JSONObject.of("document_id", document, "version_id", second), "index-two");
            write(actions, definitions, user, "publish", JSONObject.of("document_id", document, "version_id", second, "revision", 3), "publish-two");
            assertEquals("confirmed", jdbc.queryForObject("SELECT state FROM " + EpistemeSchema.table(domain, "episteme_assertion") + " WHERE passage_id='p2'", String.class));
            assertEquals("claim", jdbc.queryForObject("SELECT origin_assertion_id FROM " + EpistemeSchema.table(domain, "episteme_assertion") + " WHERE passage_id='p2'", String.class));
            write(actions, definitions, user, "offline", JSONObject.of("document_id", document, "revision", 4), "offline-two");
            assertEquals("evidence_lost", jdbc.queryForObject("SELECT state FROM " + EpistemeSchema.table(domain, "episteme_assertion") + " WHERE passage_id='p2'", String.class));
        } finally {
            jdbc.execute("DROP SCHEMA IF EXISTS \"" + EpistemeSchema.schema(domain) + "\" CASCADE");
        }
    }

    private static JSONObject write(EpistemeActions actions, Map<String, Action> definitions, QueryAccessService.GrantUser user,
            String operation, JSONObject payload, String key) {
        var action = definitions.get(EpistemeActions.actionId(user.getDomainId(), operation));
        return JSONObject.from(actions.execute(action, JSONObject.of("document_id", payload.getString("document_id"), "payload", payload.toJSONString(), "idempotency_key", key), user, ExecutionTarget.LIVE, null));
    }
}
