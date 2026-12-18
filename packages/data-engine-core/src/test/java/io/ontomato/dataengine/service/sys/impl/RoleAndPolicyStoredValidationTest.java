package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.util.List;
import java.util.Map;
import java.util.Objects;

import org.junit.jupiter.api.Test;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.PostSvc;

class RoleAndPolicyStoredValidationTest {
    private static final String DOMAIN = "d1";
    private static final String ROOT = "0";

    private final SysRoleDao roleDao = mock(SysRoleDao.class);
    private final SysPostDao postDao = mock(SysPostDao.class);
    private final RoleSvcImpl roles = new RoleSvcImpl(null, roleDao, null, null, postDao, null, null, null);
    private final PostSvcImpl policies = new PostSvcImpl(postDao, null, null, mock(DomainMemberPolicy.class));

    @Test
    void ordinaryRoleSaveAllowsALegacyTypeAndKeepsTheAdminForAnOmittedType() {
        var administrator = role("admin", "Administrator", 1);
        var ordinary = role("reader", "Reader", 0);
        existingRoles(administrator, ordinary);

        var renamed = role("reader", "Analyst", 7);
        var adminDescription = role("admin", "Administrator", null);
        assertEquals("reader", roles.saveOrUpdate(renamed));
        assertEquals("admin", roles.saveOrUpdate(adminDescription));

        verify(roleDao).update("reader", renamed);
        verify(roleDao).update("admin", adminDescription);
    }

    @Test
    void ordinaryRoleSaveTreatsAnOmittedDescriptionAsEmpty() {
        existingRoles(role("admin", "Administrator", 1));
        var created = role(null, "Reader", 0);
        created.setRoleDesc(null);
        when(roleDao.insert(created)).thenReturn("reader");

        assertEquals("reader", roles.saveOrUpdate(created));

        verify(roleDao).insert(created);
    }

    @Test
    void ordinaryRoleSaveRejectsDuplicateNamePromotionAndLastAdminDemotion() {
        existingRoles(role("admin", "Administrator", 1), role("reader", "Reader", 0));
        var duplicate = assertThrows(OwnerRefusal.class,
                () -> roles.saveOrUpdate(role("reader", "Administrator", 0)));
        assertEquals("ROLE_NAME_EXISTS", duplicate.code());
        assertTrue(assertThrows(ServiceException.class, () -> roles.saveOrUpdate(role("reader", "Reader", 1)))
                .getMessage().contains("Cannot change role reader to administrator"));
        assertTrue(assertThrows(ServiceException.class, () -> roles.saveOrUpdate(role("admin", "Administrator", 0)))
                .getMessage().contains("exactly one administrator role"));
        verify(roleDao, never()).update(anyString(), any());
    }

    @Test
    void restoreRolesKeepsALegacyTypeDespiteDifferentLiveNames() {
        var admin = role("admin", "Administrator", 1);
        var member = role("member", DomainMemberPolicy.ROLE_NAME, DomainMemberPolicy.ROLE_TYPE);
        var reader = role("reader", "Reader", 7);
        existingRoles(role("admin", "Reader", 1));

        roles.restoreRoles(DOMAIN, List.of(admin, member, reader));

        verify(roleDao).updateStoredRow(admin);
        verify(roleDao).insertStoredRow(member);
        verify(roleDao).insertStoredRow(reader);
    }

    @Test
    void restoreRolesRejectsInvalidNamesAndAdminCountsBeforeWriting() {
        var admin = role("admin", "Administrator", 1);
        var member = role("member", DomainMemberPolicy.ROLE_NAME, DomainMemberPolicy.ROLE_TYPE);
        var duplicate = role("reader", "Administrator", 0);
        var secondAdmin = role("second", "Second", 1);

        var duplicateName = assertThrows(OwnerFieldRefusal.class,
                () -> roles.restoreRoles(DOMAIN, List.of(admin, member, duplicate)));
        assertEquals("/rows/2", rowField(duplicateName));
        assertTrue(duplicateName.getMessage().contains("Change role_name for role reader"));
        var second = assertThrows(OwnerFieldRefusal.class,
                () -> roles.restoreRoles(DOMAIN, List.of(admin, member, secondAdmin)));
        assertEquals("/rows/2", rowField(second));
        assertTrue(second.getMessage().contains("role second") && second.getMessage().contains("Set role_type"));
        String missing = assertThrows(ServiceException.class, () -> roles.restoreRoles(DOMAIN, List.of(member)))
                .getMessage();
        assertTrue(missing.contains(DOMAIN) && missing.contains("Set role_type"));
        verifyNoInteractions(roleDao);
    }

    @Test
    void ordinaryPolicySaveAcceptsAKnownTypeAndAnAcyclicParent() {
        existingPolicies(Map.of("parent", policy("parent", ROOT, PolicyTypes.MANAGEMENT)));
        var child = policy(null, "parent", PolicyTypes.OBJECT);
        when(postDao.saveOrUpdate(child)).thenReturn("child");

        assertEquals("child", policies.saveOrUpdate(child));

        verify(postDao).saveOrUpdate(child);
    }

    @Test
    void ordinaryPolicySaveRejectsUnknownTypeSelfParentAndDescendantParent() {
        existingPolicies(Map.of(
                "parent", policy("parent", ROOT, PolicyTypes.MANAGEMENT),
                "child", policy("child", "parent", PolicyTypes.OBJECT),
                "grandchild", policy("grandchild", "child", PolicyTypes.OBJECT)));

        assertTrue(assertThrows(ServiceException.class, () -> policies.saveOrUpdate(policy("parent", ROOT, 99)))
                .getMessage().contains("Change post_type"));
        for (String parent : List.of("parent", "grandchild")) {
            var request = policy("parent", parent, PolicyTypes.MANAGEMENT);
            var refusal = assertThrows(OwnerRefusal.class, () -> policies.saveOrUpdate(request));
            assertEquals("POLICY_PARENT_CYCLE", refusal.code());
        }
        verify(postDao, never()).saveOrUpdate(any());
    }

    @Test
    void ordinaryPolicySaveRejectsDuplicateNameWithinSameTypeAndAllowsSameNameAcrossTypes() {
        var existingObj = namedPolicy("p-obj", ROOT, PolicyTypes.OBJECT, "对象权限");
        var parentMgmt = namedPolicy("p-parent", ROOT, PolicyTypes.MANAGEMENT, "父策略");
        var existingMgmt = namedPolicy("p-mgmt", "p-parent", PolicyTypes.MANAGEMENT, "架构数据");
        existingPolicies(Map.of(
                "p-obj", existingObj,
                "p-parent", parentMgmt,
                "p-mgmt", existingMgmt));

        // Same name + same type (even under a different parent) is refused on /postName.
        var dupMgmt = namedPolicy(null, ROOT, PolicyTypes.MANAGEMENT, " 架构数据 ");
        var zhRefusal = assertThrows(OwnerFieldRefusal.class, () -> policies.saveOrUpdate(dupMgmt, "zh-CN"));
        assertEquals(PostSvc.POLICY_NAME_EXISTS, zhRefusal.code());
        assertEquals("该类型下已有同名策略", zhRefusal.getMessage());
        assertEquals("/postName", zhRefusal.errors().getFirst().get("field").asText());
        assertEquals("already_exists", zhRefusal.errors().getFirst().get("code").asText());
        assertEquals("该类型下已有同名策略", zhRefusal.errors().getFirst().get("message").asText());

        // Same name + different type is allowed.
        var crossType = namedPolicy(null, ROOT, PolicyTypes.MANAGEMENT, "对象权限");
        when(postDao.saveOrUpdate(crossType)).thenReturn("p-new");
        assertEquals("p-new", policies.saveOrUpdate(crossType, "zh-CN"));

        // Updating the same policy without colliding is allowed.
        var selfUpdate = namedPolicy("p-obj", ROOT, PolicyTypes.OBJECT, "对象权限");
        when(postDao.saveOrUpdate(selfUpdate)).thenReturn("p-obj");
        assertEquals("p-obj", policies.saveOrUpdate(selfUpdate, "zh-CN"));

        // Renaming a policy to another policy's name of the same type is refused.
        var renameConflict = namedPolicy("p-parent", ROOT, PolicyTypes.MANAGEMENT, "架构数据");
        var enRefusal = assertThrows(OwnerFieldRefusal.class, () -> policies.saveOrUpdate(renameConflict, "en"));
        assertEquals(PostSvc.POLICY_NAME_EXISTS, enRefusal.code());
        assertEquals("/postName", enRefusal.errors().getFirst().get("field").asText());
        assertEquals("A policy with this name already exists for this policy type.", enRefusal.getMessage());
    }

    @Test
    void createPresetPolicySuffixesDuplicateNamesWithinSameTypeAndPreservesFullData() {
        var existingData = namedPolicy("p-data", ROOT, PolicyTypes.BUSINESS_DATA, "All Data Permissions");
        var existingData2 = namedPolicy("p-data-2", ROOT, PolicyTypes.BUSINESS_DATA, "All Data Permissions 2");
        existingPolicies(Map.of("p-data", existingData, "p-data-2", existingData2));

        var duplicate = namedPolicy(null, ROOT, PolicyTypes.BUSINESS_DATA, "All Data Permissions");
        duplicate.setFullData(1);
        when(postDao.insert(duplicate)).thenReturn("p-preset-3");
        assertEquals("p-preset-3", policies.createPresetPolicy(duplicate));
        assertEquals("All Data Permissions 3", duplicate.getPostName());
        assertEquals(1, duplicate.getFullData());
        verify(postDao).insert(duplicate);

        var otherType = namedPolicy(null, ROOT, PolicyTypes.OBJECT, "All Data Permissions");
        otherType.setFullData(1);
        when(postDao.insert(otherType)).thenReturn("p-preset-obj");
        assertEquals("p-preset-obj", policies.createPresetPolicy(otherType));
        assertEquals("All Data Permissions", otherType.getPostName());
        assertEquals(1, otherType.getFullData());
        verify(postDao).insert(otherType);
    }

    @Test
    void restorePoliciesEnforcesUniquenessPerTypeNotPerParent() {
        var obj = namedPolicy("p-obj", ROOT, PolicyTypes.OBJECT, "Shared Name");
        var mgmt = namedPolicy("p-mgmt", ROOT, PolicyTypes.MANAGEMENT, "Shared Name");
        existingPolicies(Map.of());

        policies.restorePolicies(DOMAIN, List.of(obj, mgmt), Map.of());
        verify(postDao).insertStoredRow(obj);
        verify(postDao).insertStoredRow(mgmt);

        var parent = namedPolicy("p-parent", ROOT, PolicyTypes.OBJECT, "Parent");
        var dupUnderOtherParent = namedPolicy("p-dup-1", "p-parent", PolicyTypes.OBJECT, "Shared Name");
        var dupWithSpaces = namedPolicy("p-dup-2", ROOT, PolicyTypes.OBJECT, " Shared Name ");
        var packageIds = Map.of("p-obj", "src-obj", "p-parent", "src-parent", "p-dup-1", "src-dup-1", "p-dup-2", "src-dup-2");
        var refusal = assertThrows(OwnerFieldRefusal.class,
                () -> policies.restorePolicies(DOMAIN, List.of(obj, parent, dupUnderOtherParent, dupWithSpaces), packageIds));
        assertEquals("/rows/2", rowField(refusal));
        assertTrue(refusal.getMessage().contains("Duplicate policy name 'Shared Name' for policy type 3 (entry-and-object)"),
                refusal::getMessage);
        assertTrue(refusal.getMessage().contains("[src-obj, src-dup-1, src-dup-2]"), refusal::getMessage);
        assertFalse(refusal.getMessage().contains("p-obj") || refusal.getMessage().contains("p-dup-"), refusal::getMessage);
    }

    @Test
    void restorePoliciesValidatesAgainstTheCompleteSnapshotAndKeepsExistingIds() {
        var parent = policy("parent", ROOT, PolicyTypes.MANAGEMENT);
        var child = policy("child", "parent", PolicyTypes.OBJECT);
        existingPolicies(Map.of("parent", policy("parent", "child", PolicyTypes.MANAGEMENT)));

        policies.restorePolicies(DOMAIN, List.of(parent, child), Map.of());

        verify(postDao).updateStoredRow(parent);
        verify(postDao).insertStoredRow(child);
    }

    @Test
    void restorePoliciesRejectsUnknownTypeAndMultiNodeCycleBeforeWriting() {
        var badType = assertThrows(OwnerFieldRefusal.class, () -> policies.restorePolicies(DOMAIN, List.of(
                policy("first", ROOT, PolicyTypes.MANAGEMENT), policy("bad-type", ROOT, 99)), Map.of()));
        assertEquals("/rows/1", rowField(badType));
        assertTrue(badType.getMessage().contains("bad-type") && badType.getMessage().contains("Change post_type"));

        var cycle = assertThrows(OwnerFieldRefusal.class, () -> policies.restorePolicies(DOMAIN, List.of(
                policy("a", "b", PolicyTypes.MANAGEMENT),
                policy("b", "c", PolicyTypes.MANAGEMENT),
                policy("c", "a", PolicyTypes.MANAGEMENT)), Map.of()));
        assertEquals("/rows/0", rowField(cycle));
        assertTrue(cycle.getMessage().contains("Policy a") && cycle.getMessage().contains("Change parent_id"));
        verifyNoInteractions(postDao);
    }

    @Test
    void restoreReportsTheRowEvenWhenTheOwnersErrorOmitsAnId() {
        var admin = role("admin", "Administrator", 1);
        var invalid = role("long-name", "x".repeat(51), 0);

        var refusal = assertThrows(OwnerFieldRefusal.class, () -> roles.restoreRoles(DOMAIN, List.of(admin, invalid)));

        assertEquals("/rows/1", rowField(refusal));
        assertEquals("Role name cannot exceed 50 characters.", refusal.getMessage());
        verifyNoInteractions(roleDao);
    }

    @Test
    void restoreReportsTheRejectedRoleLinkRow() {
        var postLink = SysRolePostRlt.builder().id("relation").roleId("missing").postId("policy").build();
        var userLink = SysRoleUserRlt.builder().id("relation").roleId("missing").userId("member").build();

        var policyRefusal = assertThrows(OwnerFieldRefusal.class,
                () -> roles.restoreRolePosts(DOMAIN, List.of(postLink)));
        var memberRefusal = assertThrows(OwnerFieldRefusal.class,
                () -> roles.restoreRoleUsers(DOMAIN, List.of(userLink)));

        assertEquals("/rows/0", rowField(policyRefusal));
        assertEquals("/rows/0", rowField(memberRefusal));
    }

    @Test
    void savingFullDataClearsStoredDetailsAndTurningItOffCannotReviveLegacyRows() {
        var details = mock(io.ontomato.dataengine.service.sys.PostPermissionSvc.class);
        var owner = new PostSvcImpl(postDao, details, null, mock(DomainMemberPolicy.class));
        var current = namedPolicy("p-data", ROOT, PolicyTypes.BUSINESS_DATA, "Data");
        current.setFullData(0);
        existingPolicies(Map.of(current.getId(), current));

        var enable = namedPolicy(current.getId(), ROOT, PolicyTypes.BUSINESS_DATA, "Data");
        enable.setFullData(1);
        when(postDao.saveOrUpdate(enable)).thenReturn(current.getId());
        assertEquals(current.getId(), owner.saveOrUpdate(enable));
        verify(details).deleteDataPermissionByPost(current.getId(), DOMAIN);

        current.setFullData(1);
        var disable = namedPolicy(current.getId(), ROOT, PolicyTypes.BUSINESS_DATA, "Data");
        disable.setFullData(0);
        when(postDao.saveOrUpdate(disable)).thenReturn(current.getId());
        assertEquals(current.getId(), owner.saveOrUpdate(disable));
        verify(details, times(2)).deleteDataPermissionByPost(current.getId(), DOMAIN);
        verify(details, never()).saveOrUpdateDataPermission(any(), anyString());
    }

    @Test
    void postPermissionSvcReturnsEmptyRulesAndRefusesEditsForFullDataPolicies() {
        var fullData = policy("p-full", ROOT, PolicyTypes.BUSINESS_DATA);
        fullData.setFullData(1);
        when(postDao.getById("p-full")).thenReturn(fullData);
        var dataPermissionDao = mock(io.ontomato.dataengine.dao.sys.SysDataPermissionDao.class);
        var rowPermissionSvc = mock(ParameterizedRowPermissionSvc.class);
        var service = new PostPermissionSvcImpl(postDao, dataPermissionDao, rowPermissionSvc);

        assertTrue(service.getAllDataPermissionByPostId("p-full", DOMAIN).isEmpty());
        verifyNoInteractions(dataPermissionDao);

        var rule = new io.ontomato.dataengine.dao.sys.SysDataPermission();
        rule.setId("dp-1");
        rule.setPostId("p-full");
        rule.setClassName("Order");
        rule.setDataType(2);
        rule.setPermission("{\"id\":1}");

        var saveRefusal = assertThrows(io.ontomato.dataengine.service.OwnerRefusal.class,
                () -> service.saveOrUpdateDataPermission(rule, DOMAIN));
        assertEquals("POLICY_FULL_DATA_READ_ONLY", saveRefusal.code());

        when(dataPermissionDao.getById("dp-1")).thenReturn(rule);
        var deleteRefusal = assertThrows(io.ontomato.dataengine.service.OwnerRefusal.class,
                () -> service.deleteDataPermissionById("dp-1", DOMAIN));
        assertEquals("POLICY_FULL_DATA_READ_ONLY", deleteRefusal.code());
    }

    private static String rowField(OwnerFieldRefusal refusal) {
        return refusal.errors().getFirst().get("field").asText();
    }

    private void existingRoles(SysRole... rows) {
        for (SysRole row : rows) when(roleDao.getById(row.getId())).thenReturn(row);
        when(roleDao.queryList(any())).thenAnswer(invocation -> {
            CSysRole query = invocation.getArgument(0);
            return List.of(rows).stream()
                    .filter(row -> query.getRoleNameEqual() == null || query.getRoleNameEqual().equals(row.getRoleName()))
                    .filter(row -> query.getRoleType() == null || Objects.equals(query.getRoleType(), row.getRoleType()))
                    .toList();
        });
    }

    private void existingPolicies(Map<String, SysPost> rows) {
        when(postDao.getById(anyString())).thenAnswer(invocation -> rows.get(invocation.getArgument(0)));
        when(postDao.queryList(any(CSysPost.class))).thenAnswer(invocation -> {
            CSysPost query = invocation.getArgument(0);
            return rows.values().stream()
                    .filter(row -> query.getDomainIdEqual() == null || query.getDomainIdEqual().equals(row.getDomainId()))
                    .filter(row -> query.getPostType() == null || Objects.equals(query.getPostType(), row.getPostType()))
                    .filter(row -> query.getPostNameEqual() == null || query.getPostNameEqual().equals(row.getPostName()))
                    .filter(row -> query.getParentIdEqual() == null || query.getParentIdEqual().equals(row.getParentId()))
                    .toList();
        });
    }

    private static SysPost namedPolicy(String id, String parent, int type, String name) {
        var policy = policy(id, parent, type);
        policy.setPostName(name);
        return policy;
    }

    private static SysRole role(String id, String name, Integer type) {
        var role = new SysRole();
        role.setId(id);
        role.setRoleName(name);
        role.setRoleType(type);
        role.setRoleDesc("");
        role.setDomainId(DOMAIN);
        return role;
    }

    private static SysPost policy(String id, String parent, int type) {
        var policy = new SysPost();
        policy.setId(id);
        policy.setPostName(id == null ? "New policy" : id);
        policy.setPostType(type);
        policy.setParentId(parent);
        policy.setDomainId(DOMAIN);
        return policy;
    }
}
