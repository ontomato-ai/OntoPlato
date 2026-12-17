package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.web.server.ResponseStatusException;

class EpistemeDocumentDeletionTest extends PostgresTestDatabase {
    @Test void recycleAndRestorePreserveBytesAndFactsAndDoNotRepublish() {
        String domain = "doc-trash-" + UUID.randomUUID();
        var user = new QueryAccessService.GrantUser("owner", domain);
        var other = new QueryAccessService.GrantUser("other", domain);
        var schema = schema(domain);
        var spaces = new EpistemeSpaceAccess(jdbc);
        var reads = mock(EpistemeReadService.class);
        var authority = mock(EpistemeAuthority.class);
        var operations = mock(EpistemeKnowledgeOperations.class);
        var lifecycle = new EpistemeDocumentLifecycle(jdbc, reads, spaces, authority, operations, (lang, code) -> code);
        var tx = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        try {
            schema.install(domain);
            jdbc.execute("CREATE TABLE sys_org_membership (domain_id text,user_id text,org_id text)");
            jdbc.execute("CREATE TABLE sys_org_unit (domain_id text,id text,parent_id text)");
            String docTable = table(domain, "document");
            jdbc.update("INSERT INTO " + table(domain, "space") + " (id,title,state,scope_type,owner_id) VALUES ('space','S','active','enterprise','owner')");
            jdbc.update("INSERT INTO " + docTable + " (id,space_id,title,owner_id,state,revision,current_version_id) VALUES ('doc','space','D','owner','active',1,'v1')");
            jdbc.update("INSERT INTO " + table(domain, "version") + " (id,document_id,state,processing_state,media_ref,run_ref) VALUES ('v1','doc','active','indexed','media','run')");
            jdbc.update("INSERT INTO " + table(domain, "media") + " (id,bytes) VALUES ('media',?)", new byte[]{1, 2, 3});
            jdbc.update("INSERT INTO " + table(domain, "assertion") + " (id,document_id,state) VALUES ('fact','doc','applied')");
            jdbc.update("INSERT INTO " + table(domain, "qa") + " (id,space_id,state,sources_json) VALUES ('qa','space','reviewed',?)", "[{\"document_id\":\"doc\"}]");
            var permission = new UserDataPermission(); permission.setFullData(true);
            var access = new QueryAccessService.Access(user, permission, null, null, null);
            when(authority.access(any())).thenReturn(access);
            when(reads.one(any(), eq("document"), eq("doc"))).thenAnswer(call -> JSONObject.from(jdbc.queryForMap("SELECT * FROM " + docTable)));
            when(reads.deletedDocuments(any(), any(), eq(true))).thenAnswer(call -> JSONArray.of(JSONObject.from(jdbc.queryForMap("SELECT * FROM " + docTable))));
            when(operations.ingestionRun(any(), eq("run"))).thenReturn(JSONObject.of("status", "running"));
            var body = JSONObject.of("document_id", "doc", "revision", 1);
            assertThrows(ResponseStatusException.class, () -> tx.execute(status -> lifecycle.execute("delete-document", body, other, "en")));
            assertEquals("Episteme.errors.EPISTEME_DOCUMENT_PROCESSING", assertThrows(OwnerRefusal.class,
                () -> tx.execute(status -> lifecycle.execute("delete-document", body, user, "en"))).getMessage());
            assertEquals("active", jdbc.queryForObject("SELECT state FROM " + docTable, String.class));
            when(operations.ingestionRun(any(), eq("run"))).thenThrow(new IllegalStateException("Unavailable"));
            assertEquals("Episteme.errors.EPISTEME_TASK_STATUS_UNAVAILABLE", assertThrows(OwnerRefusal.class,
                () -> tx.execute(status -> lifecycle.execute("delete-document", body, user, "en"))).getMessage());
            when(operations.ingestionRun(any(), eq("run"))).thenReturn(JSONObject.of("status", "completed"));
            assertThrows(OwnerRefusal.class, () -> tx.execute(status -> lifecycle.execute("delete-document", JSONObject.of("document_id", "doc", "revision", 0), user, "en")));
            var removed = tx.execute(status -> lifecycle.execute("delete-document", body, user, "en"));
            assertEquals("deleted", removed.getString("state"));
            assertNotNull(jdbc.queryForObject("SELECT deleted_at FROM " + docTable, String.class));
            assertThrows(ResponseStatusException.class, () -> spaces.requireDocumentWrite(user, "doc"));
            assertArrayEquals(new byte[]{1, 2, 3}, jdbc.queryForObject("SELECT bytes FROM " + table(domain, "media"), byte[].class));
            assertEquals("applied", jdbc.queryForObject("SELECT state FROM " + table(domain, "assertion"), String.class));
            assertEquals("stale", jdbc.queryForObject("SELECT state FROM " + table(domain, "qa"), String.class));
            var ordinary = new UserDataPermission(); ordinary.setFullData(true);
            spaces.constrain(ordinary, "owner", domain);
            assertFalse(ordinary.getRequiredRowPermissions().get("episteme_document").toJSONString().contains("doc\""));
            var restored = tx.execute(status -> lifecycle.execute("restore-document", JSONObject.of("document_id", "doc", "revision", 2), user, "en"));
            assertEquals("offline", restored.getString("state"));
            assertEquals("offline", jdbc.queryForObject("SELECT state FROM " + table(domain, "version"), String.class));
            assertNull(jdbc.queryForObject("SELECT deleted_at FROM " + docTable, String.class));
            assertEquals("stale", jdbc.queryForObject("SELECT state FROM " + table(domain, "qa"), String.class));
        } finally { jdbc.execute("DROP SCHEMA IF EXISTS " + EpistemeSchema.schema(domain) + " CASCADE"); }
    }

    private String table(String domain, String kind) { return EpistemeSchema.table(domain, "episteme_" + kind); }
    private EpistemeSchema schema(String domain) {
        var ontology = mock(AdminService.class);
        var configs = mock(BusinessConfigService.class);
        when(configs.get(domain)).thenReturn(new BusinessConfig());
        when(ontology.getPrettyJSONRule(domain)).thenReturn(new JSONObject());
        return new EpistemeSchema(jdbc, ontology, configs);
    }
}
