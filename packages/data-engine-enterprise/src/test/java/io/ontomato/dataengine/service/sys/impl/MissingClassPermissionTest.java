package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.when;

import java.util.List;
import java.util.Map;
import java.util.Set;

import org.junit.jupiter.api.Test;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.service.sys.bean.EffectivePermissionView;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

class MissingClassPermissionTest {
    private static final String MISSING = "/removed/Order";

    private static void assertAbsent(UserDataPermission permission) {
        assertTrue(permission.getRowPermissionByClassName(MISSING).isEmpty());
        assertNull(permission.getFieldPermissionByClassName(MISSING));
        assertFalse(permission.getFullRowPermissions().contains(MISSING));
    }

    @Test
    void missingClassRulesLeaveTheMembersCurrentPermissionsIntact() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        UserDataPermission before = w.permissions.getDataPermission("emp1", "A");
        w.dataPolicy("removedPolicy", "A", "vip", MISSING, w.literal("old"), "{\"secret\":1}");

        UserDataPermission current = w.permissions.getDataPermission("emp1", "A");

        assertAbsent(current);
        assertEquals(before.getRowPermissionMQLByClassName("Order"), current.getRowPermissionMQLByClassName("Order"));
        assertEquals(before.getFieldPermissionByClassName("Order"), current.getFieldPermissionByClassName("Order"));
        assertEquals(current, w.view("emp1").effectiveDataPermission());
    }

    @Test
    void aMissingClassWithOnlyColumnPermissionsDoesNotAcquireFullRows() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        w.data.records().add(w.dataPermission("removedColumns", "staffPolicy", 2, MISSING, "{\"amount\":1}"));

        UserDataPermission current = w.permissions.getDataPermission("emp1", "A");

        assertAbsent(current);
        assertNotNull(current.getRowPermissionMQLByClassName("Order"));
        assertFalse(current.getFullRowPermissions().contains("Order"));
    }

    @Test
    void organizationSharesAndTheirSourcesExcludeTheSameMissingClass() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        w.grantTo(OrganizationWorld.holders(w.positionId("Head")), Set.of(),
                OrganizationWorld.subtree("sales"), OrganizationWorld.subtree("ops"));
        EffectivePermissionView before = w.view("boss");
        w.dataPolicy("removedSharedPolicy", "A", "opsRole", MISSING, w.literal("old"), "{\"secret\":1}");

        EffectivePermissionView current = w.view("boss");

        assertAbsent(current.subjectDataPermission());
        assertAbsent(current.managedOrganizationDataPermission());
        assertAbsent(current.effectiveDataPermission());
        assertEquals(before.managedOrganizationDataPermission(), current.managedOrganizationDataPermission());
        assertEquals(before.effectiveDataPermission(), current.effectiveDataPermission());
        assertFalse(current.organizationShares().isEmpty());
        current.organizationShares().forEach(share -> share.roles().forEach(role -> assertAbsent(role.rows())));
    }

    @Test
    void removedClassesStopContributingAndReappearWithoutRewritingStoredRules() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        Map<String, Object> schema = w.admin.getJSONRule("A");
        UserDataPermission before = w.permissions.getDataPermission("emp1", "A");
        int storedRules = w.data.records().size();
        when(w.admin.getJSONRule("A")).thenReturn(Map.of("classDef", List.of()));

        UserDataPermission absent = w.permissions.getDataPermission("emp1", "A");

        assertTrue(absent.getRowPermissions().isEmpty());
        assertTrue(absent.getFieldPermissions().isEmpty());
        assertTrue(absent.getFullRowPermissions().isEmpty());
        assertEquals(storedRules, w.data.records().size());
        when(w.admin.getJSONRule("A")).thenReturn(schema);
        assertEquals(before, w.permissions.getDataPermission("emp1", "A"));
    }

    @Test
    void anExistingClassWithABrokenRuleStillFails() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        var row = w.data.records().stream().filter(permission -> "staffPolicy-row".equals(permission.getId()))
                .findFirst().orElseThrow();
        for (String invalid : List.of("not-json",
                AccountFieldRowPermissionContractTest.rule("deletedField", "=", "account", "id"))) {
            row.setPermission(invalid);
            assertThrows(ServiceException.class, () -> w.permissions.getDataPermission("emp1", "A"));
            assertThrows(ServiceException.class, () -> w.view("boss"));
        }
    }

    @Test
    void unreadableMetadataDoesNotBecomeAnEmptyPermissionResult() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        when(w.admin.getJSONRule("A")).thenReturn(Map.of("classDef", "invalid"));
        assertThrows(ServiceException.class, () -> w.permissions.getDataPermission("emp1", "A"));
        assertThrows(ServiceException.class, () -> w.view("boss"));

        when(w.admin.getJSONRule("A")).thenThrow(new IllegalStateException("metadata unavailable"));
        assertThrows(IllegalStateException.class, () -> w.permissions.getDataPermission("emp1", "A"));
        assertThrows(IllegalStateException.class, () -> w.view("boss"));
    }

    @Test
    void savingARuleForAMissingClassIsStillRejected() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();

        assertThrows(ServiceException.class, () -> w.rowRules.validate(MISSING, w.literal("north"), "A"));
    }

    @Test
    void filteringMissingClassesKeepsExplicitAllDataGrants() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        w.posts.records().stream().filter(post -> "staffPolicy".equals(post.getId())).findFirst().orElseThrow()
                .setFullData(1);
        w.dataPolicy("removedSharedPolicy", "A", "staff", MISSING, w.literal("old"), "{\"secret\":1}");

        EffectivePermissionView current = w.view("boss");

        assertTrue(current.subjectDataPermission().isFullData());
        assertTrue(current.subjectDataPermission().getFullRowPermissions().contains("*"));
        assertTrue(current.managedOrganizationDataPermission().getFullRowPermissions().contains("*"));
        assertFalse(current.managedOrganizationDataPermission().isFullData());
        assertAbsent(current.effectiveDataPermission());
    }
}
