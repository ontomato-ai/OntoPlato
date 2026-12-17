package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.server.ResponseStatusException;

class EpistemeSpaceDeletionTest extends PostgresTestDatabase {
    @Test void deletionIsManagerOnlyRevisionCheckedAndPreservesEvidenceWithoutLeavingItReadable() {
        String domain = "space-delete-" + UUID.randomUUID();
        var owner = new QueryAccessService.GrantUser("owner", domain);
        var manager = new QueryAccessService.GrantUser("manager", domain);
        var contributor = new QueryAccessService.GrantUser("contributor", domain);
        var ontology = mock(AdminService.class);
        var configurations = mock(BusinessConfigService.class);
        when(configurations.get(domain)).thenReturn(new BusinessConfig());
        when(ontology.getPrettyJSONRule(domain)).thenReturn(new JSONObject());
        var schema = new EpistemeSchema(jdbc, ontology, configurations);
        var access = new EpistemeSpaceAccess(jdbc);
        var actions = new EpistemeActions(jdbc, new DataSourceTransactionManager(dataSource), mock(ActionDao.class),
            mock(FunctionDao.class), ontology, mock(EpistemeAuthority.class), mock(EpistemeReadService.class), mock(EpistemeExtraction.class));
        ReflectionTestUtils.setField(actions, "spaceAccess", access);
        actions.setLangService((language, key) -> key);
        try {
            schema.install(domain);
            jdbc.execute("CREATE TABLE sys_org_membership (domain_id text,user_id text,org_id text)");
            jdbc.execute("CREATE TABLE sys_org_unit (domain_id text,id text,parent_id text)");
            String spaces = EpistemeSchema.table(domain, "episteme_space");
            String documents = EpistemeSchema.table(domain, "episteme_document");
            String versions = EpistemeSchema.table(domain, "episteme_version");
            String media = EpistemeSchema.table(domain, "episteme_media");
            jdbc.update("INSERT INTO " + spaces + " (id,title,owner_id,state,scope_type,revision,access_json) VALUES (?,?,?,?,?,?,?)",
                "source", "Source", "owner", "active", "personal", 4,
                JSONArray.of(JSONObject.of("kind", "user", "id", "manager", "role", "manager"),
                    JSONObject.of("kind", "user", "id", "contributor", "role", "contributor")).toJSONString());
            jdbc.update("INSERT INTO " + documents + " (id,space_id) VALUES ('doc','source')");
            jdbc.update("INSERT INTO " + versions + " (id,document_id,media_ref) VALUES ('v1','doc','v1')");
            jdbc.update("INSERT INTO " + media + " (id,bytes) VALUES ('v1',?)", new byte[]{1, 2, 3});
            var request = JSONObject.of("id", "source", "revision", 4);
            var denied = assertThrows(ResponseStatusException.class, () -> delete(actions, contributor, request, "denied"));
            assertEquals(403, denied.getStatusCode().value());
            assertEquals("EPISTEME_SPACE_REVISION_CHANGED", assertThrows(OwnerRefusal.class,
                () -> delete(actions, owner, JSONObject.of("id", "source", "revision", 3), "stale")).code());
            assertEquals("active", access.space(domain, "source").getString("state"));

            var deleted = delete(actions, manager, request, "delete");
            assertEquals("deleted", deleted.getString("state"));
            assertEquals(deleted, delete(actions, manager, request, "delete"));
            assertEquals(5, access.space(domain, "source").getIntValue("revision"));
            assertEquals(0, access.role(owner, access.space(domain, "source")));
            assertEquals(0, access.role(manager, access.space(domain, "source")));
            assertThrows(ResponseStatusException.class, () -> access.requireDocumentWrite(owner, "doc"));
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM " + documents, Integer.class));
            assertArrayEquals(new byte[]{1, 2, 3}, jdbc.queryForObject("SELECT bytes FROM " + media, byte[].class));
            var permission = new UserDataPermission();
            permission.setFullData(true);
            access.constrain(permission, "owner", domain);
            assertFalse(permission.getRowPermissionMQLByClassName("episteme_document").toJSONString().contains("source"));
            assertThrows(ResponseStatusException.class, () -> delete(actions, owner, JSONObject.of("id", "source", "revision", 5), "again"));

            String personal = EpistemeSpaceAccess.personalSpaceId(domain, "owner");
            jdbc.update("INSERT INTO " + spaces + " (id,title,owner_id,state,scope_type,revision) VALUES (?,?,?,?,?,?)",
                personal, "Renamed personal space", "owner", "active", "personal", 1);
            assertEquals("EPISTEME_DEFAULT_SPACE_PROTECTED", assertThrows(OwnerRefusal.class,
                () -> delete(actions, owner, JSONObject.of("id", personal, "revision", 1), "personal")).code());
            assertEquals("active", access.space(domain, personal).getString("state"));

            jdbc.update("INSERT INTO " + spaces + " (id,title,owner_id,state,scope_type,revision,document_ids) VALUES (?,?,?,?,?,?,?)",
                "scenario", "Scenario", "owner", "active", "scenario", 1, "[\"doc\"]");
            delete(actions, owner, JSONObject.of("id", "scenario", "revision", 1), "scenario");
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM " + documents, Integer.class));
        } finally {
            jdbc.execute("DROP SCHEMA IF EXISTS " + EpistemeSchema.schema(domain) + " CASCADE");
        }
    }

    private JSONObject delete(EpistemeActions actions, QueryAccessService.GrantUser user, JSONObject body, String key) {
        var function = new Function();
        function.setSourceArtifact(JSONObject.of("operation", "delete-space"));
        var action = new Action();
        action.setFunction(function);
        return JSONObject.from(actions.execute(action, JSONObject.of("payload", body.toJSONString(), "idempotency_key", key),
            "en", user, ExecutionTarget.LIVE, null));
    }
}
