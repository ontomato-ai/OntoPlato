package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;

import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.Test;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeImport;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

/**
 * Parameterized row rules that reference account profile fields or same-named custom attributes, resolved through
 * the real effective-permission chain for a member and for an aggregating manager.
 */
class AccountFieldRowPermissionContractTest {

    /** A one-comparison row condition whose value is the given reference text. */
    static String rule(String field, String operator, String source, String attribute) {
        return "{\"operator\":\"logic\",\"and\":[{\"field\":\"" + field + "\",\"operator\":\"" + operator
                + "\",\"value\":\"{{" + source + "." + attribute + "}}\"}]}";
    }

    static java.util.Set<String> visible(UserDataPermission permission, String policyId, String field, String... candidates) {
        UserDataPermission selected = new UserDataPermission();
        permission.getRowPermissions().stream().filter(row -> policyId.equals(row.getPostId()))
                .forEach(row -> selected.addRowPermission(row.getPostId(), row.getClassName(), row.getCustomMqlFragment()));
        return PermissionQueryFixture.rows(selected, field, List.of(candidates));
    }

    static SysUser user(OrganizationWorld w, String id) {
        return w.users.records().stream().filter(u -> u.getId().equals(id)).findFirst().orElseThrow();
    }

    /** A data policy granted directly to one member. */
    static void direct(OrganizationWorld w, String policyId, String userId, String rowRule) {
        w.role(policyId + "Role", "A");
        w.dataPolicy(policyId, "A", policyId + "Role", rowRule, "{\"amount\":1}");
        w.directRoles.records().add(SysRoleUserRlt.builder().id(policyId + userId).userId(userId)
                .roleId(policyId + "Role").build());
    }

    @Test
    void everyAccountFieldIsReadFromTheMembersOwnProfile() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        SysUser emp1 = user(w, "emp1");
        emp1.setLoginCode("zhang.san"); emp1.setUserName("Zhang San"); emp1.setMobileNumber("13800000000");
        emp1.setEmail("zs@corp.example"); emp1.setImsAdress("im:zs"); emp1.setNotes("E001");
        List<String[]> expected = List.of(new String[] { "id", "emp1" }, new String[] { "loginCode", "zhang.san" },
                new String[] { "userName", "Zhang San" }, new String[] { "mobileNumber", "13800000000" },
                new String[] { "email", "zs@corp.example" }, new String[] { "imsAdress", "im:zs" },
                new String[] { "notes", "E001" });
        for (String[] pair : expected) direct(w, "p-" + pair[0], "emp1", rule("owner", "=", "account", pair[0]));

        UserDataPermission subject = w.view("emp1").subjectDataPermission();

        for (String[] pair : expected) {
            assertEquals(java.util.Set.of(pair[1]), visible(subject, "p-" + pair[0], "owner", pair[1], "other-account"), pair[0]);
        }
    }

    @Test
    void onePermissionResolutionReadsTheDomainModelOnlyOnce() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        clearInvocations(w.admin);

        w.view("emp1");

        verify(w.admin, times(1)).getJSONRule("A");
    }

    @Test
    void aCustomAttributeNamedLikeAnAccountFieldKeepsItsOwnValuesInItsOwnDomain() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        user(w, "emp1").setEmail("account@corp.example");
        w.customAttr("emp1", "A", "email", "custom-a@corp.example");
        // emp1 is also a member of domain B; values saved there never reach a domain A rule.
        w.customAttr("emp1", "B", "email", "custom-b@corp.example");
        direct(w, "custom", "emp1", rule("owner", "in", "principal", "email"));
        direct(w, "account", "emp1", rule("owner", "=", "account", "email"));

        UserDataPermission subject = w.view("emp1").subjectDataPermission();

        String[] candidates = {"custom-a@corp.example", "custom-b@corp.example", "account@corp.example", "other"};
        assertEquals(java.util.Set.of("custom-a@corp.example"), visible(subject, "custom", "owner", candidates));
        assertEquals(java.util.Set.of("account@corp.example"), visible(subject, "account", "owner", candidates));
    }

    @Test
    void aManagerAggregatesTheCurrentAccountValuesOfCoveredMembersAndSkipsMissingOnes() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        w.role("mailRole", "A");
        w.dataPolicy("mailPolicy", "A", "mailRole", rule("owner", "=", "account", "email"), "{\"amount\":1}");
        w.grant("subtree", "sales", "mailRole", "A");
        user(w, "emp1").setEmail("emp1@corp.example");
        user(w, "emp2").setEmail("emp2@corp.example");
        user(w, "opsEmp").setEmail("ops@corp.example");
        // boss and deputy have no email: they are skipped without dropping the others.

        String[] candidates = {"emp1@corp.example", "emp2@corp.example", "emp2-new@corp.example", "ops@corp.example", "other"};
        assertEquals(java.util.Set.of("emp1@corp.example", "emp2@corp.example"),
                visible(w.view("boss").managedOrganizationDataPermission(), "mailPolicy", "owner", candidates));
        user(w, "emp2").setEmail("emp2-new@corp.example");
        assertEquals(java.util.Set.of("emp1@corp.example", "emp2-new@corp.example"),
                visible(w.view("boss").managedOrganizationDataPermission(), "mailPolicy", "owner", candidates));
        assertEquals(java.util.Set.of(), visible(w.view("deputy").subjectDataPermission(), "mailPolicy", "owner", candidates));
    }

    @Test
    void importedAttributesReachTheMemberAndTheAggregatingManager() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();

        w.userSvc.importPermissionAttributes(List.of(
                new PermissionAttributeImport("emp1", Map.of("region", List.of("north-a", "north-b"))),
                new PermissionAttributeImport("emp2", Map.of("region", List.of()))), "A");

        String[] candidates = {"north-a", "north-b", "north", "south", "hq", "hq2", "other"};
        assertEquals(java.util.Set.of("north-a", "north-b"),
                visible(w.view("emp1").subjectDataPermission(), "staffPolicy", "region", candidates));
        assertEquals(java.util.Set.of("north-a", "north-b", "hq", "hq2"),
                visible(w.view("boss").managedOrganizationDataPermission(), "staffPolicy", "region", candidates));
        assertEquals(java.util.Set.of(), visible(w.view("emp2").subjectDataPermission(), "staffPolicy", "region", candidates));
    }

    @Test
    void invalidReferencesFieldsAndTypesAreRejectedWhenSaved() {
        ParameterizedRowPermissionSvc rules = assertDoesNotThrow(OrganizationWorld::staffed).rowRules;
        // No advance field mark is needed any more.
        assertDoesNotThrow(() -> rules.validate("Order", rule("region", "in", "principal", "region"), "A"));
        assertDoesNotThrow(() -> rules.validate("Order", rule("owner", "=", "account", "loginCode"), "A"));
        assertDoesNotThrow(() -> rules.validate("Order", rule("owner", "like", "account", "email"), "A"));

        for (String invalid : List.of(
                rule("owner", "=", "account", "loginPasswd"),
                rule("owner", "=", "account", "name"),
                rule("owner", "=", "principal", "id"),
                rule("owner", "=", "principal", "NAME"),
                rule("owner", "=", "profile", "email"),
                rule("owner", "like", "principal", "region"),
                rule("owner", "in", "account", "email"),
                rule("amount", "=", "account", "id"),
                rule("missing", "=", "account", "id"))) {
            assertThrows(ServiceException.class, () -> rules.validate("Order", invalid, "A"), invalid);
        }
    }

    @Test
    void aStoredObjectReferenceFailsInsteadOfMatchingNothingOrEverything() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        // The 4.0 object form is only read by the one-time upgrade; normal resolution rejects it.
        direct(w, "legacy", "emp1", "{\"operator\":\"logic\",\"and\":[{\"field\":\"owner\",\"operator\":\"=\","
                + "\"value\":{\"source\":\"account\",\"attribute\":\"id\"}}]}");

        assertThrows(ServiceException.class, () -> w.view("emp1"));
    }
}
