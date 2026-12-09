package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.sys.impl.AccountFieldRowPermissionContractTest.direct;
import static io.ontomato.dataengine.service.sys.impl.AccountFieldRowPermissionContractTest.rule;
import static io.ontomato.dataengine.service.sys.impl.AccountFieldRowPermissionContractTest.user;
import static io.ontomato.dataengine.service.sys.impl.AccountFieldRowPermissionContractTest.visible;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.util.List;
import java.util.Map;
import java.util.Set;

import org.junit.jupiter.api.Test;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeImport;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

/**
 * User attributes derived from an ontology class: a row rule written as {@code {{principal.<name>}}} binds the
 * values read from the source class for the member's account, through the real effective-permission chain.
 */
class DerivedUserAttributeTest {

    private static final String RULE = rule("owner", "in", "principal", "empNo");
    private static final String[] CANDIDATES = {"E001", "E009", "E002", "E003", "other"};

    /** emp1 has two employee records, emp2 one, opsEmp one; the match is on the enterprise WeChat account. */
    private static OrganizationWorld world() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        user(w, "emp1").setLoginCode("zhangsan");
        user(w, "emp2").setLoginCode("lisi");
        user(w, "opsEmp").setLoginCode("wangwu");
        w.sourceRecords.add(Map.of("wecom", "zhangsan", "empNo", "E001"));
        w.sourceRecords.add(Map.of("wecom", "zhangsan", "empNo", "E009"));
        w.sourceRecords.add(Map.of("wecom", "lisi", "empNo", "E002"));
        w.sourceRecords.add(Map.of("wecom", "wangwu", "empNo", "E003"));
        w.derive("empNo", "wecom", "loginCode", "empNo");
        return w;
    }

    @Test
    void aMemberSeesTheRowsOfEveryValueDerivedFromTheirAccount() throws Exception {
        OrganizationWorld w = world();
        direct(w, "p", "emp1", RULE);

        assertEquals(Set.of("E001", "E009"), visible(w.view("emp1").subjectDataPermission(), "p", "owner", CANDIDATES));
        // The source class is read with full data access, never with the member's own data permission.
        verify(w.dsl).executeV1ForDomain(any(), argThat(permission -> permission.isFullData()), eq("A"));
    }

    @Test
    void aChangedSourceRecordTakesEffectWithoutAnySynchronization() throws Exception {
        OrganizationWorld w = world();
        direct(w, "p", "emp1", RULE);
        assertEquals(Set.of("E001", "E009"), visible(w.view("emp1").subjectDataPermission(), "p", "owner", CANDIDATES));

        w.sourceRecords.removeIf(record -> "E009".equals(record.get("empNo")));

        assertEquals(Set.of("E001"), visible(w.view("emp1").subjectDataPermission(), "p", "owner", CANDIDATES));
    }

    @Test
    void aMemberWithoutAMatchingRecordGetsNoRowsFromTheRule() throws Exception {
        OrganizationWorld w = world();
        user(w, "emp1").setLoginCode("nobody");
        direct(w, "p", "emp1", RULE);

        assertEquals(Set.of(), visible(w.view("emp1").subjectDataPermission(), "p", "owner", CANDIDATES));
    }

    @Test
    void aManagerAggregatesTheDerivedValuesOfCoveredMembers() throws Exception {
        OrganizationWorld w = world();
        w.role("empRole", "A");
        w.dataPolicy("empPolicy", "A", "empRole", RULE, "{\"amount\":1}");
        w.grant("subtree", "sales", "empRole", "A");

        // emp1 and emp2 are in sales and below; opsEmp is not covered.
        assertEquals(Set.of("E001", "E009", "E002"),
                visible(w.view("boss").managedOrganizationDataPermission(), "empPolicy", "owner", CANDIDATES));
    }

    @Test
    void aSourceThatCannotBeReadFailsThePermissionInsteadOfHidingRows() throws Exception {
        OrganizationWorld w = world();
        direct(w, "p", "emp1", RULE);
        doReturn(Map.of("error", "relation does not exist")).when(w.dsl).executeV1ForDomain(any(), any(), anyString());

        assertThrows(ServiceException.class, () -> w.view("emp1").subjectDataPermission());
    }

    @Test
    void aTruncatedSourceReadIsAnErrorNotAPartialValue() throws Exception {
        OrganizationWorld w = world();
        direct(w, "p", "emp1", RULE);
        doReturn(Map.of("data", List.of(Map.of(
                "answer", List.of(Map.of("matched", "zhangsan", "value", "E001")), "truncated", true))))
                .when(w.dsl).executeV1ForDomain(any(), any(), anyString());

        assertThrows(ServiceException.class, () -> w.view("emp1").subjectDataPermission());
    }

    @Test
    void membersCannotStoreValuesUnderADerivedName() throws Exception {
        OrganizationWorld w = world();

        assertThrows(ServiceException.class, () -> w.userSvc.importPermissionAttributes(
                List.of(new PermissionAttributeImport("emp1", Map.of("empNo", List.of("E777")))), "A"));
        assertThrows(ServiceException.class, () -> w.userSvc.replacePermissionAttributes(
                "emp1", Map.of("empNo", List.of("E777")), "A"));
        assertTrue(w.attrs.records().stream().noneMatch(attr -> "empNo".equals(attr.getAttrName())));
    }

    /** A permission service in which only {@code admin} administers domain A and {@code analyst} reads all data. */
    private static io.ontomato.dataengine.service.sys.UserPermissionSvc definers() {
        var definers = org.mockito.Mockito.mock(io.ontomato.dataengine.service.sys.UserPermissionSvc.class);
        when(definers.resolveRoles(anyString(), eq("A")))
                .thenReturn(new io.ontomato.dataengine.service.sys.RoleResolution(Set.of(), Set.of(), null, false));
        when(definers.resolveRoles("admin", "A"))
                .thenReturn(new io.ontomato.dataengine.service.sys.RoleResolution(Set.of(), Set.of(), null, true));
        when(definers.getDataPermission(anyString(), eq("A"))).thenReturn(new UserDataPermission());
        var all = new UserDataPermission();
        all.setFullData(true);
        when(definers.getDataPermission("analyst", "A")).thenReturn(all);
        return definers;
    }

    @Test
    void aDefinitionIsCheckedAgainstTheSourceClassAndStoredValues() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        w.definers = definers();
        when(w.admin.getJSONRule(anyString())).thenReturn(Map.of("classDef", List.of(Map.of("className", "Employee",
                "attrs", List.of(Map.of("name", "wecom", "type", "varchar"), Map.of("name", "empNo", "type", "text"),
                        Map.of("name", "age", "type", "int"))))));
        PermissionAttributeSources sources = w.attributeSources;

        for (PermissionAttributeSource invalid : List.of(
                new PermissionAttributeSource("empNo", "Missing", "wecom", "loginCode", "empNo", "exact"),
                new PermissionAttributeSource("empNo", "Employee", "missing", "loginCode", "empNo", "exact"),
                new PermissionAttributeSource("empNo", "Employee", "wecom", "loginCode", "age", "exact"),
                new PermissionAttributeSource("empNo", "Employee", "wecom", "loginPasswd", "empNo", "exact"),
                // A display name or contact field can be shared, which would hand one person's values to another.
                new PermissionAttributeSource("empNo", "Employee", "wecom", "userName", "empNo", "exact"),
                new PermissionAttributeSource("empNo", "Employee", "wecom", "email", "empNo", "exact"),
                new PermissionAttributeSource("id", "Employee", "wecom", "loginCode", "empNo", "exact"),
                new PermissionAttributeSource("empNo", "Employee", "wecom", "loginCode", "empNo", "fuzzy"))) {
            assertThrows(ServiceException.class, () -> sources.save(invalid, "A", "admin"), invalid.toString());
        }

        w.customAttr("emp1", "A", "empNo", "E001");
        assertThrows(ServiceException.class,
                () -> sources.save(new PermissionAttributeSource("empNo", "Employee", "wecom", "loginCode", "empNo", "exact"), "A", "admin"));

        w.customAttr("emp1", "A", "empNo");
        sources.save(new PermissionAttributeSource(" empNo ", "Employee", "wecom", "loginCode", "empNo", null), "A", "admin");
        // Omitting the match mode means exact.
        assertEquals("exact", sources.list("A").get(0).match());
        sources.save(new PermissionAttributeSource("empNo", "Employee", "wecom", "id", "empNo", "exact"), "A", "analyst");
        assertEquals(List.of(new PermissionAttributeSource("empNo", "Employee", "wecom", "id", "empNo", "exact")),
                sources.list("A"));
        assertEquals(List.of(), sources.list("B"));

        var catalog = w.userSvc.getPermissionAttributeCatalog("A");
        assertTrue(catalog.custom().stream().noneMatch(parameter -> "empNo".equals(parameter.name())));
        assertEquals("{{principal.empNo}}", catalog.derived().get(0).reference());
        assertEquals("Employee", catalog.derived().get(0).source().className());

        sources.delete("empNo", "A", "admin");
        assertEquals(List.of(), sources.list("A"));
    }

    @Test
    void onlyADomainAdministratorOrAFullDataReaderDefinesOrRemovesADerivedAttribute() throws Exception {
        OrganizationWorld w = world();
        w.definers = definers();
        when(w.admin.getJSONRule(anyString())).thenReturn(Map.of("classDef", List.of(Map.of("className", "Employee",
                "attrs", List.of(Map.of("name", "wecom", "type", "varchar"), Map.of("name", "empNo", "type", "text"))))));
        var other = new PermissionAttributeSource("other", "Employee", "wecom", "loginCode", "empNo", "exact");

        assertThrows(ServiceException.class, () -> w.attributeSources.save(other, "A", "emp1"));
        assertThrows(ServiceException.class, () -> w.attributeSources.delete("empNo", "A", "emp1"));
        assertEquals(List.of("empNo"), w.attributeSources.list("A").stream().map(PermissionAttributeSource::attrName).toList());
    }

    @Test
    void aMemberPageReadsDerivedValuesOnlyWhereTheReaderMaySeeTheSourceField() throws Exception {
        OrganizationWorld w = world();

        var visible = w.userSvc.getDerivedPermissionAttributes("emp1", "A", source -> true);
        var hidden = w.userSvc.getDerivedPermissionAttributes("emp1", "A", source -> false);

        assertEquals(List.of("E001", "E009"), visible.get(0).values());
        assertEquals("wecom", visible.get(0).source().matchField());
        assertEquals(List.of(), w.userSvc.getDerivedPermissionAttributes("boss", "A", source -> true).get(0).values());
        assertNull(hidden.get(0).values());
        assertEquals("empNo", hidden.get(0).source().attrName());
    }

    /** The enterprise WeChat plugin lowercases login names; the employee class keeps the original spelling. */
    private static OrganizationWorld mixedCaseWorld(String matchMode) throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        user(w, "emp1").setLoginCode("zhangsan");
        w.sourceRecords.add(Map.of("wecom", "ZhangSan", "empNo", "E001"));
        w.sourceRecords.add(Map.of("wecom", "LiSi", "empNo", "E002"));
        w.derive("empNo", "wecom", "loginCode", "empNo", matchMode);
        direct(w, "p", "emp1", RULE);
        return w;
    }

    @Test
    void ignoringCaseMatchesALowercasedLoginWithTheMixedCaseAccountOfTheSourceClass() throws Exception {
        OrganizationWorld w = mixedCaseWorld(PermissionAttributeSources.IGNORE_CASE);

        assertEquals(Set.of("E001"), visible(w.view("emp1").subjectDataPermission(), "p", "owner", CANDIDATES));
        // Stored values are compared lowercased, never changed.
        assertTrue(w.sourceRecords.stream().anyMatch(record -> "ZhangSan".equals(record.get("wecom"))));
    }

    @Test
    void anExactMatchDoesNotMatchAccountsThatDifferOnlyInCase() throws Exception {
        OrganizationWorld w = mixedCaseWorld(PermissionAttributeSources.EXACT);

        assertEquals(Set.of(), visible(w.view("emp1").subjectDataPermission(), "p", "owner", CANDIDATES));
    }

    @Test
    void recordsDifferingOnlyInCaseAreSeveralMatchesWhenIgnoringCase() throws Exception {
        OrganizationWorld w = mixedCaseWorld(PermissionAttributeSources.IGNORE_CASE);
        w.sourceRecords.add(Map.of("wecom", "ZHANGSAN", "empNo", "E009"));

        assertEquals(Set.of("E001", "E009"), visible(w.view("emp1").subjectDataPermission(), "p", "owner", CANDIDATES));
    }

    @Test
    void oneComputationReadsTheWholeSourceClassOnceForEveryRuleUsingTheAttribute() throws Exception {
        OrganizationWorld w = mixedCaseWorld(PermissionAttributeSources.IGNORE_CASE);
        direct(w, "p2", "emp1", RULE);
        direct(w, "p3", "emp1", RULE);
        org.mockito.Mockito.clearInvocations(w.dsl);

        var permission = w.permissions.getDataPermission("emp1", "A");

        for (String policy : List.of("p", "p2", "p3"))
            assertEquals(Set.of("E001"), visible(permission, policy, "owner", CANDIDATES), policy);
        verify(w.dsl, org.mockito.Mockito.times(1)).executeV1ForDomain(any(), any(), eq("A"));
        // The next computation reads again: nothing is kept between computations.
        w.permissions.getDataPermission("emp1", "A");
        verify(w.dsl, org.mockito.Mockito.times(2)).executeV1ForDomain(any(), any(), eq("A"));
    }

    @Test
    void aSourceClassTooLargeToReadWholeSaysHowToMatchItInstead() throws Exception {
        OrganizationWorld w = mixedCaseWorld(PermissionAttributeSources.IGNORE_CASE);
        doReturn(Map.of("data", List.of(Map.of("answer", List.of(), "truncated", true, "rowLimit", 20000))))
                .when(w.dsl).executeV1ForDomain(any(), any(), anyString());

        ServiceException error = assertThrows(ServiceException.class, () -> w.permissions.getDataPermission("emp1", "A"));

        assertTrue(error.getMessage().contains("empNo"), error.getMessage());
        assertTrue(error.getMessage().contains("Employee.wecom ignoring case"), error.getMessage());
        assertTrue(error.getMessage().contains("(20000)"), error.getMessage());
        assertTrue(error.getMessage().contains("match exactly instead, or store Employee.wecom in lowercase"),
                error.getMessage());
    }

    @Test
    void aDirectorySyncPreviewReportsAManagedNameTheDomainDerives() throws Exception {
        OrganizationWorld w = world();

        assertThrows(ServiceException.class, () -> w.userSvc.requireStorablePermissionAttributes(List.of("empNo"), "A"));
        assertDoesNotThrow(() -> w.userSvc.requireStorablePermissionAttributes(List.of("region"), "A"));
    }
}
