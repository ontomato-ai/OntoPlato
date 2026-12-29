package io.ontomato.dataengine.controller.sys;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysOrgGrantScope;
import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgPositionAssignment;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.PolicyEntryRoots;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Decision;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.bean.OrganizationSnapshot;
import io.ontomato.dataengine.service.sys.panel.GovernanceFormContractOutput;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelRefusal;
import io.ontomato.dataengine.service.sys.panel.OrganizationGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.PermissionAttributeGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.PermissionPolicyFormSnapshotSvc;
import io.ontomato.dataengine.service.sys.panel.PermissionPolicyGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.RoleGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

class GovernancePanelReadsTest {
    private static final String DOMAIN = "verified-domain";
    private final RoleGovernancePanelSvc roles = mock(RoleGovernancePanelSvc.class);
    private final OrganizationGovernancePanelSvc organization = mock(OrganizationGovernancePanelSvc.class);
    private final PermissionPolicyGovernancePanelSvc policies = mock(PermissionPolicyGovernancePanelSvc.class);
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final PermissionPolicyFormSnapshotSvc policyForms = mock(PermissionPolicyFormSnapshotSvc.class);
    private final PermissionAttributeGovernancePanelSvc attributes = mock(PermissionAttributeGovernancePanelSvc.class);
    private final GovernancePanelReads reads = new GovernancePanelReads(authorization, roles, organization, policies, policyForms, attributes);
    private final SubjectContext subject = new SubjectContext(new VerifiedIdentity(DOMAIN, "viewer",
            CredentialLimit.UNRESTRICTED), null, Map.of(), Set.of(), Set.of());

    @Test
    void roleQueryUsesTheVerifiedDomainAndRegisteredPaging() throws Exception {
        allow("roles.read");
        when(roles.query(eq(DOMAIN), eq("analyst"), eq(3), eq(200), any()))
                .thenReturn(JSONObject.of("rows", List.of(), "total", 222));
        var batchResult = reads.rolePanelQuery().handler().read(subject,
                Map.of("search", "analyst", "page", Map.of("number", 3, "size", 250), "domainId", "other"));
        assertEquals(JSONObject.of("rows", List.of(), "total", 222), batchResult);
    }



    @Test
    void roleQueryCarriesDeleteConclusionsBesideThePlainQueryPayload() {
        allow("roles.read");
        var value = JSONObject.of("rows", List.of(JSONObject.of("primaryKey", "r1")), "total", 1);
        Map<String, String> reasons = new LinkedHashMap<>();
        reasons.put("r1", "Role has members");
        reasons.put("r2", null);
        when(roles.queryWithDeleteReasons(eq(DOMAIN), eq("analyst"), eq(2), eq(20), any()))
                .thenReturn(new RoleGovernancePanelSvc.QueryWithDeleteReasons(value, reasons));
        var handler = (WorkbenchPanelRead.RowOperationsHandler) reads.rolePanelQuery().handler();

        var answer = handler.read(subject,
                Map.of("search", "analyst", "page", Map.of("number", 2, "size", 20)), List.of("roles.delete"));

        var rowAnswer = (WorkbenchPanelRead.RowOperationsResult) answer;
        assertSame(value, rowAnswer.payload());
        var byRole = rowAnswer.rowOperations().get("platform:Role");
        assertEquals(false, byRole.get("r1").get("roles.delete").available());
        assertEquals("Role has members", byRole.get("r1").get("roles.delete").unavailable().reason());
        assertEquals(true, byRole.get("r2").get("roles.delete").available());

        var unsupported = assertThrows(io.ontomato.dataengine.service.OwnerRefusal.class,
                () -> handler.read(subject, Map.of(), List.of("roles.unknown")));
        assertEquals("PANEL_OPERATION_READ_UNAVAILABLE", unsupported.code());
    }

    @Test
    void policyQueryCarriesDeleteConclusionsBesideThePlainQueryPayload() {
        allow(AuthorizationPolicies.READ);
        var value = JSONObject.of("rows", List.of(JSONObject.of("primaryKey", "p1")), "total", 1);
        Map<String, String> reasons = new LinkedHashMap<>();
        reasons.put("p1", "Reserved policy");
        reasons.put("p2", null);
        when(policies.queryWithDeleteReasons(eq(DOMAIN), eq("audit"), eq(2), eq(20), any()))
                .thenReturn(new PermissionPolicyGovernancePanelSvc.QueryWithDeleteReasons(value, reasons));
        var handler = (WorkbenchPanelRead.RowOperationsHandler) reads.policyPanelQuery().handler();

        var answer = handler.read(subject,
                Map.of("search", "audit", "page", Map.of("number", 2, "size", 20)), List.of("permissionPolicies.delete"));

        var rowAnswer = (WorkbenchPanelRead.RowOperationsResult) answer;
        assertSame(value, rowAnswer.payload());
        var byPolicy = rowAnswer.rowOperations().get("platform:PermissionPolicy");
        assertEquals(false, byPolicy.get("p1").get("permissionPolicies.delete").available());
        assertEquals("Reserved policy", byPolicy.get("p1").get("permissionPolicies.delete").unavailable().reason());
        assertEquals(true, byPolicy.get("p2").get("permissionPolicies.delete").available());

        var unsupported = assertThrows(io.ontomato.dataengine.service.OwnerRefusal.class,
                () -> handler.read(subject, Map.of(), List.of("permissionPolicies.unknown")));
        assertEquals("PANEL_OPERATION_READ_UNAVAILABLE", unsupported.code());
    }

    @Test
    void orgUnitMembersCarryRemoveConclusionsBesideThePlainRows() {
        allow(OrganizationController.Operations.READ);
        var rows = JSONArray.of(
                JSONObject.of("primaryKey", "org-1:u-locked", "className", "platform:OrgMembership"),
                JSONObject.of("primaryKey", "org-1:u-open", "className", "platform:OrgMembership"));
        when(organization.unitMembers(eq(DOMAIN), eq("org-1"), any())).thenReturn(rows);
        assertSame(rows, reads.orgUnitPanelMembers().handler().read(subject,
                Map.of("primaryKey", "org-1", "domainId", "outside")));

        Map<String, String> reasons = new LinkedHashMap<>();
        reasons.put("org-1:u-locked", "Membership locked");
        reasons.put("org-1:u-open", null);
        when(organization.unitMembersWithRemoveReasons(eq(DOMAIN), eq("org-1"), any()))
                .thenReturn(new OrganizationGovernancePanelSvc.UnitMembersWithRemoveReasons(rows, reasons));
        var handler = (WorkbenchPanelRead.RowOperationsHandler) reads.orgUnitPanelMembers().handler();

        var answer = handler.read(subject, Map.of("primaryKey", "org-1"), List.of("orgMemberships.remove"));

        var rowAnswer = (WorkbenchPanelRead.RowOperationsResult) answer;
        assertSame(rows, rowAnswer.payload());
        var byMembership = rowAnswer.rowOperations().get("platform:OrgMembership");
        assertEquals(false, byMembership.get("org-1:u-locked").get("orgMemberships.remove").available());
        assertEquals("Membership locked", byMembership.get("org-1:u-locked").get("orgMemberships.remove").unavailable().reason());
        assertEquals(true, byMembership.get("org-1:u-open").get("orgMemberships.remove").available());

        var unsupported = assertThrows(io.ontomato.dataengine.service.OwnerRefusal.class,
                () -> handler.read(subject, Map.of(), List.of("orgMemberships.unknown")));
        assertEquals("PANEL_OPERATION_READ_UNAVAILABLE", unsupported.code());
    }

    @Test
    void orgUnitMembersKeepTheOrganizationReadGateBeforeReachingTheOwner() {
        when(authorization.decide(subject, new Management(OrganizationController.Operations.READ)))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "denied"));
        var handler = (WorkbenchPanelRead.RowOperationsHandler) reads.orgUnitPanelMembers().handler();
        assertEquals(403, assertThrows(ResponseStatusException.class,
                () -> handler.read(subject, Map.of("primaryKey", "org-1"), List.of("orgMemberships.remove")))
                .getStatusCode().value());
        assertEquals(403, assertThrows(ResponseStatusException.class,
                () -> reads.orgUnitPanelMembers().handler().read(subject, Map.of("primaryKey", "org-1")))
                .getStatusCode().value());
        verifyNoInteractions(organization);
    }

    @Test
    void unitMembersWithRemoveReasonsUseCompositeKeysAndPreserveTheRows() {
        var organizationSvc = mock(OrganizationSvc.class);
        var domainMemberships = mock(SysDomainMembershipDao.class);
        var users = mock(SysUserDao.class);
        var roleDao = mock(SysRoleDao.class);
        var owner = new OrganizationGovernancePanelSvc(organizationSvc, domainMemberships, users, roleDao);
        var copy = GovernancePanelCopy.of("en");
        var unit = SysOrgUnit.builder().id("org-1").name("Finance").domainId(DOMAIN).sort(0).build();
        var emptyUnit = SysOrgUnit.builder().id("org-empty").name("Empty").domainId(DOMAIN).sort(1).build();
        var locked = SysOrgMembership.builder().domainId(DOMAIN).orgId("org-1").userId("u-locked").locked(1).build();
        var open = SysOrgMembership.builder().domainId(DOMAIN).orgId("org-1").userId("u-open").locked(0).build();
        var inactive = SysOrgMembership.builder().domainId(DOMAIN).orgId("org-1").userId("u-inactive").locked(1).build();
        var position = SysOrgPosition.builder().id("pos-1").domainId(DOMAIN).orgId("org-1").name("Head").build();
        var assignment = SysOrgPositionAssignment.builder().positionId("pos-1").userId("u-open").build();
        when(organizationSvc.getSnapshot(DOMAIN)).thenReturn(new OrganizationSnapshot(
                List.of(unit, emptyUnit), List.of(locked, open, inactive), List.of(position), List.of(assignment), List.of(), List.of()));
        when(domainMemberships.queryList(any())).thenReturn(List.of(
                SysDomainMembership.builder().domainId(DOMAIN).userId("u-open").build(),
                SysDomainMembership.builder().domainId(DOMAIN).userId("u-locked").build(),
                SysDomainMembership.builder().domainId(DOMAIN).userId("u-inactive").build()));
        when(users.getByIds(any())).thenReturn(List.of(
                user("u-open", "Ada", "ada", 1), user("u-locked", "Zed", "zed", 1), user("u-inactive", "Inactive", "inactive", 0)));
        when(roleDao.queryList(any())).thenReturn(List.of());

        var plain = owner.unitMembers(DOMAIN, "org-1", copy);
        var withReasons = owner.unitMembersWithRemoveReasons(DOMAIN, "org-1", copy);

        assertEquals(plain, withReasons.value());
        assertEquals(List.of("org-1:u-open", "org-1:u-locked"), plain.stream()
                .map(row -> ((JSONObject) row).getString("primaryKey")).toList());
        var openRow = plain.getJSONObject(0);
        assertEquals("platform:OrgMembership", openRow.getString("className"));
        assertEquals(1, openRow.getJSONObject("fields").getJSONArray("positions").size());
        assertEquals(Map.of("positions", List.of("Head")), openRow.get("tags"));
        assertNull(withReasons.removeReasons().get("org-1:u-open"));
        assertEquals(copy.get("org.membership.unavailable.locked"), withReasons.removeReasons().get("org-1:u-locked"));
        assertFalse(withReasons.removeReasons().containsKey("org-1:u-inactive"));

        var empty = owner.unitMembersWithRemoveReasons(DOMAIN, "org-empty", copy);
        assertEquals(new JSONArray(), empty.value());
        assertEquals(Map.of(), empty.removeReasons());
    }

    @Test
    void orgUnitPositionsCarryDeleteConclusionsBesideThePlainRows() {
        allow(OrganizationController.Operations.READ);
        var rows = JSONArray.of(
                JSONObject.of("primaryKey", "pos-assigned", "className", "platform:OrgPosition"),
                JSONObject.of("primaryKey", "pos-open", "className", "platform:OrgPosition"));
        when(organization.unitPositions(eq(DOMAIN), eq("org-1"), any())).thenReturn(rows);
        assertSame(rows, reads.orgUnitPanelPositions().handler().read(subject,
                Map.of("primaryKey", "org-1", "domainId", "outside")));

        Map<String, String> reasons = new LinkedHashMap<>();
        reasons.put("pos-assigned", "Position has assignees");
        reasons.put("pos-open", null);
        when(organization.unitPositionsWithDeleteReasons(eq(DOMAIN), eq("org-1"), any()))
                .thenReturn(new OrganizationGovernancePanelSvc.UnitPositionsWithDeleteReasons(rows, reasons));
        var handler = (WorkbenchPanelRead.RowOperationsHandler) reads.orgUnitPanelPositions().handler();

        var answer = handler.read(subject, Map.of("primaryKey", "org-1"), List.of("orgPositions.delete"));

        var rowAnswer = (WorkbenchPanelRead.RowOperationsResult) answer;
        assertSame(rows, rowAnswer.payload());
        var byPosition = rowAnswer.rowOperations().get("platform:OrgPosition");
        assertEquals(false, byPosition.get("pos-assigned").get("orgPositions.delete").available());
        assertEquals("Position has assignees",
                byPosition.get("pos-assigned").get("orgPositions.delete").unavailable().reason());
        assertEquals(true, byPosition.get("pos-open").get("orgPositions.delete").available());

        var unsupported = assertThrows(io.ontomato.dataengine.service.OwnerRefusal.class,
                () -> handler.read(subject, Map.of(), List.of("orgPositions.unknown")));
        assertEquals("PANEL_OPERATION_READ_UNAVAILABLE", unsupported.code());
    }

    @Test
    void orgUnitPositionsKeepTheOrganizationReadGateBeforeReachingTheOwner() {
        when(authorization.decide(subject, new Management(OrganizationController.Operations.READ)))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "denied"));
        var handler = (WorkbenchPanelRead.RowOperationsHandler) reads.orgUnitPanelPositions().handler();
        assertEquals(403, assertThrows(ResponseStatusException.class,
                () -> handler.read(subject, Map.of("primaryKey", "org-1"), List.of("orgPositions.unknown")))
                .getStatusCode().value());
        assertEquals(403, assertThrows(ResponseStatusException.class,
                () -> reads.orgUnitPanelPositions().handler().read(subject, Map.of("primaryKey", "org-1")))
                .getStatusCode().value());
        verifyNoInteractions(organization);
    }

    @Test
    void unitPositionsWithDeleteReasonsUsePositionIdsAndPreserveRows() {
        var organizationSvc = mock(OrganizationSvc.class);
        var domainMemberships = mock(SysDomainMembershipDao.class);
        var users = mock(SysUserDao.class);
        var roleDao = mock(SysRoleDao.class);
        var owner = new OrganizationGovernancePanelSvc(organizationSvc, domainMemberships, users, roleDao);
        var copy = GovernancePanelCopy.of("en");
        var unit = SysOrgUnit.builder().id("org-1").name("Finance").domainId(DOMAIN).sort(0).build();
        var emptyUnit = SysOrgUnit.builder().id("org-empty").name("Empty").domainId(DOMAIN).sort(1).build();
        var open = SysOrgPosition.builder().id("pos-open").domainId(DOMAIN).orgId("org-1").name("Zulu open").build();
        var self = SysOrgPosition.builder().id("pos-self").domainId(DOMAIN).orgId("org-1").name("Delta self").build();
        var priority = SysOrgPosition.builder().id("pos-priority").domainId(DOMAIN).orgId("org-1").name("Charlie occupied").build();
        var referenced = SysOrgPosition.builder().id("pos-referenced").domainId(DOMAIN).orgId("org-1").name("Bravo referenced").build();
        var assignment = SysOrgPositionAssignment.builder().positionId("pos-priority").userId("u-1").build();
        var selfScope = SysOrgGrantScope.builder().domainId(DOMAIN)
                .grantType(SysOrgRoleGrant.POSITION).sourceId("pos-self").scopeType("position").targetId("pos-self").build();
        var occupiedReference = SysOrgGrantScope.builder().domainId(DOMAIN)
                .grantType(SysOrgRoleGrant.POSITION).sourceId("pos-self").scopeType("position").targetId("pos-priority").build();
        var externalReference = SysOrgGrantScope.builder().domainId(DOMAIN)
                .grantType(SysOrgRoleGrant.POSITION).sourceId("pos-self").scopeType("position").targetId("pos-referenced").build();
        when(organizationSvc.getSnapshot(DOMAIN)).thenReturn(new OrganizationSnapshot(
                List.of(unit, emptyUnit), List.of(), List.of(open, self, priority, referenced), List.of(assignment),
                List.of(), List.of(selfScope, occupiedReference, externalReference)));
        when(domainMemberships.queryList(any())).thenReturn(List.of(
                SysDomainMembership.builder().domainId(DOMAIN).userId("u-1").build()));
        when(users.getByIds(any())).thenReturn(List.of(user("u-1", "Ada", "ada", 1)));
        when(roleDao.queryList(any())).thenReturn(List.of());

        var plain = owner.unitPositions(DOMAIN, "org-1", copy);
        var withReasons = owner.unitPositionsWithDeleteReasons(DOMAIN, "org-1", copy);

        assertEquals(plain, withReasons.value());
        assertEquals(List.of("pos-referenced", "pos-priority", "pos-self", "pos-open"), plain.stream()
                .map(row -> ((JSONObject) row).getString("primaryKey")).toList());
        var occupiedRow = plain.getJSONObject(1);
        assertEquals("platform:OrgPosition", occupiedRow.getString("className"));
        assertEquals("org-1", occupiedRow.getJSONObject("fields").getString("orgId"));
        assertEquals(1, occupiedRow.getJSONObject("fields").getIntValue("assigneeCount"));
        assertEquals(List.of("pos-referenced", "pos-priority", "pos-self", "pos-open"),
                List.copyOf(withReasons.deleteReasons().keySet()));
        assertEquals(copy.get("org.position.unavailable.referencedByScope"), withReasons.deleteReasons().get("pos-referenced"));
        assertEquals(copy.get("org.position.unavailable.hasAssignees"), withReasons.deleteReasons().get("pos-priority"));
        assertNull(withReasons.deleteReasons().get("pos-self"));
        assertNull(withReasons.deleteReasons().get("pos-open"));

        var empty = owner.unitPositionsWithDeleteReasons(DOMAIN, "org-empty", copy);
        assertEquals(new JSONArray(), empty.value());
        assertEquals(Map.of(), empty.deleteReasons());
    }

    @Test
    void createUnitFormDefaultsToRootInAnEmptyOrganizationTree() {
        var organizationSvc = mock(OrganizationSvc.class);
        var domainMemberships = mock(SysDomainMembershipDao.class);
        var users = mock(SysUserDao.class);
        var roleDao = mock(SysRoleDao.class);
        var owner = new OrganizationGovernancePanelSvc(organizationSvc, domainMemberships, users, roleDao);
        var copy = GovernancePanelCopy.of("en");
        when(organizationSvc.getSnapshot(DOMAIN)).thenReturn(new OrganizationSnapshot(
                List.of(), List.of(), List.of(), List.of(), List.of(), List.of()));
        when(domainMemberships.queryList(any())).thenReturn(List.of());
        when(roleDao.queryList(any())).thenReturn(List.of());

        var form = owner.unitCreateForm(DOMAIN, "", null, copy);

        assertEquals(SystemUtils.ROOT_PARENT_ID, form.getJSONObject("values").getString("parentId"));
        var parentField = form.getJSONArray("fields").stream()
                .map(item -> (JSONObject) item)
                .filter(item -> "/parentId".equals(item.getString("path")))
                .findFirst().orElseThrow();
        var rootOption = parentField.getJSONObject("control").getJSONArray("options").stream()
                .map(item -> (JSONObject) item)
                .filter(item -> SystemUtils.ROOT_PARENT_ID.equals(item.getString("value")))
                .findFirst().orElseThrow();
        assertEquals(false, rootOption.getBoolean("disabled"));
        assertNull(rootOption.getString("disabledReason"));
    }

    @Test
    void createUnitFormAndSaveKeepTheRequestedParentContext() {
        var organizationSvc = mock(OrganizationSvc.class);
        var domainMemberships = mock(SysDomainMembershipDao.class);
        var users = mock(SysUserDao.class);
        var roleDao = mock(SysRoleDao.class);
        var owner = new OrganizationGovernancePanelSvc(organizationSvc, domainMemberships, users, roleDao);
        var copy = GovernancePanelCopy.of("en");
        var root = SysOrgUnit.builder().id("root").parentId(SystemUtils.ROOT_PARENT_ID).name("Root").code("ORG-ROOT").domainId(DOMAIN).sort(0).build();
        var child = SysOrgUnit.builder().id("child").parentId("root").name("Child").code("ORG-CHILD").domainId(DOMAIN).sort(0).build();
        var created = SysOrgUnit.builder().id("new-org").parentId("child").name("New").domainId(DOMAIN).sort(0).build();
        when(organizationSvc.getSnapshot(DOMAIN)).thenReturn(new OrganizationSnapshot(
                List.of(root, child, created), List.of(), List.of(), List.of(), List.of(), List.of()));
        when(domainMemberships.queryList(any())).thenReturn(List.of());
        when(roleDao.queryList(any())).thenReturn(List.of());
        when(organizationSvc.saveOrgUnit(any(), eq(DOMAIN))).thenReturn("new-org");

        var form = owner.unitCreateForm(DOMAIN, "child", null, copy);
        assertEquals("child", form.getJSONObject("values").getString("parentId"));
        var createCode = form.getJSONArray("fields").stream()
                .map(item -> (JSONObject) item)
                .filter(item -> "/code".equals(item.getString("path")))
                .findFirst().orElseThrow();
        assertEquals(false, createCode.getBoolean("required"));
        assertEquals(false, createCode.getBoolean("readOnly"));
        assertEquals(copy.get("org.unit.code.createHelp"), createCode.getString("help"));
        var parentField = form.getJSONArray("fields").stream()
                .map(item -> (JSONObject) item)
                .filter(item -> "/parentId".equals(item.getString("path")))
                .findFirst().orElseThrow();
        var rootOption = parentField.getJSONObject("control").getJSONArray("options").stream()
                .map(item -> (JSONObject) item)
                .filter(item -> SystemUtils.ROOT_PARENT_ID.equals(item.getString("value")))
                .findFirst().orElseThrow();
        assertEquals(true, rootOption.getBoolean("disabled"));
        assertEquals(copy.get("org.unit.parent.rootDisabled"), rootOption.getString("disabledReason"));

        var missingParent = assertThrows(GovernancePanelRefusal.class, () -> owner.saveUnit(DOMAIN, null, JSONObject.of(
                "values", JSONObject.of("parentId", "deleted-parent", "name", "New", "description", "", "sort", 0),
                "submittedFields", List.of("/name")), copy));
        assertEquals(true, missingParent.fieldErrors().stream().anyMatch(error ->
                "/parentId".equals(error.get("field").asText())
                        && copy.get("org.unit.error.parentNotFound").equals(error.get("message").asText())));
        var implicitSecondRoot = assertThrows(GovernancePanelRefusal.class, () -> owner.saveUnit(DOMAIN, null, JSONObject.of(
                "values", JSONObject.of("name", "New", "description", "", "sort", 0),
                "submittedFields", List.of("/name")), copy));
        assertEquals(true, implicitSecondRoot.fieldErrors().stream().anyMatch(error ->
                "/parentId".equals(error.get("field").asText())
                        && copy.get("org.unit.error.singleRoot").equals(error.get("message").asText())));
        var duplicateCode = assertThrows(GovernancePanelRefusal.class, () -> owner.saveUnit(DOMAIN, null, JSONObject.of(
                "values", JSONObject.of("parentId", "child", "name", "New", "code", "ORG-CHILD", "description", "", "sort", 0),
                "submittedFields", List.of("/name", "/code")), copy));
        assertEquals(true, duplicateCode.fieldErrors().stream().anyMatch(error ->
                "/code".equals(error.get("field").asText())
                        && "already_exists".equals(error.get("code").asText())
                        && copy.format("org.unit.error.codeExists", Map.of("code", "ORG-CHILD")).equals(error.get("message").asText())));

        owner.saveUnit(DOMAIN, null, JSONObject.of(
                "values", JSONObject.of("parentId", "child", "name", "New", "code", "ORG-NEW", "description", "", "sort", 0),
                "submittedFields", List.of("/name", "/code")), copy);
        var saved = org.mockito.ArgumentCaptor.forClass(SysOrgUnit.class);
        org.mockito.Mockito.verify(organizationSvc).saveOrgUnit(saved.capture(), eq(DOMAIN));
        assertEquals("child", saved.getValue().getParentId());
        assertEquals("ORG-NEW", saved.getValue().getCode());
    }

    /**
     * A grant's data scope is edited as one relative choice counted from where the recipient sits plus fixed targets;
     * stored relative scopes fold into the one covering the same people, and the form says whose data is shared.
     */
    @Test
    void grantFormFoldsRelativeScopesAndPreviewsWhoseDataIsShared() throws Exception {
        var organizationSvc = mock(OrganizationSvc.class);
        var domainMemberships = mock(SysDomainMembershipDao.class);
        var users = mock(SysUserDao.class);
        var roleDao = mock(SysRoleDao.class);
        var owner = new OrganizationGovernancePanelSvc(organizationSvc, domainMemberships, users, roleDao);
        var copy = GovernancePanelCopy.of("en");
        var company = SysOrgUnit.builder().id("company").name("Company").domainId(DOMAIN).sort(0).build();
        var sales = SysOrgUnit.builder().id("sales").name("Sales").parentId("company").domainId(DOMAIN).sort(0).build();
        var east = SysOrgUnit.builder().id("east").name("East").parentId("sales").domainId(DOMAIN).sort(0).build();
        var south = SysOrgUnit.builder().id("south").name("South").parentId("sales").domainId(DOMAIN).sort(1).build();
        var lead = SysOrgPosition.builder().id("pos-lead").domainId(DOMAIN).orgId("east").name("Lead").build();
        var memberships = List.of(
                SysOrgMembership.builder().domainId(DOMAIN).orgId("company").userId("u-ceo").locked(0).build(),
                SysOrgMembership.builder().domainId(DOMAIN).orgId("sales").userId("u-dir").locked(0).build(),
                SysOrgMembership.builder().domainId(DOMAIN).orgId("east").userId("u-lead").locked(0).build(),
                SysOrgMembership.builder().domainId(DOMAIN).orgId("east").userId("u-e1").locked(0).build(),
                SysOrgMembership.builder().domainId(DOMAIN).orgId("south").userId("u-s1").locked(0).build());
        var scopes = List.of(
                SysOrgGrantScope.builder().domainId(DOMAIN).grantType(SysOrgRoleGrant.POSITION).sourceId("pos-lead")
                        .scopeType(SysOrgGrantScope.SELF_ORGANIZATION).build(),
                SysOrgGrantScope.builder().domainId(DOMAIN).grantType(SysOrgRoleGrant.POSITION).sourceId("pos-lead")
                        .scopeType(SysOrgGrantScope.SELF_DESCENDANTS).build(),
                SysOrgGrantScope.builder().domainId(DOMAIN).grantType(SysOrgRoleGrant.POSITION).sourceId("pos-lead")
                        .scopeType(SysOrgGrantScope.MEMBER).targetId("south").userId("u-s1").build());
        when(organizationSvc.getSnapshot(DOMAIN)).thenReturn(new OrganizationSnapshot(
                List.of(company, sales, east, south), memberships, List.of(lead),
                List.of(SysOrgPositionAssignment.builder().positionId("pos-lead").userId("u-lead").build()),
                List.of(), scopes));
        when(domainMemberships.queryList(any())).thenReturn(List.of("u-ceo", "u-dir", "u-lead", "u-e1", "u-s1").stream()
                .map(id -> SysDomainMembership.builder().domainId(DOMAIN).userId(id).build()).toList());
        when(users.getByIds(any())).thenReturn(List.of(user("u-ceo", "Cleo", "cleo", 1), user("u-dir", "Dana", "dana", 1),
                user("u-lead", "Lee", "lee", 1), user("u-e1", "Eve", "eve", 1), user("u-s1", "Sam", "sam", 1)));
        when(roleDao.queryList(any())).thenReturn(List.of());

        var form = owner.grantForm(DOMAIN, "position:pos-lead", null, copy);
        GovernanceFormContractOutput.write("organization-grant", form);
        var values = form.getJSONObject("values");
        assertEquals(SysOrgGrantScope.SELF_SUBTREE, values.getString("relativeScope"));
        assertEquals(List.of("member:south:u-s1"), values.getJSONArray("targets"));
        var fields = form.getJSONArray("fields");
        assertEquals(List.of("/roleIds", "/relativeScope", "/targets"),
                fields.stream().map(field -> ((JSONObject) field).getString("path")).toList());
        var relative = fields.getJSONObject(1);
        assertEquals("radio", relative.getJSONObject("control").getString("presentation"));
        assertEquals(List.of("No extra sharing", "Direct members of East (2)", "All members of East and descendants (2)",
                        "Descendant organizations of East only (no descendant organizations)"),
                relative.getJSONObject("control").getJSONArray("options").stream()
                        .map(option -> ((JSONObject) option).getString("label")).toList());
        assertEquals("Follows organization changes automatically, counted from East, where this position sits.",
                relative.getString("help"));
        assertEquals("After saving, besides data within their own roles, they also see data of these people (3): Eve, Lee, Sam.",
                fields.getJSONObject(2).getString("help"));

        var unshared = owner.grantForm(DOMAIN, "position:pos-lead",
                JSONObject.of("relativeScope", "none", "targets", List.of()), copy);
        assertEquals(copy.get("org.grant.preview.none"), unshared.getJSONArray("fields").getJSONObject(2).getString("help"));

        var subtree = owner.grantForm(DOMAIN, "subtree:sales",
                JSONObject.of("relativeScope", SysOrgGrantScope.SELF_ORGANIZATION), copy);
        var subtreeFields = subtree.getJSONArray("fields");
        assertEquals("Own organization only", subtreeFields.getJSONObject(1).getJSONObject("control")
                .getJSONArray("options").getJSONObject(1).getString("label"));
        assertEquals("After saving, this is counted from each person's own organization: "
                        + "Sales members: +1; East members: +2; South members: +1.",
                subtreeFields.getJSONObject(2).getString("help"));

        var rows = owner.unitGrants(DOMAIN, "east", copy);
        assertEquals(List.of("subtree:east", "organization:east", "position:pos-lead"), rows.stream()
                .map(row -> ((JSONObject) row).getString("primaryKey")).toList());
        var positionRow = rows.getJSONObject(2);
        assertEquals(List.of("Direct members of East", "Descendant organizations of East only", "Member: Company / Sales / South / Sam (sam)"),
                positionRow.getJSONObject("tags").getJSONArray("scopes"));
        var display = positionRow.getJSONObject("fields").getJSONObject("recipientDisplay").getJSONObject("value");
        assertEquals("Position \"Lead\"", display.getString("label"));
        assertEquals("Lee (1 in total)", display.getString("people"));
        assertEquals("Lee (1 in total)", positionRow.getString("subtitle"));

        owner.saveGrant(DOMAIN, "position:pos-lead", JSONObject.of("values", JSONObject.of(
                "relativeScope", SysOrgGrantScope.SELF_DESCENDANTS,
                "targets", List.of("subtree:sales", "position:pos-lead", "member:east:u-e1"))), copy);
        var saved = ArgumentCaptor.forClass(OrganizationSvc.GrantDraft.class);
        verify(organizationSvc).saveGrant(saved.capture(), eq(DOMAIN));
        assertEquals(Set.of(
                new OrganizationSvc.GrantScope(SysOrgGrantScope.SELF_DESCENDANTS, null, null),
                new OrganizationSvc.GrantScope(SysOrgRoleGrant.SUBTREE, "sales", null),
                new OrganizationSvc.GrantScope(SysOrgRoleGrant.POSITION, "pos-lead", null),
                new OrganizationSvc.GrantScope(SysOrgGrantScope.MEMBER, "east", "u-e1")), saved.getValue().scopes());
    }

    /** A write's answer names the unit or position it belongs to, whose own reads change with it. */
    @Test
    void organizationWritesNameTheUnitOrPositionTheyBelongTo() {
        var organizationSvc = mock(OrganizationSvc.class);
        var domainMemberships = mock(SysDomainMembershipDao.class);
        var roleDao = mock(SysRoleDao.class);
        var owner = new OrganizationGovernancePanelSvc(organizationSvc, domainMemberships, mock(SysUserDao.class), roleDao);
        var copy = GovernancePanelCopy.of("en");
        var unit = SysOrgUnit.builder().id("org-1").name("Finance").domainId(DOMAIN).sort(0).build();
        var position = SysOrgPosition.builder().id("pos-1").domainId(DOMAIN).orgId("org-1").name("Head").build();
        var role = new SysRole();
        role.setId("r-1");
        role.setRoleName("Analyst");
        when(organizationSvc.getSnapshot(DOMAIN)).thenReturn(new OrganizationSnapshot(
                List.of(unit), List.of(), List.of(position), List.of(), List.of(), List.of()));
        when(domainMemberships.queryList(any())).thenReturn(List.of());
        when(roleDao.queryList(any())).thenReturn(List.of(role));
        when(organizationSvc.savePosition(any(), eq(DOMAIN))).thenReturn("pos-1");
        var unitIdentity = JSONObject.of("objectType", "platform:OrgUnit", "primaryKey", "org-1");
        var positionIdentity = JSONObject.of("objectType", "platform:OrgPosition", "primaryKey", "pos-1");

        assertEquals("org-1", owner.savePosition(DOMAIN, null,
                JSONObject.of("values", JSONObject.of("orgId", "org-1", "name", "Lead")), copy).getString("orgId"));
        assertEquals("org-1", owner.deletePosition(DOMAIN, "pos-1", copy).getString("orgId"));
        assertEquals(positionIdentity, owner.saveGrant(DOMAIN, "position:pos-1",
                JSONObject.of("values", JSONObject.of("roleIds", List.of("r-1"))), copy).get("recipient"));
        assertEquals(unitIdentity, owner.saveGrant(DOMAIN, "organization:org-1",
                JSONObject.of("values", JSONObject.of("roleIds", List.of())), copy).get("recipient"));
        assertEquals(unitIdentity, owner.deleteGrant(DOMAIN, "organization:org-1", copy).get("recipient"));
    }

    @Test
    void roleOptionsAndResolveUseTheRoleOwnerAndRolesReadGate() throws Exception {
        allow("roles.read");
        var options = JSONObject.of("options", JSONArray.of(JSONObject.of("value", "r1", "label", "Analyst")));
        var resolved = JSONObject.of("options", JSONArray.of(
                JSONObject.of("value", "r1", "label", "Analyst"),
                JSONObject.of("value", "missing", "label", "missing", "unavailable", JSONObject.of("reason", "Unknown role"))));
        when(roles.options(eq(DOMAIN), any())).thenReturn(options);
        when(roles.resolve(eq(DOMAIN), eq(List.of("r1", "missing")), any())).thenReturn(resolved);

        assertSame(options, reads.rolePanelOptions().handler().read(subject, Map.of("domainId", "outside")));
        assertSame(resolved, reads.rolePanelResolve().handler().read(subject, Map.of("values", List.of("r1", "missing"))));
    }

    @Test
    void roleOptionsAndResolveCannotReadWithoutRolesRead() {
        when(authorization.decide(subject, new Management("roles.read")))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "denied"));
        assertEquals(403, assertThrows(ResponseStatusException.class,
                () -> reads.rolePanelOptions().handler().read(subject, Map.of())).getStatusCode().value());
        assertEquals(403, assertThrows(ResponseStatusException.class,
                () -> reads.rolePanelResolve().handler().read(subject, Map.of("values", List.of("r1")))).getStatusCode().value());
        verifyNoInteractions(roles);
    }

    @Test
    void roleDetailAndFormsUseTheSameSelectedRoleAndDraft() throws Exception {
        allow("roles.read");
        var values = Map.<String, Object>of("roleName", "Analyst", "userIds", List.of("u2"));
        var draft = new JSONObject(values);
        var record = JSONObject.of("primaryKey", "r1");
        var edit = JSONObject.of("values", draft);
        var create = JSONObject.of("values", JSONObject.of("roleName", ""));
        when(roles.record(eq(DOMAIN), eq("r1"), any())).thenReturn(record);
        when(roles.form(eq(DOMAIN), eq("r1"), eq(draft), any())).thenReturn(edit);
        when(roles.form(eq(DOMAIN), isNull(), isNull(), any())).thenReturn(create);

        var selected = Map.<String, Object>of("primaryKey", "r1", "domainId", "outside");
        var detail = reads.rolePanelRecord().handler().read(subject, selected);
        assertSame(record, detail);
        assertEquals(publicData("/panel/governance/roles/record", """
                {"id":"r1"}
                """), detail);
        var editForm = reads.rolePanelForm().handler().read(subject,
                Map.of("primaryKey", "r1", "values", values, "changedField", "/userIds"));
        assertSame(edit, editForm);
        var createForm = reads.rolePanelCreateForm().handler().read(subject, Map.of());
        assertSame(create, createForm);

        when(roles.form(eq(DOMAIN), isNull(), eq(draft), any())).thenReturn(edit);
        var refreshed = reads.rolePanelCreateForm().handler().read(subject, Map.of("values", values));
        assertSame(edit, refreshed);
    }

    @Test
    void roleDetailAndFormsCannotReadTheOwnerWithoutRolesRead() {
        when(authorization.decide(subject, new Management("roles.read")))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "denied"));
        for (var read : List.of(reads.rolePanelRecord(), reads.rolePanelForm(), reads.rolePanelCreateForm())) {
            assertEquals(403, assertThrows(ResponseStatusException.class,
                    () -> read.handler().read(subject, Map.of("primaryKey", "r1"))).getStatusCode().value());
        }
        verifyNoInteractions(roles);
    }

    @Test
    void effectiveAccessReadsUseSeparateManagementGatesAndPreserveTheOwnersResults() {
        var members = mock(UserGovernancePanelSvc.class);
        var memberReads = new UserPanelReads(members, authorization);
        var memberGate = UserController.Operations.EFFECTIVE_PERMISSIONS_READ;
        var roleGate = RoleController.Operations.READ;
        var denied = new Decision(false, "MANAGEMENT_FORBIDDEN", "denied");

        var outputs = JSONObject.of("entryCount", 1, "systemInterfaceCount", 2, "objectCount", 7,
                "businessDataCount", 5, "workflowStepCount", 6, "totalCount", 21);
        var roleCounts = JSONObject.of("primaryKey", "r1", "label", "Analyst", "fields", new JSONObject(), "outputs", outputs);
        var memberCounts = JSONObject.of("primaryKey", "u1", "label", "Member", "fields", new JSONObject(), "outputs", outputs);
        var entries = JSONArray.of(JSONObject.of("primaryKey", "entry:home", "label", "Home"));
        var objects = JSONArray.of(JSONObject.of("primaryKey", "object:PANEL:panel", "label", "Named panel"));
        var catalog = Map.<String, Object>of("panels", List.of(Map.of("id", "panel", "label", "Named panel")));
        when(roles.effectiveAccess(eq(subject), eq("r1"), eq("entry"), isNull(), any())).thenReturn(entries);
        when(roles.effectiveAccessCounts(eq(DOMAIN), eq("r1"), any())).thenReturn(roleCounts);
        when(members.effectiveAccess(eq(subject), eq("u1"), eq("object"), eq(new JSONObject(catalog)), any()))
                .thenReturn(objects);
        when(members.effectiveAccessCounts(eq(DOMAIN), eq("u1"), isNull(), any())).thenReturn(memberCounts);

        allow(roleGate);
        when(authorization.decide(subject, new Management(memberGate))).thenReturn(denied);
        for (var read : List.of(memberReads.memberEffectiveAccess(), memberReads.memberEffectiveAccessCounts())) {
            assertEquals(403, assertThrows(ResponseStatusException.class,
                    () -> read.handler().read(subject, Map.of("primaryKey", "u1"))).getStatusCode().value());
        }
        verifyNoInteractions(members);
        assertSame(entries, reads.rolePanelEffectiveAccess().handler().read(subject,
                Map.of("primaryKey", "r1", "category", "entry", "domainId", "outside")));
        assertSame(roleCounts, reads.rolePanelEffectiveAccessCounts().handler().read(subject, Map.of("primaryKey", "r1")));

        clearInvocations(roles);
        allow(memberGate);
        when(authorization.decide(subject, new Management(roleGate))).thenReturn(denied);
        for (var read : List.of(reads.rolePanelEffectiveAccess(), reads.rolePanelEffectiveAccessCounts())) {
            assertEquals(403, assertThrows(ResponseStatusException.class,
                    () -> read.handler().read(subject, Map.of("primaryKey", "r1"))).getStatusCode().value());
        }
        verifyNoInteractions(roles);
        assertSame(objects, memberReads.memberEffectiveAccess().handler().read(subject,
                Map.of("primaryKey", "u1", "category", "object", "workbenchCatalog", catalog, "domainId", "outside")));
        assertSame(memberCounts, memberReads.memberEffectiveAccessCounts().handler().read(subject, Map.of("primaryKey", "u1")));
    }

    @Test
    void roleAssignmentsUseTheVerifiedDomainAndPreserveOwnerArrays() throws Exception {
        allow(RoleController.Operations.READ);
        var members = assignmentRows("u-2", "u-1");
        var policies = assignmentRows("p-2", "p-1");
        var memberCandidates = assignmentRows("u-4", "u-3");
        var policyCandidates = assignmentRows("p-4", "p-3");
        when(roles.members(eq(DOMAIN), eq("r1"), any())).thenReturn(members);
        when(roles.policies(eq(DOMAIN), eq("r1"), any())).thenReturn(policies);
        when(roles.memberCandidates(eq(DOMAIN), eq("r1"), any())).thenReturn(memberCandidates);
        when(roles.policyCandidates(eq(DOMAIN), eq("r1"), any())).thenReturn(policyCandidates);
        when(roles.memberCandidates(eq(DOMAIN), eq("reserved"), any())).thenReturn(new JSONArray());
        when(roles.policyCandidates(eq(DOMAIN), eq("reserved"), any())).thenReturn(new JSONArray());
        var available = JSONObject.of("reason", null);
        var reserved = JSONObject.of("reason", "Managed by domain membership");
        when(roles.assignRefusal(eq(DOMAIN), eq("r1"), any())).thenReturn(available);
        when(roles.assignRefusal(eq(DOMAIN), eq("reserved"), any())).thenReturn(reserved);

        try (var context = new AnnotationConfigApplicationContext()) {
            registerGovernanceReads(context);
            var readsByName = context.getBeansOfType(WorkbenchPanelRead.class).values().stream()
                    .filter(read -> read.type().equals("platform:Role"))
                    .collect(java.util.stream.Collectors.toMap(WorkbenchPanelRead::name, read -> read));
            var selected = Map.<String, Object>of("primaryKey", "r1", "domainId", "other", "id", "other");
            var fixtures = Map.of("members", members, "policies", policies,
                    "memberCandidates", memberCandidates, "policyCandidates", policyCandidates);
            for (var fixture : fixtures.entrySet()) {
                var batch = readsByName.get(fixture.getKey()).handler().read(subject, selected);
                assertSame(fixture.getValue(), batch);
            }
            for (var name : List.of("memberCandidates", "policyCandidates")) {
                var batch = readsByName.get(name).handler().read(subject, Map.of("primaryKey", "reserved"));
                assertEquals(new JSONArray(), batch);
            }
            assertEquals(java.util.Collections.singletonList(null), readsByName.get("assignRefusal").handler().read(subject,
                    Map.of("operation", "roles.addMembers", "primaryKeys", List.of("r1"), "domainId", "other")));
            assertEquals(List.of("Managed by domain membership"), readsByName.get("assignRefusal").handler().read(subject,
                    Map.of("operation", "roles.addMembers", "primaryKeys", List.of("reserved"))));
        }
    }

    @Test
    void definingDerivedAttributesNeedsTheManagementOperationAndTheOwnersDefinerRule() {
        var define = new Management(UserController.Operations.ATTRIBUTES_DEFINE);
        var denied = new Decision(false, "MANAGEMENT_FORBIDDEN", "denied");
        when(authorization.decide(subject, define)).thenReturn(denied);
        assertEquals(List.of("denied"), reads.permissionAttributeDefineAccess().handler().read(subject, Map.of("operation", "platform:PermissionAttribute.save")));
        verifyNoInteractions(attributes);

        var allowed = new Decision(true, null, null);
        when(authorization.decide(subject, define)).thenReturn(allowed);
        when(attributes.defineRefusal(eq(DOMAIN), eq("viewer"), any())).thenReturn("Only administrators");
        assertEquals(List.of("Only administrators"),
                reads.permissionAttributeDefineAccess().handler().read(subject, Map.of("operation", "platform:PermissionAttribute.save")));
        assertEquals(List.of("Only administrators", "Only administrators"),
                reads.permissionAttributeDefineAccess().handler().read(subject,
                        Map.of("operation", "permissionAttributes.delete", "primaryKeys", List.of("a1", "a2"))));

        when(attributes.defineRefusal(eq(DOMAIN), eq("viewer"), any())).thenReturn(null);
        assertEquals(java.util.Collections.singletonList(null),
                reads.permissionAttributeDefineAccess().handler().read(subject, Map.of("operation", "platform:PermissionAttribute.save")));

        allow(UserController.Operations.ATTRIBUTES_READ);
        var queryPayload = JSONObject.of("rows", JSONArray.of(JSONObject.of("primaryKey", "empNo")), "total", 1);
        when(attributes.query(eq(DOMAIN), isNull(), eq(1), eq(20), any())).thenReturn(queryPayload);
        when(attributes.defineRefusal(eq(DOMAIN), eq("viewer"), any())).thenReturn("Only administrators");
        var queryHandler = (WorkbenchPanelRead.RowOperationsHandler) reads.permissionAttributePanelQuery().handler();
        var withRowOps = (WorkbenchPanelRead.RowOperationsResult) queryHandler.read(subject, Map.of(),
                List.of("permissionAttributes.delete"));
        assertSame(queryPayload, withRowOps.payload());
        assertEquals(
                Map.of("platform:PermissionAttribute", Map.of("empNo", Map.of("permissionAttributes.delete",
                        new WorkbenchPanelRead.RowOperationAvailability("Only administrators")))),
                withRowOps.rowOperations());
    }

    @Test
    void derivedAttributeReadsNeedTheAttributeReadOperation() {
        when(authorization.decide(subject, new Management(UserController.Operations.ATTRIBUTES_READ)))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "denied"));
        for (var read : List.of(reads.permissionAttributePanelQuery(), reads.permissionAttributePanelRecord(),
                reads.permissionAttributePanelForm(), reads.permissionAttributePanelCreateForm())) {
            var refused = assertThrows(ResponseStatusException.class,
                    () -> read.handler().read(subject, Map.of("primaryKey", "empNo")));
            assertEquals(403, refused.getStatusCode().value());
        }
        verifyNoInteractions(attributes);
    }

    @Test
    void roleAssignmentsRefuseWithoutCallingTheOwnerWhenRolesReadIsDenied() {
        when(authorization.decide(subject, new Management(RoleController.Operations.READ)))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "denied"));
        for (var read : List.of(reads.rolePanelMembers(), reads.rolePanelPolicies(),
                reads.rolePanelMemberCandidates(), reads.rolePanelPolicyCandidates(), reads.rolePanelAssignRefusal())) {
            var denied = assertThrows(ResponseStatusException.class,
                    () -> read.handler().read(subject, Map.of("primaryKey", "r1")));
            assertEquals(403, denied.getStatusCode().value());
        }
        verifyNoInteractions(roles);
    }

    private static JSONArray assignmentRows(String first, String second) {
        return JSONArray.of(JSONObject.of("primaryKey", first), JSONObject.of("primaryKey", second));
    }

    @Test
    void policyPagingAndSelectedChoicesUseTheRegisteredInputs() throws Exception {
        allow(AuthorizationPolicies.READ);
        var paged = JSONObject.of("total", 222, "rows", List.of());
        when(policies.query(eq(DOMAIN), eq("audit"), eq(3), eq(200), any())).thenReturn(paged);
        var page = reads.policyPanelQuery().handler().read(subject,
                Map.of("search", "audit", "page", Map.of("number", 3, "size", 250), "domainId", "other"));
        assertSame(paged, page);

        var selected = JSONObject.of("options", List.of(JSONObject.of("value", "p2", "label", "Audit")));
        var values = List.of(" p2 ", 3, "p2", "missing");
        when(policies.resolve(eq(DOMAIN), eq(values), any())).thenReturn(selected);
        var resolved = reads.policyPanelResolve().handler().read(subject, Map.of("values", values));
        assertSame(selected, resolved);

        var objectOptions = JSONObject.of("options", List.of(JSONObject.of("value", "p-obj", "label", "Object Access")));
        when(policies.objectPolicyOptions(eq(DOMAIN), any())).thenReturn(objectOptions);
        var candidates = reads.policyPanelObjectPolicyOptions().handler().read(subject, Map.of("domainId", "other"));
        assertSame(objectOptions, candidates);
    }

    @Test
    void registeredPolicyReadsRequireTheirManagementOperationBeforeReachingTheOwner() {
        allow("roles.read");
        when(authorization.decide(subject, new Management(AuthorizationPolicies.READ)))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "denied"));
        try (var context = new AnnotationConfigApplicationContext()) {
            registerGovernanceReads(context);
            var policyReads = context.getBeansOfType(WorkbenchPanelRead.class).values().stream()
                    .filter(read -> read.type().equals("platform:PermissionPolicy"))
                    .collect(java.util.stream.Collectors.toMap(WorkbenchPanelRead::name, read -> read));
            for (String name : List.of("query", "record", "form", "createForm", "options", "objectPolicyOptions", "resolve",
                    "objectGrantCandidates", "dataClassCandidates")) {
                var read = policyReads.get(name);
                assertEquals(403, assertThrows(ResponseStatusException.class,
                        () -> read.handler().read(subject, Map.of())).getStatusCode().value());
            }
        }
        verifyNoInteractions(policies);
    }

    @Test
    void policyPickerCandidatesUseTheVerifiedSubjectAndNestedDrafts() throws Exception {
        allow(AuthorizationPolicies.READ);
        var catalog = Map.<String, Object>of("panels", List.of(Map.of("id", "p-new", "label", "North panel")));
        var objectValues = Map.<String, Object>of("panelGrants", Map.of("p-granted", "use"));
        var dataValues = Map.<String, Object>of("dataPermissions", Map.of("Order", Map.of("rowPermission", "1=1")));
        var objects = JSONObject.of("options", JSONArray.of(JSONObject.of("primaryKey", "p-new", "value", "p-new", "label", "North panel")), "total", 1);
        var classes = JSONObject.of("options", JSONArray.of(JSONObject.of("primaryKey", "Customer", "value", "Customer", "label", "Customer")), "total", 1);
        when(policies.objectGrantCandidates(eq(subject), eq("p-object"), eq("panelGrants"), eq(new JSONObject(objectValues)),
                eq("north"), eq(new JSONObject(catalog)), any())).thenReturn(objects);
        when(policies.objectGrantCandidates(any(User.class), eq("p-object"), eq("panelGrants"), eq(new JSONObject(objectValues)),
                eq("north"), eq(new JSONObject(catalog)), any())).thenReturn(objects);
        when(policies.dataClassCandidates(eq(DOMAIN), eq("p-data"), eq(new JSONObject(dataValues)), eq("customer"), any()))
                .thenReturn(classes);

        var objectResult = reads.policyPanelObjectGrantCandidates().handler().read(subject, Map.of(
                "primaryKey", "p-object", "field", "panelGrants", "values", objectValues,
                "keyword", "north", "workbenchCatalog", catalog, "domainId", "outside"));
        assertSame(objects, objectResult);
        var classResult = reads.policyPanelDataClassCandidates().handler().read(subject, Map.of(
                "primaryKey", "p-data", "values", dataValues, "keyword", "customer", "domainId", "outside"));
        assertSame(classes, classResult);
    }

    @Test
    void policyFormsReceiveOnlyTheVerifiedSubjectAndTheirOwnerParameters() {
        allow(AuthorizationPolicies.READ);
        var values = Map.<String, Object>of("postName", "Draft");
        var catalog = Map.<String, Object>of("panels", List.of(Map.of("id", "panel-1", "label", "Catalog panel")));
        var edited = JSONObject.of("values", values);
        var created = JSONObject.of("values", JSONObject.of("postName", "Draft", "postType", 1));
        when(policyForms.readForm(eq(subject), eq("p1"), eq(new JSONObject(values)), eq(new JSONObject(catalog)), any(), any()))
                .thenReturn(Map.of("form", edited));
        when(policies.form(eq(subject), isNull(), eq(new JSONObject(values)), isNull(), any())).thenReturn(created);
        var call = Map.<String, Object>of("primaryKey", "p1", "values", values, "workbenchCatalog", catalog);
        assertEquals(Map.of("form", edited), reads.policyPanelForm().handler().read(subject, call));
        assertSame(created, reads.policyPanelCreateForm().handler().read(subject, Map.of("values", values)));

        var object = JSONObject.of("values", JSONObject.of("postType", 3));
        var roots = new PolicyEntryRoots.EntryRootsResult("p1", List.of(), List.of(), Set.of(), Map.of(),
                List.of(), List.of());
        var snapshot = Map.<String, Object>of("form", object, "entryRoots", roots, "entryDependencies", List.of());
        when(policyForms.readForm(eq(subject), eq("p1"), eq(new JSONObject(values)), eq(new JSONObject(catalog)), any(), any()))
                .thenReturn(snapshot);
        assertEquals(snapshot, reads.policyPanelForm().handler().read(subject, call));
    }

    @Test
    void fixedDeleteDescriptionsKeepTheReadGatesAndOwnersReasons() throws Exception {
        var role = reads.rolePanelDeleteRefusal();
        var policy = reads.policyPanelDeleteRefusal();
        var unit = reads.orgUnitPanelDeleteRefusal();
        var membership = reads.orgMembershipPanelDeleteRefusal();
        var position = reads.orgPositionPanelDeleteRefusal();
        var denied = new Decision(false, "MANAGEMENT_FORBIDDEN", "denied");
        allow(AuthorizationPolicies.CHANGE);
        allow("organization.units.delete");
        allow("organization.read");
        when(authorization.decide(subject, new Management(AuthorizationPolicies.READ))).thenReturn(denied);
        assertEquals(403, assertThrows(ResponseStatusException.class,
                () -> policy.handler().read(subject, Map.of("primaryKey", "p1"))).getStatusCode().value());
        when(authorization.decide(subject, new Management(RoleController.Operations.READ))).thenReturn(denied);
        assertEquals(403, assertThrows(ResponseStatusException.class,
                () -> role.handler().read(subject, Map.of("primaryKey", "r1"))).getStatusCode().value());
        allow(RoleController.Operations.READ);
        allow(AuthorizationPolicies.READ);
        when(authorization.decide(subject, new Management("organization.read"))).thenReturn(denied);
        for (var read : List.of(unit, membership, position)) {
            assertEquals(403, assertThrows(ResponseStatusException.class,
                    () -> read.handler().read(subject, Map.of("primaryKey", "org-1"))).getStatusCode().value());
        }
        verifyNoInteractions(roles, policies, organization);

        allow("organization.read");
        when(authorization.decide(subject, new Management(AuthorizationPolicies.CHANGE))).thenReturn(denied);
        when(authorization.decide(subject, new Management("organization.units.delete"))).thenReturn(denied);
        when(roles.deleteRefusal(eq(DOMAIN), eq("r1"), any())).thenReturn(JSONObject.of("reason", "Role has members"));
        when(policies.deleteRefusal(eq(DOMAIN), eq("p1"), any())).thenReturn(JSONObject.of("reason", "Reserved policy"));
        when(organization.unitDeleteRefusal(eq(DOMAIN), eq("org-1"), any())).thenReturn(JSONObject.of("reason", null));
        when(organization.unitDeleteRefusal(eq(DOMAIN), eq("org-2"), any())).thenReturn(JSONObject.of("reason", null));
        when(organization.inspectUnitDelete(eq(DOMAIN), eq("org-1"), any())).thenReturn(JSONObject.of(
                "available", true, "unitName", "Sales", "descendantCount", 1, "memberCount", 3,
                "positionCount", 2, "grantCount", 1, "sharedScopeCount", 1));
        when(organization.inspectMembershipRemove(eq(DOMAIN), eq("member-1"), any())).thenReturn(JSONObject.of("available", true));
        when(organization.inspectPositionDelete(eq(DOMAIN), eq("position-1"), any())).thenReturn(JSONObject.of(
                "available", false, "reason", "Position has assignments"));
        assertEquals(List.of("Role has members"),
                role.handler().read(subject, Map.of("operation", "roles.delete", "primaryKeys", List.of("r1"), "domainId", "outside")));
        assertEquals(List.of("Reserved policy"),
                policy.handler().read(subject, Map.of("operation", "permissionPolicies.delete", "primaryKeys", List.of("p1"))));
        var inspection = publicData("/panel/governance/org-units/delete/inspect", "{\"id\":\"org-1\"}");
        assertEquals(true, inspection.getBoolean("available"));
        assertEquals(1, inspection.getInteger("descendantCount"));
        assertEquals(java.util.Arrays.asList(null, null),
                unit.handler().read(subject, Map.of("operation", "orgUnits.delete", "primaryKeys", List.of("org-1", "org-2"))));
        assertEquals(java.util.Collections.singletonList(null),
                membership.handler().read(subject, Map.of("operation", "orgMemberships.remove", "primaryKeys", List.of("member-1"))));
        assertEquals(List.of("Position has assignments"),
                position.handler().read(subject, Map.of("operation", "orgPositions.delete", "primaryKeys", List.of("position-1"))));

        var missing = new GovernancePanelRefusal("ORG_UNIT_NOT_FOUND", "Organization not found");
        when(organization.unitDeleteRefusal(eq(DOMAIN), eq("outside"), any())).thenThrow(missing);
        assertEquals(List.of("Organization not found"),
                unit.handler().read(subject, Map.of("operation", "orgUnits.delete", "primaryKeys", List.of("outside"))));
    }

    @Test
    void organizationResolveUsesTheSameOrderedIdList() throws Exception {
        allow("organization.read");
        when(organization.resolveUnits(eq(DOMAIN), eq(List.of("org-2", "org-1")), any()))
                .thenReturn(JSONObject.of("options", List.of("two", "one")));
        var batchResult = reads.orgUnitPanelResolve().handler().read(subject,
                Map.of("values", List.of(" org-2 ", 3, "", "org-1")));
        assertEquals(JSONObject.of("options", List.of("two", "one")), batchResult);
    }

    @Test
    void positionDraftUsesTheSelectedUnitAndPreservesJacksonBoundValues() {
        allow("organization.read");
        var values = JSONObject.of("title", "Coordinator", "memberIds", List.of("u2"));
        var response = JSONObject.of("values", values);
        when(organization.positionCreateForm(eq(DOMAIN), eq("org-1"), eq(values), any())).thenReturn(response);
        assertSame(response, reads.orgPositionPanelCreateForm().handler().read(subject,
                Map.of("orgId", "org-1", "values", Map.of("title", "Coordinator", "memberIds", List.of("u2")))));
    }

    @Test
    void registeringTheReadsDoesNotMixRoleAndOrganizationOperations() {
        allow("roles.read");
        when(authorization.decide(subject, new Management("organization.read")))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "denied"));
        var missing = new GovernancePanelRefusal("ROLE_NOT_FOUND", "Not in this domain");
        when(roles.contributionPolicies(eq(DOMAIN), eq("outside"), any())).thenThrow(missing);
        try (var context = new AnnotationConfigApplicationContext()) {
            registerGovernanceReads(context);
            var beans = context.getBeansOfType(WorkbenchPanelRead.class).values();
            var policyRows = beans.stream().filter(r -> r.type().equals("platform:Role")
                    && r.name().equals("contributionPolicies")).findFirst().orElseThrow();
            var grant = beans.stream().filter(r -> r.type().equals("platform:OrgGrant")
                    && r.name().equals("form")).findFirst().orElseThrow();
            assertSame(missing, assertThrows(GovernancePanelRefusal.class,
                    () -> policyRows.handler().read(subject, Map.of("primaryKey", "outside"))));
            assertEquals(403, assertThrows(ResponseStatusException.class,
                    () -> grant.handler().read(subject, Map.of("primaryKey", "grant-1"))).getStatusCode().value());
            verifyNoInteractions(organization);
        }
    }

    private void registerGovernanceReads(AnnotationConfigApplicationContext context) {
        context.registerBean(RoleGovernancePanelSvc.class, () -> roles);
        context.registerBean(OrganizationGovernancePanelSvc.class, () -> organization);
        context.registerBean(PermissionPolicyGovernancePanelSvc.class, () -> policies);
        context.registerBean(AuthorizationService.class, () -> authorization);
        context.registerBean(PermissionPolicyFormSnapshotSvc.class, () -> policyForms);
        context.registerBean(PermissionAttributeGovernancePanelSvc.class, () -> attributes);
        context.register(GovernancePanelReads.class);
        context.refresh();
    }

    private JSONObject publicData(String path, String body) throws Exception {
        return (JSONObject) publicPayload(path, body);
    }

    private Object publicPayload(String path, String body) throws Exception {
        var actor = mock(User.class);
        when(actor.getDomainId()).thenReturn(DOMAIN);
        var mvc = MockMvcBuilders.standaloneSetup(new GovernancePanelController(null, roles, policies, organization, null, null))
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();
        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(actor);
            var envelope = JSON.parseObject(mvc.perform(post(path).contentType(MediaType.APPLICATION_JSON).content(body))
                    .andExpect(status().isOk()).andReturn().getResponse().getContentAsString());
            assertEquals(true, envelope.getBooleanValue("success"));
            return envelope.get("data");
        }
    }

    private void allow(String operation) {
        when(authorization.decide(subject, new Management(operation))).thenReturn(new Decision(true, null, null));
    }

    private static SysUser user(String id, String name, String login, int active) {
        var user = new SysUser();
        user.setId(id);
        user.setUserName(name);
        user.setLoginCode(login);
        user.setActive(active);
        user.setEnable(1);
        return user;
    }
}
