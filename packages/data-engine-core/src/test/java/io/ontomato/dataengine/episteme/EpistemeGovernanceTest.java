package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.*;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.sys.PostSvc;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class EpistemeGovernanceTest {
    private static final String DOMAIN = "test-domain";

    @Test void bootstrapGrantsEntryAndActionsOnlyToAdministratorRolesWithoutARequestIdentity() {
        var posts = mock(SysPostDao.class);
        var bindings = mock(SysRolePostRltDao.class);
        var grants = mock(JdbcAuthorizationStore.class);
        var roles = mock(SysRoleDao.class);
        var policies = mock(PostSvc.class);
        var authorization = mock(ActionAuthorization.class);
        var admin = new SysRole(); admin.setId("admin-role"); admin.setRoleType(1);
        var member = new SysRole(); member.setId("member-role"); member.setRoleType(2);
        var regular = new SysRole(); regular.setId("regular-role"); regular.setRoleType(0);
        when(roles.queryList(any())).thenReturn(List.of(member, regular, admin));
        when(policies.saveOrUpdate(any())).thenReturn("managed-policy");

        new EpistemeGovernance(policies, posts, bindings, authorization, grants, roles,
                mock(PostPermissionSvc.class)).initializeAdministrators(DOMAIN);

        var linked = ArgumentCaptor.forClass(SysRolePostRlt.class);
        verify(bindings, atLeastOnce()).insert(linked.capture());
        assertTrue(linked.getAllValues().stream().allMatch(link -> "admin-role".equals(link.getRoleId())));
        var granted = ArgumentCaptor.forClass(ObjectGrant.class);
        verify(grants, atLeastOnce()).grantObject(granted.capture());
        assertTrue(granted.getAllValues().stream().anyMatch(grant -> grant.verb() == Verb.ENTER));
        assertTrue(granted.getAllValues().stream().anyMatch(grant -> grant.verb() == Verb.EXECUTE));
        verifyNoInteractions(authorization);
    }

    @Test void installationNeverAttachesASecondPolicyToTheReservedDomainMemberRole() {
        var policies = mock(PostSvc.class);
        var posts = mock(SysPostDao.class);
        var bindings = mock(SysRolePostRltDao.class);
        var authorization = mock(ActionAuthorization.class);
        var grants = mock(JdbcAuthorizationStore.class);
        var roles = mock(SysRoleDao.class);
        var dataPermissions = mock(PostPermissionSvc.class);

        var user = new QueryAccessService.GrantUser("installer", DOMAIN);
        var member = new SysRole(); member.setId("a-member"); member.setRoleType(2);
        var admin = new SysRole(); admin.setId("z-admin"); admin.setRoleType(1);
        var allData = new SysPost(); allData.setId("all-data"); allData.setDomainId(DOMAIN);
        allData.setPostType(PolicyTypes.BUSINESS_DATA); allData.setFullData(1);
        var adminDataBinding = new SysRolePostRlt();
        adminDataBinding.setRoleId("z-admin"); adminDataBinding.setPostId("all-data"); adminDataBinding.setPostType(PolicyTypes.BUSINESS_DATA);

        when(roles.queryList(any())).thenReturn(List.of(member, admin));
        when(authorization.subject(user)).thenReturn(new SubjectContext(
                new VerifiedIdentity(DOMAIN, "installer", CredentialLimit.UNRESTRICTED),
                new RoleResolution(Set.of("a-member", "z-admin"), Set.of(), List.of(), Set.of(), Map.of(), true),
                Map.of(), Set.of(), Set.of()));
        when(posts.queryList(any())).thenReturn(List.of());
        when(posts.getByIds(Set.of("all-data"))).thenReturn(List.of(allData));
        when(policies.saveOrUpdate(any())).thenReturn("episteme-policy");
        when(bindings.queryList(argThat(c -> c != null && Integer.valueOf(PolicyTypes.BUSINESS_DATA).equals(c.getPostType()))))
                .thenReturn(List.of(adminDataBinding));
        when(bindings.queryList(argThat(c -> c == null || c.getPostType() == null))).thenReturn(List.of());
        when(grants.policyObjectGrants(DOMAIN, "episteme-policy")).thenReturn(List.of());

        new EpistemeGovernance(policies, posts, bindings, authorization, grants, roles, dataPermissions).install(user);

        var captured = ArgumentCaptor.forClass(SysRolePostRlt.class);
        verify(bindings).insert(captured.capture());
        assertEquals("z-admin", captured.getValue().getRoleId());
        assertNotEquals(member.getId(), captured.getValue().getRoleId());
        assertEquals(PolicyTypes.OBJECT, captured.getValue().getPostType());
    }

    @Test void installationCreatesManagedReadPolicyWhenAdminLacksFullDataPolicy() {
        var policies = mock(PostSvc.class);
        var posts = mock(SysPostDao.class);
        var bindings = mock(SysRolePostRltDao.class);
        var authorization = mock(ActionAuthorization.class);
        var grants = mock(JdbcAuthorizationStore.class);
        var roles = mock(SysRoleDao.class);
        var dataPermissions = mock(PostPermissionSvc.class);

        var user = new QueryAccessService.GrantUser("installer", DOMAIN);
        var admin = new SysRole(); admin.setId("z-admin"); admin.setRoleType(1);
        var createdReadPost = new SysPost();
        createdReadPost.setId("read-policy");
        createdReadPost.setDomainId(DOMAIN);
        createdReadPost.setPostName(EpistemeGovernance.READ_POLICY_NAME);
        createdReadPost.setPostType(PolicyTypes.BUSINESS_DATA);
        createdReadPost.setFullData(0);

        when(roles.queryList(any())).thenReturn(List.of(admin));
        when(authorization.subject(user)).thenReturn(new SubjectContext(
                new VerifiedIdentity(DOMAIN, "installer", CredentialLimit.UNRESTRICTED),
                new RoleResolution(Set.of("z-admin"), Set.of(), List.of(), Set.of(), Map.of(), true),
                Map.of(), Set.of(), Set.of()));
        when(posts.queryList(argThat(c -> c != null && EpistemeGovernance.OPERATOR_POLICY_NAME.equals(c.getPostNameEqual()))))
                .thenReturn(List.of());
        when(posts.queryList(argThat(c -> c != null && EpistemeGovernance.READ_POLICY_NAME.equals(c.getPostNameEqual()))))
                .thenReturn(List.of());
        when(posts.queryList(argThat(c -> c != null && c.getPostNameEqual() == null
                && Integer.valueOf(PolicyTypes.BUSINESS_DATA).equals(c.getPostType()))))
                .thenReturn(List.of(createdReadPost));
        when(policies.saveOrUpdate(argThat(p -> p != null && EpistemeGovernance.OPERATOR_POLICY_NAME.equals(p.getPostName()))))
                .thenReturn("op-policy");
        when(policies.saveOrUpdate(argThat(p -> p != null && EpistemeGovernance.READ_POLICY_NAME.equals(p.getPostName()))))
                .thenReturn("read-policy");
        when(bindings.queryList(any())).thenReturn(List.of());
        when(grants.policyObjectGrants(DOMAIN, "op-policy")).thenReturn(List.of());
        when(dataPermissions.getAllDataPermissionByPostId("read-policy", DOMAIN)).thenReturn(List.of());

        new EpistemeGovernance(policies, posts, bindings, authorization, grants, roles, dataPermissions).install(user);

        verify(bindings, times(2)).insert(argThat(link -> "z-admin".equals(link.getRoleId())));
        verify(dataPermissions, times(EpistemeSchema.TABLES.size())).saveOrUpdateDataPermission(
                argThat(dp -> "read-policy".equals(dp.getPostId()) && Integer.valueOf(2).equals(dp.getDataType())),
                eq(DOMAIN));
    }

    @Test void aSubjectWithoutAnAdministratorRoleCannotCreateAnInstallationPolicy() {
        var policies = mock(PostSvc.class);
        var posts = mock(SysPostDao.class);
        var bindings = mock(SysRolePostRltDao.class);
        var authorization = mock(ActionAuthorization.class);
        var grants = mock(JdbcAuthorizationStore.class);
        var roles = mock(SysRoleDao.class);
        var dataPermissions = mock(PostPermissionSvc.class);

        var user = new QueryAccessService.GrantUser("reader", DOMAIN);
        var member = new SysRole(); member.setId("member"); member.setRoleType(2);
        when(roles.queryList(any())).thenReturn(List.of(member));
        when(authorization.subject(user)).thenReturn(new SubjectContext(
                new VerifiedIdentity(DOMAIN, "reader", CredentialLimit.UNRESTRICTED),
                new RoleResolution(Set.of("member"), Set.of(), List.of(), Set.of(), Map.of(), false),
                Map.of(), Set.of(), Set.of()));
        assertThrows(IllegalArgumentException.class,
                () -> new EpistemeGovernance(policies, posts, bindings, authorization, grants, roles, dataPermissions).install(user));
        verifyNoInteractions(policies, posts, bindings, grants, dataPermissions);
    }

    @Test void reconcileNeverRecreatesDeletedOperatorOrManagedReadPolicies() {
        var policies = mock(PostSvc.class);
        var posts = mock(SysPostDao.class);
        var bindings = mock(SysRolePostRltDao.class);
        var authorization = mock(ActionAuthorization.class);
        var grants = mock(JdbcAuthorizationStore.class);
        var roles = mock(SysRoleDao.class);
        var dataPermissions = mock(PostPermissionSvc.class);

        when(posts.queryList(any())).thenReturn(List.of());

        var result = new EpistemeGovernance(policies, posts, bindings, authorization, grants, roles, dataPermissions)
                .reconcile(DOMAIN, Map.of("episteme_passage", Set.of("kind")));

        assertFalse(result.changed());
        verifyNoInteractions(policies, bindings, grants, dataPermissions);
    }

    @Test void reconcileBackfillsManagedReadPolicyMissingTablesAndColumnsAndPreservesExtraFields() {
        var policies = mock(PostSvc.class);
        var posts = mock(SysPostDao.class);
        var bindings = mock(SysRolePostRltDao.class);
        var authorization = mock(ActionAuthorization.class);
        var grants = mock(JdbcAuthorizationStore.class);
        var roles = mock(SysRoleDao.class);
        var dataPermissions = mock(PostPermissionSvc.class);

        var managed = new SysPost();
        managed.setId("managed-read");
        managed.setDomainId(DOMAIN);
        managed.setPostName(EpistemeGovernance.READ_POLICY_NAME);
        managed.setPostType(PolicyTypes.BUSINESS_DATA);
        managed.setFullData(0);

        when(posts.queryList(argThat(c -> c != null && Integer.valueOf(PolicyTypes.OBJECT).equals(c.getPostType()))))
                .thenReturn(List.of());
        when(posts.queryList(argThat(c -> c != null && Integer.valueOf(PolicyTypes.BUSINESS_DATA).equals(c.getPostType()))))
                .thenReturn(List.of(managed));

        // Existing managed policy has old episteme_passage missing "kind" and "structure_json", plus a row rule and ref column on mention.
        var existingRows = new ArrayList<SysDataPermission>();
        for (var entry : EpistemeSchema.TABLES.entrySet()) {
            if (List.of("episteme_qa", "episteme_article").contains(entry.getKey())) continue;
            JSONObject cols = new JSONObject();
            for (String col : entry.getValue().keySet()) {
                if ("episteme_passage".equals(entry.getKey()) && Set.of("kind", "structure_json").contains(col)) continue;
                cols.put(col, 1);
            }
            if ("episteme_mention".equals(entry.getKey())) {
                cols.put("ref_custom123", 1);
            }
            var row = new SysDataPermission();
            row.setId("dp-" + entry.getKey());
            row.setPostId("managed-read");
            row.setClassName(entry.getKey());
            row.setDataType(2);
            row.setPermission(cols.toJSONString());
            existingRows.add(row);
        }
        var rowRule = new SysDataPermission();
        rowRule.setId("dp-row-passage");
        rowRule.setPostId("managed-read");
        rowRule.setClassName("episteme_passage");
        rowRule.setDataType(1);
        rowRule.setPermission("{\"operator\":\"logic\",\"and\":[]}");
        existingRows.add(rowRule);

        when(dataPermissions.getAllDataPermissionByPostId("managed-read", DOMAIN)).thenReturn(existingRows);

        var result = new EpistemeGovernance(policies, posts, bindings, authorization, grants, roles, dataPermissions)
                .reconcile(DOMAIN, Map.of());

        assertTrue(result.changed());
        assertEquals(1, result.readPolicyChanges().size());
        var change = result.readPolicyChanges().getFirst();
        assertTrue(change.managed());
        assertEquals(Set.of("episteme_qa", "episteme_article"), Set.copyOf(change.addedTables()));
        assertEquals(Set.of("kind", "structure_json"), Set.copyOf(change.addedColumnsByTable().get("episteme_passage")));

        var savedCaptor = ArgumentCaptor.forClass(SysDataPermission.class);
        verify(dataPermissions, times(3)).saveOrUpdateDataPermission(savedCaptor.capture(), eq(DOMAIN));
        assertTrue(savedCaptor.getAllValues().stream().allMatch(dp -> Integer.valueOf(2).equals(dp.getDataType())));
        var updatedPassage = savedCaptor.getAllValues().stream()
                .filter(dp -> "episteme_passage".equals(dp.getClassName())).findFirst().orElseThrow();
        JSONObject savedPassageJson = JSON.parseObject(updatedPassage.getPermission());
        assertEquals(1, savedPassageJson.getIntValue("kind"));
        assertEquals(1, savedPassageJson.getIntValue("structure_json"));
        // Row rules and untouched tables were never written.
        verify(dataPermissions, never()).saveOrUpdateDataPermission(
                argThat(dp -> Integer.valueOf(1).equals(dp.getDataType()) || "episteme_mention".equals(dp.getClassName())),
                anyString());
    }

    @Test void reconcileCustomReadPolicyAddsOnlyNewlyAddedColumnsAndPreservesUncheckedOldColumns() {
        var policies = mock(PostSvc.class);
        var posts = mock(SysPostDao.class);
        var bindings = mock(SysRolePostRltDao.class);
        var authorization = mock(ActionAuthorization.class);
        var grants = mock(JdbcAuthorizationStore.class);
        var roles = mock(SysRoleDao.class);
        var dataPermissions = mock(PostPermissionSvc.class);

        var custom = new SysPost();
        custom.setId("custom-reader");
        custom.setDomainId(DOMAIN);
        custom.setPostName("R&D Knowledge Reader");
        custom.setPostType(PolicyTypes.BUSINESS_DATA);
        custom.setFullData(0);

        when(posts.queryList(argThat(c -> c != null && Integer.valueOf(PolicyTypes.OBJECT).equals(c.getPostType()))))
                .thenReturn(List.of());
        when(posts.queryList(argThat(c -> c != null && Integer.valueOf(PolicyTypes.BUSINESS_DATA).equals(c.getPostType()))))
                .thenReturn(List.of(custom));

        // Admin deliberately unchecked old column "heading_path" (omitted from JSON by PermissionPolicyDataForm).
        // "kind" and "structure_json" are newly added columns in this reconciliation.
        JSONObject passagePerms = new JSONObject();
        passagePerms.put("id", 1);
        passagePerms.put("space_id", 1);
        passagePerms.put("document_id", 1);
        passagePerms.put("text", 1);
        passagePerms.put("labels", 2);

        var passageFieldRow = new SysDataPermission();
        passageFieldRow.setId("dp-passage");
        passageFieldRow.setPostId("custom-reader");
        passageFieldRow.setClassName("episteme_passage");
        passageFieldRow.setDataType(2);
        passageFieldRow.setPermission(passagePerms.toJSONString());

        var passageRowRule = new SysDataPermission();
        passageRowRule.setId("dp-passage-row");
        passageRowRule.setPostId("custom-reader");
        passageRowRule.setClassName("episteme_passage");
        passageRowRule.setDataType(1);
        passageRowRule.setPermission("{\"field\":\"labels\",\"operator\":\"like\",\"value\":\"public\"}");

        var businessClassRow = new SysDataPermission();
        businessClassRow.setId("dp-person");
        businessClassRow.setPostId("custom-reader");
        businessClassRow.setClassName("person");
        businessClassRow.setDataType(2);
        businessClassRow.setPermission("{\"id\":1,\"name\":1}");

        when(dataPermissions.getAllDataPermissionByPostId("custom-reader", DOMAIN))
                .thenReturn(List.of(passageFieldRow, passageRowRule, businessClassRow));

        var newlyAdded = Map.of(
                "episteme_passage", Set.of("kind", "structure_json"),
                "episteme_assertion", Set.of("origin_assertion_id"));

        var result = new EpistemeGovernance(policies, posts, bindings, authorization, grants, roles, dataPermissions)
                .reconcile(DOMAIN, newlyAdded);

        assertTrue(result.changed());
        assertEquals(1, result.readPolicyChanges().size());
        var change = result.readPolicyChanges().getFirst();
        assertFalse(change.managed());
        assertTrue(change.addedTables().isEmpty());
        assertEquals(Set.of("episteme_passage"), change.addedColumnsByTable().keySet());
        assertEquals(Set.of("kind", "structure_json"), Set.copyOf(change.addedColumnsByTable().get("episteme_passage")));

        var captor = ArgumentCaptor.forClass(SysDataPermission.class);
        verify(dataPermissions, times(1)).saveOrUpdateDataPermission(captor.capture(), eq(DOMAIN));
        SysDataPermission saved = captor.getValue();
        assertEquals("episteme_passage", saved.getClassName());
        assertEquals(2, saved.getDataType());
        JSONObject updatedJson = JSON.parseObject(saved.getPermission());
        assertEquals(1, updatedJson.getIntValue("kind"));
        assertEquals(1, updatedJson.getIntValue("structure_json"));
        // Existing custom tier (group-only = 2) preserved.
        assertEquals(2, updatedJson.getIntValue("labels"));
        // Deliberately unchecked old column MUST remain absent (unauthorized).
        assertFalse(updatedJson.containsKey("heading_path"));
        assertFalse(updatedJson.containsKey("location"));
    }

    @Test void reconcileIsIdempotentWithZeroWritesWhenAlreadyAligned() {
        var policies = mock(PostSvc.class);
        var posts = mock(SysPostDao.class);
        var bindings = mock(SysRolePostRltDao.class);
        var authorization = mock(ActionAuthorization.class);
        var grants = mock(JdbcAuthorizationStore.class);
        var roles = mock(SysRoleDao.class);
        var dataPermissions = mock(PostPermissionSvc.class);

        var opPolicy = new SysPost();
        opPolicy.setId("op-policy");
        opPolicy.setDomainId(DOMAIN);
        opPolicy.setPostName(EpistemeGovernance.OPERATOR_POLICY_NAME);
        opPolicy.setPostType(PolicyTypes.OBJECT);

        var managed = new SysPost();
        managed.setId("managed-read");
        managed.setDomainId(DOMAIN);
        managed.setPostName(EpistemeGovernance.READ_POLICY_NAME);
        managed.setPostType(PolicyTypes.BUSINESS_DATA);
        managed.setFullData(0);

        when(posts.queryList(argThat(c -> c != null && Integer.valueOf(PolicyTypes.OBJECT).equals(c.getPostType()))))
                .thenReturn(List.of(opPolicy));
        when(posts.queryList(argThat(c -> c != null && Integer.valueOf(PolicyTypes.BUSINESS_DATA).equals(c.getPostType()))))
                .thenReturn(List.of(managed));

        var allGrants = new ArrayList<ObjectGrant>();
        for (String op : EpistemeActions.OPERATIONS) {
            allGrants.add(new ObjectGrant("op-policy",
                    new ObjectTarget(DOMAIN, Kind.ACTION, EpistemeActions.actionId(DOMAIN, op)),
                    Verb.EXECUTE, GrantScope.ALL));
        }
        allGrants.add(new ObjectGrant("op-policy",
                ApplicationCatalog.entryTarget(DOMAIN, "episteme", "episteme"), Verb.ENTER, null));
        when(grants.policyObjectGrants(DOMAIN, "op-policy")).thenReturn(allGrants);

        var allDataRows = new ArrayList<SysDataPermission>();
        for (var entry : EpistemeSchema.TABLES.entrySet()) {
            JSONObject cols = new JSONObject();
            entry.getValue().keySet().forEach(c -> cols.put(c, 1));
            var row = new SysDataPermission();
            row.setId("dp-" + entry.getKey());
            row.setPostId("managed-read");
            row.setClassName(entry.getKey());
            row.setDataType(2);
            row.setPermission(cols.toJSONString());
            allDataRows.add(row);
        }
        when(dataPermissions.getAllDataPermissionByPostId("managed-read", DOMAIN)).thenReturn(allDataRows);

        var result = new EpistemeGovernance(policies, posts, bindings, authorization, grants, roles, dataPermissions)
                .reconcile(DOMAIN, Map.of());

        assertFalse(result.changed());
        verify(grants, never()).grantObject(any());
        verify(dataPermissions, never()).saveOrUpdateDataPermission(any(), anyString());
    }
}
