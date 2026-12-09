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

    @Test
    void aDefinitionIsCheckedAgainstTheSourceClassAndStoredValues() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        when(w.admin.getJSONRule(anyString())).thenReturn(Map.of("classDef", List.of(Map.of("className", "Employee",
                "attrs", List.of(Map.of("name", "wecom", "type", "varchar"), Map.of("name", "empNo", "type", "text"),
                        Map.of("name", "age", "type", "int"))))));
        PermissionAttributeSources sources = w.attributeSources;

        for (PermissionAttributeSource invalid : List.of(
                new PermissionAttributeSource("empNo", "Missing", "wecom", "loginCode", "empNo"),
                new PermissionAttributeSource("empNo", "Employee", "missing", "loginCode", "empNo"),
                new PermissionAttributeSource("empNo", "Employee", "wecom", "loginCode", "age"),
                new PermissionAttributeSource("empNo", "Employee", "wecom", "loginPasswd", "empNo"),
                new PermissionAttributeSource("id", "Employee", "wecom", "loginCode", "empNo"))) {
            assertThrows(ServiceException.class, () -> sources.save(invalid, "A"), invalid.toString());
        }

        w.customAttr("emp1", "A", "empNo", "E001");
        assertThrows(ServiceException.class,
                () -> sources.save(new PermissionAttributeSource("empNo", "Employee", "wecom", "loginCode", "empNo"), "A"));

        w.customAttr("emp1", "A", "empNo");
        sources.save(new PermissionAttributeSource(" empNo ", "Employee", "wecom", "loginCode", "empNo"), "A");
        sources.save(new PermissionAttributeSource("empNo", "Employee", "wecom", "email", "empNo"), "A");
        assertEquals(List.of(new PermissionAttributeSource("empNo", "Employee", "wecom", "email", "empNo")),
                sources.list("A"));
        assertEquals(List.of(), sources.list("B"));

        var catalog = w.userSvc.getPermissionAttributeCatalog("A");
        assertTrue(catalog.custom().stream().noneMatch(parameter -> "empNo".equals(parameter.name())));
        assertEquals("{{principal.empNo}}", catalog.derived().get(0).reference());
        assertEquals("Employee", catalog.derived().get(0).source().className());

        sources.delete("empNo", "A");
        assertEquals(List.of(), sources.list("A"));
    }

    @Test
    void aMemberPageReadsEveryDerivedValueWithItsSource() throws Exception {
        OrganizationWorld w = world();

        var derived = w.userSvc.getDerivedPermissionAttributes("emp1", "A");

        assertEquals(1, derived.size());
        assertEquals(List.of("E001", "E009"), derived.get(0).values());
        assertEquals("wecom", derived.get(0).source().matchField());
        assertEquals(List.of(), w.userSvc.getDerivedPermissionAttributes("boss", "A").get(0).values());
    }
}
