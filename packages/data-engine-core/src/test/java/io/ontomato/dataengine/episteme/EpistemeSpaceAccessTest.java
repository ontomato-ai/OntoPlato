package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DslPermissionUtil;
import io.ontomato.dataengine.service.QueryAccessService;
import java.util.List;
import java.util.Set;
import java.util.Map;
import org.junit.jupiter.api.Test;

class EpistemeSpaceAccessTest {
    private final EpistemeSpaceAccess access = new EpistemeSpaceAccess(null);

    @Test void readOnlySpaceStillRejectsWritesFromAnIngestionRequester() {
        var jdbc = org.mockito.Mockito.mock(org.springframework.jdbc.core.JdbcTemplate.class);
        var scoped = org.mockito.Mockito.spy(new EpistemeSpaceAccess(jdbc));
        var user = new QueryAccessService.GrantUser("reader", "domain");
        org.mockito.Mockito.when(jdbc.queryForList(org.mockito.ArgumentMatchers.contains("SELECT space_id"),
            org.mockito.ArgumentMatchers.<Object>any())).thenReturn(List.of(Map.of("space_id", "shared")));
        org.mockito.Mockito.doReturn(JSONObject.of("id", "shared", "state", "active", "scope_type", "personal",
            "owner_id", "owner", "access_json", JSONArray.of(JSONObject.of("kind", "user", "id", "reader", "role", "reader"))))
            .when(scoped).space("domain", "shared");
        var denied = assertThrows(org.springframework.web.server.ResponseStatusException.class,
            () -> scoped.requireDocumentWrite(user, "document"));
        assertEquals(403, denied.getStatusCode().value());
    }

    @Test void explicitLegacySharingDoesNotRetainImplicitContribution() {
        var space = JSONObject.of("state", "active", "owner_id", "owner", "access_json",
            JSONArray.of(JSONObject.of("kind", "user", "id", "reader", "role", "reader")));
        assertEquals(1, access.role("reader", space, Set.of(), Set.of()));
        assertEquals(0, access.role("stranger", space, Set.of(), Set.of()));
        assertEquals(3, access.role("owner", space, Set.of(), Set.of()));
    }

    @Test void organizationSharingIncludesChildrenOnlyWhenSelected() {
        var grant = JSONObject.of("kind", "organization", "id", "parent", "role", "reader");
        var space = JSONObject.of("state", "active", "owner_id", "owner", "scope_type", "personal", "access_json", JSONArray.of(grant));
        assertEquals(0, access.role("child-member", space, Set.of("child"), Set.of("child", "parent")));
        grant.put("include_descendants", true);
        assertEquals(1, access.role("child-member", space, Set.of("child"), Set.of("child", "parent")));
    }

    @Test void scenarioEvidenceRequiresSelectionAndCannotWidenPhysicalSpaces() {
        var scoped = org.mockito.Mockito.spy(new EpistemeSpaceAccess(null));
        var user = new io.ontomato.dataengine.service.QueryAccessService.GrantUser("reader", "domain");
        var scenario = JSONObject.of("scope_type", "scenario", "document_ids", "[\"chosen\"]");
        org.mockito.Mockito.doReturn(scenario).when(scoped).require(user, "scene", 1);
        assertDoesNotThrow(() -> scoped.requireEvidenceScope(user, "scene", "chosen", "source"));
        assertThrows(IllegalArgumentException.class,
            () -> scoped.requireEvidenceScope(user, "scene", "other", "source"));
        var physical = JSONObject.of("scope_type", "personal", "document_ids", "[\"chosen\"]");
        org.mockito.Mockito.doReturn(physical).when(scoped).require(user, "physical", 1);
        assertDoesNotThrow(() -> scoped.requireEvidenceScope(user, "physical", "chosen", "physical"));
        assertThrows(IllegalArgumentException.class,
            () -> scoped.requireEvidenceScope(user, "physical", "chosen", "source"));
    }

    @Test void personalDepartmentAndEnterpriseHaveDifferentDefaultAccess() {
        var personal = JSONObject.of("state", "active", "owner_id", "alice", "scope_type", "personal");
        assertEquals(3, access.role("alice", personal, Set.of(), Set.of()));
        assertEquals(0, access.role("bob", personal, Set.of(), Set.of()));
        var department = JSONObject.of("state", "active", "owner_id", "alice", "scope_type", "department", "organization_id", "security");
        assertEquals(2, access.role("bob", department, Set.of("security"), Set.of("security")));
        assertEquals(0, access.role("bob", department, Set.of("patrol"), Set.of("patrol", "security")));
        department.put("include_descendants", "true");
        assertEquals(2, access.role("bob", department, Set.of("patrol"), Set.of("patrol", "security")));
        department.put("scope_type", "enterprise");
        assertEquals(1, access.role("bob", department, Set.of(), Set.of()));
    }

    @Test void explicitSharingDoesNotChangeTheOwnerAndCanBeRevoked() {
        var space = JSONObject.of("state", "active", "owner_id", "alice", "scope_type", "personal", "access_json",
            JSONArray.of(JSONObject.of("kind", "user", "id", "bob", "role", "reader")));
        assertEquals(1, access.role("bob", space, Set.of(), Set.of()));
        assertEquals(0, access.role("carol", space, Set.of(), Set.of()));
        space.put("access_json", "[]");
        assertEquals(0, access.role("bob", space, Set.of(), Set.of()));
        assertEquals(3, access.role("alice", space, Set.of(), Set.of()));
    }

    @Test void requiredSpaceRestrictionSurvivesFullDataAndFullRowPermissions() {
        var permission = new UserDataPermission();
        var required = JSONObject.of("field", "space_id", "operator", "in", "value", List.of("alice-private"));
        permission.getRequiredRowPermissions().put("episteme_document", required);
        permission.setFullData(true);
        assertEquals(required, permission.getRowPermissionMQLByClassName("episteme_document"));
        permission.setFullData(false);
        permission.getFullRowPermissions().add("*");
        assertEquals(required, permission.getRowPermissionMQLByClassName("episteme_document"));
        permission.getFullRowPermissions().clear();
        permission.addRowPermission("document-policy", "episteme_document", "{\"operator\":\"logic\",\"and\":[{\"field\":\"owner_id\",\"operator\":\"=\",\"value\":\"alice\"}]}");
        assertTrue(permission.getRowPermissionMQLByClassName("episteme_document").getJSONArray("and").contains(required));
        assertNotNull(DslPermissionUtil.alwaysFalse("space_id"));
    }

    @Test void runScopeSelectsOnlyReferencedDocumentsAndDeniesMissingScopes() {
        var store = new org.springframework.jdbc.core.JdbcTemplate() {
            @Override
            public List<Map<String, Object>> queryForList(String sql) { return queryForList(sql, new Object[0]); }
            @Override @SuppressWarnings("unchecked")
            public <T> T queryForObject(String sql, Class<T> type, Object... args) { return (T) Boolean.TRUE; }
            @Override
            public <T> List<T> queryForList(String sql, Class<T> type, Object... args) { return List.of(); }
            @Override
            public List<Map<String, Object>> queryForList(String sql, Object... args) {
                if (sql.contains("sys_org_unit")) return List.of();
                if (sql.contains("episteme_space")) return List.of(
                    Map.of("id", "source", "state", "active", "scope_type", "personal", "owner_id", "alice"),
                    Map.of("id", "scenario", "state", "active", "scope_type", "scenario", "owner_id", "alice", "document_ids", "[\"chosen\"]"));
                return List.of(Map.of("id", "chosen", "space_id", "source"), Map.of("id", "unselected", "space_id", "source"));
            }
        };
        var scopes = new EpistemeSpaceAccess(store);
        var permission = new UserDataPermission();
        permission.setFullData(true);
        scopes.constrainToScopes(permission, "alice", "demo", List.of("scenario"));
        assertEquals(List.of("chosen"), permission.getRowPermissionMQLByClassName("episteme_document").getList("value", String.class));
        assertEquals(List.of("chosen"), permission.getRowPermissionMQLByClassName("episteme_version").getList("value", String.class));
        assertEquals(List.of("scenario"), permission.getKnowledgeSpaceIds());
        var copied = com.alibaba.fastjson2.JSON.parseObject(com.alibaba.fastjson2.JSON.toJSONString(permission), UserDataPermission.class);
        assertEquals(permission.getRowPermissionMQLByClassName("episteme_document"), copied.getRowPermissionMQLByClassName("episteme_document"));
        var revoked = new UserDataPermission();
        revoked.setFullData(true);
        scopes.constrainToScopes(revoked, "alice", "demo", List.of("removed-scope"));
        assertEquals(DslPermissionUtil.alwaysFalse("id"), revoked.getRowPermissionMQLByClassName("episteme_document"));
    }
}
