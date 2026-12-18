package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.fieldError;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.CSysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrantDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrant;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.schedules.PlatformTasks;
import io.ontomato.dataengine.schedules.TaskDefinition;
import io.ontomato.dataengine.schedules.TaskStore;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.agent.OntologyAgentLabels;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.EffectivePermissionView;
import io.ontomato.dataengine.service.sys.bean.OrganizationRoleGrantView;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareSource;
import io.ontomato.dataengine.service.sys.bean.OrganizationShareView;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Executors;
import java.util.function.Consumer;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionCallback;
import org.springframework.transaction.support.TransactionTemplate;

class RoleAndUserGovernancePanelTest {
    private static final String DOMAIN = "d1";
    private static final SubjectContext VIEWER = new SubjectContext(
            new VerifiedIdentity(DOMAIN, "viewer", CredentialLimit.UNRESTRICTED), null, Map.of(), Set.of(), Set.of());
    private static final GovernancePanelCopy COPY = GovernancePanelCopy.of("zh-CN");

    private final SysRoleDao roleDao = mock(SysRoleDao.class);
    private final SysRoleUserRltDao roleUserDao = mock(SysRoleUserRltDao.class);
    private final SysRolePostRltDao rolePostDao = mock(SysRolePostRltDao.class);
    private final SysOrgRoleGrantDao orgRoleGrantDao = mock(SysOrgRoleGrantDao.class);
    private final SysDomainMembershipDao membershipDao = mock(SysDomainMembershipDao.class);
    private final SysUserDao userDao = mock(SysUserDao.class);
    private final SysPostDao postDao = mock(SysPostDao.class);
    private final RoleSvc roleSvc = mock(RoleSvc.class);
    private final UserSvc userSvc = mock(UserSvc.class);
    private final WorkflowStepGrantDao workflowStepGrantDao = mock(WorkflowStepGrantDao.class);
    private final WorkflowDao workflowDao = mock(WorkflowDao.class);
    private final JdbcAuthorizationStore authorizationStore = mock(JdbcAuthorizationStore.class);
    private final SysDataPermissionDao dataPermissionDao = mock(SysDataPermissionDao.class);
    private final TransactionTemplate transactions = mock(TransactionTemplate.class);
    private final ManagementOperations managementOperations = new ManagementOperations(List.of(
            () -> List.of(
                    new ManagementOperations.Operation(AuthorizationPolicies.READ, "查看授权策略", ManagementOperations.Access.READ),
                    new ManagementOperations.Operation(AuthorizationPolicies.CHANGE, "变更授权策略", ManagementOperations.Access.CHANGE))));

    private final AdminService adminService = mock(AdminService.class);
    private final TaskStore taskStore = mock(TaskStore.class);
    private final CapabilityDefinitions definitions = mock(CapabilityDefinitions.class);
    private final PlatformTasks tasks = new PlatformTasks(taskStore, new SaTokenIdentityService(null, null),
            null, null, null, null, definitions, null, mock(DomainCoauthorValidator.class));
    private final PermissionPolicyObjectForm objectForm = spy(new PermissionPolicyObjectForm(
            mock(ApplicationCatalog.class), mock(ActionDao.class), mock(MetricViewDao.class), mock(FunctionDao.class),
            workflowDao, tasks, adminService));
    private final UserPermissionSvc userPermissionSvc = mock(UserPermissionSvc.class);
    private final AuthorizationPolicies authorizationPolicies = mock(AuthorizationPolicies.class);
    private final io.ontomato.dataengine.service.authorization.ObjectPermissionService objectPermissionService =
            mock(io.ontomato.dataengine.service.authorization.ObjectPermissionService.class);

    private final RoleGovernancePanelSvc rolePanelSvc = new RoleGovernancePanelSvc(
            roleSvc, roleDao, roleUserDao, rolePostDao, orgRoleGrantDao,
            membershipDao, userDao, postDao, transactions, authorizationPolicies,
            workflowStepGrantDao, workflowDao, authorizationStore, dataPermissionDao,
            objectForm, adminService, objectPermissionService);

    private final UserGovernancePanelSvc userPanelSvc = new UserGovernancePanelSvc(
            userSvc, roleSvc, userPermissionSvc, authorizationPolicies,
            rolePanelSvc, userDao, roleDao,
            mock(SysDomainDao.class), membershipDao, mock(TransactionTemplate.class));

    private final SysRole adminRole = role("r-admin", "domain_admin", 1);
    private final SysRole reservedRole = role("r-member", DomainMemberPolicy.ROLE_NAME, DomainMemberPolicy.ROLE_TYPE);
    private final SysRole regularRole = role("r-analyst", "Analyst", 0);

    @BeforeEach
    void setUp() {
        when(authorizationStore.effectiveVerb(any(), any())).thenCallRealMethod();
        when(authorizationStore.expandObjectGrants(eq(DOMAIN), org.mockito.ArgumentMatchers.nullable(String.class), any()))
                .thenAnswer(call -> call.<List<AuthorizationTypes.ObjectGrant>>getArgument(2).stream()
                        .map(grant -> new JdbcAuthorizationStore.EffectiveObjectGrant(grant.target(), grant.verb(), grant)).toList());
        when(authorizationPolicies.managementOperationCatalog(any())).thenAnswer(invocation -> {
            GovernancePanelCopy copy = invocation.getArgument(0);
            return new AuthorizationPolicies.ManagementOperationCatalog(List.of(
                    new AuthorizationPolicies.ManagementGroupItem("authorization",
                            copy.get("policy.opGroup.authorization"), null,
                            managementOperations.list().stream().map(operation ->
                                    new AuthorizationPolicies.ManagementOperationItem(operation.id(),
                                            copy.get("policy.op." + operation.id()), operation.access(),
                                            copy.get(operation.access() == ManagementOperations.Access.READ
                                                    ? "policy.access.read" : "policy.access.change"), List.of())).toList())));
        });
        when(authorizationPolicies.managementOperationCount()).thenReturn(managementOperations.list().size());
        when(roleDao.queryList(any())).thenReturn(List.of(adminRole, reservedRole, regularRole));
        when(roleDao.getById("r-admin")).thenReturn(adminRole);
        when(roleDao.getById("r-member")).thenReturn(reservedRole);
        when(roleDao.getById("r-analyst")).thenReturn(regularRole);
        when(membershipDao.queryList(any())).thenReturn(List.of());
        when(postDao.queryList(any())).thenReturn(List.of());
        doAnswer(invocation -> {
            Consumer<TransactionStatus> action = invocation.getArgument(0);
            action.accept(null);
            return null;
        }).when(transactions).executeWithoutResult(any());
    }

    @Test
    void roleListChecksOrganizationGrantsOnlyForItsPageAndWhenRequested() {
        SysRole unbound = role("r-free", "Free", 0);
        var page = new Page<SysRole>();
        page.setData(List.of(regularRole, unbound));
        page.setTotalRows(12);
        when(roleSvc.getRolePage(2, 2, "filtered", DOMAIN)).thenReturn(page);
        when(orgRoleGrantDao.queryList(CSysOrgRoleGrant.builder().domainIdEqual(DOMAIN)
                .roleIds(Set.of(regularRole.getId(), unbound.getId())).build()))
                .thenReturn(List.of(SysOrgRoleGrant.builder().roleId(regularRole.getId()).build()));

        JSONObject plain = rolePanelSvc.query(DOMAIN, "filtered", 2, 2, COPY);
        verifyNoInteractions(orgRoleGrantDao);
        var inspected = rolePanelSvc.queryWithDeleteReasons(DOMAIN, "filtered", 2, 2, COPY);
        assertEquals(plain, inspected.value());
        assertEquals(COPY.get("role.unavailable.usedByOrgGrants"), inspected.deleteReasons().get(regularRole.getId()));
        assertTrue(inspected.deleteReasons().containsKey(unbound.getId()));
        assertNull(inspected.deleteReasons().get(unbound.getId()));
    }

    @Test
    void reservedDomainMemberRoleNeverAppearsInUserOrRoleAssignmentOptionsAndCannotBeAssigned() {
        assertTrue(DomainMemberPolicy.isReservedRole(reservedRole));
        assertFalse(DomainMemberPolicy.isReservedRole(regularRole));

        // Role options exclude reserved role
        JSONObject roleOptions = rolePanelSvc.options(DOMAIN, COPY);
        List<String> roleOptionIds = roleOptions.getJSONArray("options").stream()
                .map(JSONObject.class::cast)
                .map(opt -> opt.getString("value"))
                .toList();
        assertEquals(List.of("r-analyst", "r-admin"), roleOptionIds);
        assertFalse(roleOptionIds.contains("r-member"));

        // User form roleIds options exclude reserved role
        JSONObject userForm = userPanelSvc.form(DOMAIN, null, null, null, COPY);
        JSONObject roleIdsField = fieldByPath(userForm.getJSONArray("fields"), "/roleIds");
        List<String> userRoleOptionIds = roleIdsField.getJSONObject("control").getJSONArray("options").stream()
                .map(JSONObject.class::cast)
                .map(opt -> opt.getString("value"))
                .toList();
        assertEquals(List.of("r-analyst", "r-admin"), userRoleOptionIds);
        assertFalse(userRoleOptionIds.contains("r-member"));

        // User save rejects assigning reserved role id
        when(userDao.queryList(any())).thenReturn(List.of());
        GovernancePanelRefusal refused = assertThrows(GovernancePanelRefusal.class, () -> userPanelSvc.save(DOMAIN, JSONObject.of(
                "loginCode", "alice",
                "userName", "Alice",
                "loginPasswd", "Str0ng!Pass",
                "roleIds", List.of("r-member")), COPY));
        JSONObject envelope = new JSONObject();
        refused.writeTo(envelope);
        assertEquals("/roleIds", envelope.getJSONArray("errors").getJSONObject(0).getString("field"));
    }

    @Test
    void domainAdminRolePresentsFixedManagementOperationsAsReadOnlyAndReservedRoleIsReadOnly() {
        when(roleSvc.getRoleUsers("r-admin", DOMAIN)).thenReturn(List.of());
        when(roleSvc.getRolePosts("r-admin", DOMAIN)).thenReturn(List.of());

        JSONObject adminForm = rolePanelSvc.form(DOMAIN, "r-admin", null, COPY);
        JSONObject nameField = fieldByPath(adminForm.getJSONArray("fields"), "/roleName");
        assertTrue(nameField.getBooleanValue("readOnly"));

        JSONObject fixedOperationsField = fieldByPath(adminForm.getJSONArray("fields"), "/fixedManagementOperations");
        assertTrue(fixedOperationsField.getBooleanValue("readOnly"));
        assertEquals(COPY.get("role.readonly.adminFixedManagement"), fixedOperationsField.getString("readOnlyReason"));
        assertEquals(
                List.of(AuthorizationPolicies.CHANGE, AuthorizationPolicies.READ),
                adminForm.getJSONObject("values").getList("fixedManagementOperations", String.class));

        JSONArray options = fixedOperationsField.getJSONObject("control").getJSONArray("options");
        assertEquals(2, options.size());
        assertEquals(COPY.get("policy.op." + AuthorizationPolicies.CHANGE), options.getJSONObject(0).getString("label"));

        // record() exposes fixedManagementOperationCount
        when(orgRoleGrantDao.queryList(any())).thenReturn(List.of());
        JSONObject adminRecord = rolePanelSvc.record(DOMAIN, "r-admin", COPY);
        assertEquals(2, adminRecord.getJSONObject("fields").getIntValue("fixedManagementOperationCount"));

        // Reserved domain_member role form is completely read-only and cannot be saved or deleted
        when(roleSvc.getRoleUsers("r-member", DOMAIN)).thenReturn(List.of());
        when(roleSvc.getRolePosts("r-member", DOMAIN)).thenReturn(List.of());
        JSONObject memberForm = rolePanelSvc.form(DOMAIN, "r-member", null, COPY);
        for (Object raw : memberForm.getJSONArray("fields")) {
            JSONObject field = (JSONObject) raw;
            assertTrue(field.getBooleanValue("readOnly"), field.getString("path") + " must be readOnly");
            assertEquals(COPY.get("role.readonly.domainMemberManaged"), field.getString("readOnlyReason"));
        }

        GovernancePanelRefusal saveRefused = assertThrows(GovernancePanelRefusal.class,
                () -> rolePanelSvc.save(DOMAIN, JSONObject.of("id", "r-member", "roleName", "x"), COPY));
        assertEquals("ROLE_DOMAIN_MEMBER_PROTECTED", saveRefused.code());

        assertEquals(COPY.get("role.unavailable.domainMemberDelete"),
                rolePanelSvc.deleteRefusal(DOMAIN, "r-member", COPY).getString("reason"));
        GovernancePanelRefusal deleteRefused = assertThrows(GovernancePanelRefusal.class,
                () -> rolePanelSvc.delete(DOMAIN, "r-member", COPY));
        assertEquals("ROLE_DOMAIN_MEMBER_PROTECTED", deleteRefused.code());
    }

    @Test
    void roleContributionReportsItsPoliciesAndTheWorkflowStepsPublishedToIt() {
        SysPost dataPolicy = policy("p-data", "业务数据策略", 2);
        SysPost apiPolicy = policy("p-api", "接口策略", 1);
        when(roleSvc.getRolePosts("r-analyst", DOMAIN)).thenReturn(List.of(
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-data").build(),
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-api").build()));
        when(postDao.getByIds(any())).thenReturn(List.of(dataPolicy, apiPolicy));

        JSONArray policies = rolePanelSvc.contributionPolicies(DOMAIN, "r-analyst", COPY);
        assertEquals(List.of("p-data", "p-api"), policies.stream()
                .map(JSONObject.class::cast).map(row -> row.getString("primaryKey")).toList());
        assertEquals(COPY.get("policy.type.businessData"), policies.getJSONObject(0)
                .getJSONObject("fields").getString("policyType"));
        assertEquals(COPY.get("policy.type.management"), policies.getJSONObject(1)
                .getJSONObject("fields").getString("policyType"));

        Workflow approval = workflow("w-1", "报销审批", step(1, "部门领导审批"), step(2, "财务复核"));
        when(workflowDao.queryActiveById("w-1", DOMAIN)).thenReturn(approval);
        when(workflowStepGrantDao.inDomain(DOMAIN)).thenReturn(List.of(
                new WorkflowStepGrantDao.Entry(grant("w-1", 2, "r-analyst", GrantScope.ALL), true),
                new WorkflowStepGrantDao.Entry(grant("w-1", 1, "r-analyst",
                        new GrantScope(GrantScope.Kind.self_organization, "Employee", "orgId")), true),
                // Another role's step, and a grant whose version is no longer in force, are not this role's contribution.
                new WorkflowStepGrantDao.Entry(grant("w-1", 1, "r-admin", GrantScope.ALL), true),
                new WorkflowStepGrantDao.Entry(grant("w-1", 2, "r-analyst", GrantScope.ALL), false)));

        JSONArray steps = rolePanelSvc.contributionWorkflowSteps(DOMAIN, "r-analyst", COPY);
        assertEquals(2, steps.size());
        JSONObject first = steps.getJSONObject(0);
        assertEquals("报销审批", first.getString("label"));
        assertEquals("报销审批", first.getJSONObject("fields").getString("workflowName"));
        assertEquals("1. 部门领导审批", first.getJSONObject("fields").getString("step"));
        assertEquals(COPY.get("policy.scope.self_organization") + " (Employee.orgId)",
                first.getJSONObject("fields").getString("scope"));
        assertEquals("2. 财务复核", steps.getJSONObject(1).getJSONObject("fields").getString("step"));
        assertEquals(COPY.get("policy.scope.all"), steps.getJSONObject(1).getJSONObject("fields").getString("scope"));
    }

    /** A save answers with the other side of each link it made or broke: those objects' own records change with it. */
    @Test
    void roleAndUserSavesNameTheLinksTheyMadeOrBroke() {
        SysUser alice = user("u-alice", "alice", "Alice");
        SysUser bob = user("u-bob", "bob", "Bob");
        when(membershipDao.queryList(any())).thenReturn(List.of(membership("u-alice"), membership("u-bob")));
        when(userDao.getById("u-alice")).thenReturn(alice);
        when(userDao.getByIds(any())).thenReturn(List.of(alice, bob));
        when(postDao.queryList(any())).thenReturn(List.of(policy("p-data", "Data", 2), policy("p-api", "API", 1)));
        when(roleSvc.getRoleUsers("r-analyst", DOMAIN)).thenReturn(List.of(
                SysRoleUserRlt.builder().roleId("r-analyst").userId("u-alice").build()));
        when(roleSvc.getRolePosts("r-analyst", DOMAIN)).thenReturn(List.of(
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-data").build()));
        when(roleSvc.saveOrUpdate(any())).thenReturn("r-analyst");
        when(transactions.execute(any())).thenAnswer(invocation ->
                invocation.<TransactionCallback<?>>getArgument(0).doInTransaction(null));

        JSONObject role = rolePanelSvc.save(DOMAIN, JSONObject.of("id", "r-analyst",
                "userIds", List.of("u-bob"), "postIds", List.of("p-data", "p-api"),
                "submittedFields", List.of("/userIds", "/postIds")), COPY);
        assertEquals(List.of("u-alice", "u-bob"), role.get("changedUserIds"));
        assertEquals(List.of("p-api"), role.get("changedPolicyIds"));

        when(roleSvc.getUserRoles(Set.of("u-alice"), DOMAIN)).thenReturn(Map.of("u-alice", List.of(regularRole)));
        when(userSvc.getPermissionAttributes(Set.of("u-alice"), DOMAIN)).thenReturn(Map.of());
        JSONObject user = userPanelSvc.save(DOMAIN, JSONObject.of("id", "u-alice",
                "roleIds", List.of("r-admin"), "submittedFields", List.of("/roleIds")), COPY);
        assertEquals(List.of("r-analyst", "r-admin"), user.get("changedRoleIds"));
    }

    @Test
    void aMembersDerivedValuesShowOnlyToReadersOfTheSourceFieldAndAlwaysReadOnly() throws Exception {
        when(membershipDao.queryList(any())).thenReturn(List.of(membership("u-alice")));
        when(userDao.getById("u-alice")).thenReturn(user("u-alice", "alice", "Alice"));
        when(roleSvc.getUserRoles(Set.of("u-alice"), DOMAIN)).thenReturn(Map.of("u-alice", List.of(regularRole)));
        when(userSvc.getPermissionAttributes(Set.of("u-alice"), DOMAIN))
                .thenReturn(Map.of("u-alice", Map.of("region", List.of("north"))));
        var source = new io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource(
                "empNo", "Employee", "wecom", "loginCode", "empNo", "exact");
        // As the owner does: values are read only where the reader's predicate admits the source.
        when(userSvc.getDerivedPermissionAttributes(eq("u-alice"), eq(DOMAIN), any())).thenAnswer(call -> List.of(
                new io.ontomato.dataengine.service.sys.bean.DerivedPermissionAttribute(source,
                        call.<java.util.function.Predicate<io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource>>getArgument(2)
                                .test(source) ? List.of("E001", "E009") : null)));
        var reader = new io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission();
        var employee = new io.ontomato.dataengine.service.sys.bean.permission.FieldPermission("Employee");
        employee.getVisibleFields().add("empNo");
        reader.addFieldPermission(employee);
        when(userPermissionSvc.getDataPermission("reader", DOMAIN)).thenReturn(reader);
        when(userPermissionSvc.getDataPermission("outsider", DOMAIN))
                .thenReturn(new io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission());

        JSONObject shown = userPanelSvc.form(DOMAIN, "u-alice", null, "reader", COPY);
        JSONObject hidden = userPanelSvc.form(DOMAIN, "u-alice", null, "outsider", COPY);
        GovernanceFormContractOutput.write("member-with-derived-attributes", shown);

        JSONObject field = shown.getJSONArray("fields").stream().map(JSONObject.class::cast)
                .filter(candidate -> "/derivedAttributes".equals(candidate.getString("path"))).findFirst().orElseThrow();
        assertTrue(field.getBooleanValue("readOnly"));
        assertEquals("domainAccess", field.getString("section"));
        assertEquals(List.of(Map.of("name", "empNo", "values", List.of("E001", "E009"),
                        "source", "Employee.empNo（wecom = 登录名，区分大小写）")),
                shown.getJSONObject("values").get("derivedAttributes"));
        assertEquals(List.of(Map.of("name", "empNo", "values", List.of(),
                        "source", "Employee.empNo（wecom = 登录名，区分大小写）；你无权查看该来源字段，不显示值")),
                hidden.getJSONObject("values").get("derivedAttributes"));
        // Stored attributes stay in their own editable field.
        assertEquals(List.of(Map.of("name", "region", "values", List.of("north"))),
                shown.getJSONObject("values").get("permissionAttributes"));
    }

    @Test
    void saveShowsOwnerRoleNameConflictOnTheExistingField() {
        when(roleSvc.hasRoleNameConflict(DOMAIN, null, "Analyst")).thenReturn(true);

        var refusal = assertThrows(GovernancePanelRefusal.class,
                () -> rolePanelSvc.save(DOMAIN, JSONObject.of("roleName", "Analyst"), COPY));

        assertEquals("ROLE_INVALID_INPUT", refusal.code());
        assertEquals(fieldError("/roleName", "already_exists", COPY.get("role.error.nameExists")),
                refusal.fieldErrors().getFirst());
        verify(roleSvc).hasRoleNameConflict(DOMAIN, null, "Analyst");
        verifyNoInteractions(transactions);
    }

    @Test
    void roleContributionReadsAnUnknownRoleAsNotFound() {
        GovernancePanelRefusal refused = assertThrows(GovernancePanelRefusal.class,
                () -> rolePanelSvc.contributionWorkflowSteps(DOMAIN, "r-missing", COPY));
        assertEquals("ROLE_NOT_FOUND", refused.code());
    }

    @Test
    void adminRolePoliciesListOnlyExistingRolesInTheSameDomain() {
        SysPost policy = policy("p-mgmt", "Management", 1);
        SysRole foreignRole = role("r-foreign", "Foreign", 0);
        foreignRole.setDomainId("d2");
        var adminLink = SysRolePostRlt.builder().roleId("r-admin").postId("p-mgmt").build();
        var analystLink = SysRolePostRlt.builder().roleId("r-analyst").postId("p-mgmt").build();
        var deletedLink = SysRolePostRlt.builder().roleId("r-deleted").postId("p-mgmt").build();
        var foreignLink = SysRolePostRlt.builder().roleId("r-foreign").postId("p-mgmt").build();
        when(roleSvc.getRolePosts("r-admin", DOMAIN)).thenReturn(List.of(adminLink));
        when(postDao.getByIds(Set.of("p-mgmt"))).thenReturn(List.of(policy));
        when(rolePostDao.queryList(any())).thenReturn(List.of(adminLink, analystLink, deletedLink, foreignLink));
        when(roleDao.getByIds(any())).thenReturn(List.of(regularRole, foreignRole));

        JSONArray policies = rolePanelSvc.policies(DOMAIN, "r-admin", COPY);

        assertEquals(1, policies.size());
        JSONObject row = policies.getJSONObject(0);
        assertEquals("p-mgmt", row.getString("primaryKey"));
        JSONObject fields = row.getJSONObject("fields");
        JSONArray otherRoles = fields.getJSONArray("otherRoles");
        assertEquals(1, fields.getIntValue("otherRoleCount"));
        assertEquals(1, otherRoles.size());
        assertEquals("r-analyst", otherRoles.getJSONObject(0).getString("primaryKey"));
    }

    @Test
    void roleDetailReadsPoliciesMembersCandidatesAndAssignOperations() {
        SysUser alice = user("u-alice", "alice", "Alice");
        SysUser bob = user("u-bob", "bob", "Bob");
        SysPost mgmtPolicy = policy("p-mgmt", "管理策略", 1);
        SysPost objPolicy = policy("p-obj", "入口对象策略", 3);
        SysPost dataPolicy = policy("p-data", "业务数据策略", 2);

        when(membershipDao.queryList(any())).thenReturn(List.of(membership("u-alice"), membership("u-bob")));
        when(userDao.getByIds(any())).thenReturn(List.of(alice, bob));
        when(postDao.queryList(any())).thenReturn(List.of(mgmtPolicy, objPolicy, dataPolicy));
        when(roleSvc.getRoleUsers("r-analyst", DOMAIN)).thenReturn(List.of(
                SysRoleUserRlt.builder().roleId("r-analyst").userId("u-alice").build()));
        when(roleSvc.getUserRoles(any(), eq(DOMAIN))).thenReturn(Map.of(
                "u-alice", List.of(regularRole, adminRole)));

        JSONArray members = rolePanelSvc.members(DOMAIN, "r-analyst", COPY);
        assertEquals(1, members.size());
        JSONObject aliceRow = members.getJSONObject(0);
        assertEquals("u-alice", aliceRow.getString("primaryKey"));
        assertEquals("platform:User", aliceRow.getJSONObject("fields").getJSONObject("userName").getString("className"));
        assertEquals("Alice", aliceRow.getJSONObject("fields").getJSONObject("userName").getString("label"));
        JSONArray memberOtherRoles = aliceRow.getJSONObject("fields").getJSONArray("otherRoles");
        assertEquals(1, memberOtherRoles.size());
        assertEquals("r-admin", memberOtherRoles.getJSONObject(0).getString("primaryKey"));

        JSONArray memberCandidates = rolePanelSvc.memberCandidates(DOMAIN, "r-analyst", COPY);
        assertEquals(1, memberCandidates.size());
        assertEquals("u-bob", memberCandidates.getJSONObject(0).getString("primaryKey"));
        assertEquals("Bob", memberCandidates.getJSONObject(0).getJSONObject("fields").getString("userName"));

        when(roleSvc.getRolePosts("r-analyst", DOMAIN)).thenReturn(List.of(
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-mgmt").build(),
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-obj").build()));
        when(postDao.getByIds(any())).thenReturn(List.of(mgmtPolicy, objPolicy));
        when(rolePostDao.queryList(any())).thenReturn(List.of(
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-mgmt").build(),
                SysRolePostRlt.builder().roleId("r-admin").postId("p-mgmt").build(),
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-obj").build()));
        when(roleDao.getByIds(any())).thenReturn(List.of(adminRole));
        when(dataPermissionDao.queryList(any())).thenReturn(List.of(dataRule("p-data")));
        when(authorizationStore.countManagementOperationsByPolicy(eq(DOMAIN), any())).thenReturn(Map.of("p-mgmt", 12L));
        when(authorizationStore.policyObjectGrants(DOMAIN, "p-obj")).thenReturn(List.of(
                new AuthorizationTypes.ObjectGrant("p-obj", new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.ENTRY, "e-1"), AuthorizationTypes.Verb.USE, null),
                new AuthorizationTypes.ObjectGrant("p-obj", new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.PANEL, "pan-1"), AuthorizationTypes.Verb.USE, null),
                new AuthorizationTypes.ObjectGrant("p-obj", new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.WORKFLOW, "wf-1"), AuthorizationTypes.Verb.USE, null)));

        JSONArray policies = rolePanelSvc.policies(DOMAIN, "r-analyst", COPY);
        assertEquals(2, policies.size());
        JSONObject mgmtRow = policies.getJSONObject(0);
        assertEquals("platform:PermissionPolicy", mgmtRow.getJSONObject("fields").getJSONObject("policyName").getString("className"));
        assertEquals(COPY.format("role.policySummary.management", Map.of("count", 12L)),
                mgmtRow.getJSONObject("fields").getString("grantSummary"));
        assertEquals(1, mgmtRow.getJSONObject("fields").getJSONArray("otherRoles").size());

        JSONObject objRow = policies.getJSONObject(1);
        assertEquals(COPY.format("role.policySummary.object", Map.of("entries", 1L, "objects", 2L)),
                objRow.getJSONObject("fields").getString("grantSummary"));
        assertEquals(0, objRow.getJSONObject("fields").getJSONArray("otherRoles").size());
        verify(authorizationStore, times(1)).policyObjectGrants(DOMAIN, "p-obj");

        JSONArray policyCandidates = rolePanelSvc.policyCandidates(DOMAIN, "r-analyst", COPY);
        assertEquals(1, policyCandidates.size());
        assertEquals("p-data", policyCandidates.getJSONObject(0).getString("primaryKey"));
        assertEquals(COPY.format("role.policySummary.data", Map.of("count", 1L)),
                policyCandidates.getJSONObject(0).getJSONObject("fields").getString("grantSummary"));

        rolePanelSvc.addMembers(DOMAIN, "r-analyst", List.of("u-bob", "u-bob"), COPY);
        verify(roleSvc).replaceRoleUserRlt(eq("r-analyst"), eq(new LinkedHashSet<>(List.of("u-alice", "u-bob"))), eq(DOMAIN));

        rolePanelSvc.removeMembers(DOMAIN, "r-analyst", List.of("u-alice"), COPY);
        verify(roleSvc).replaceRoleUserRlt(eq("r-analyst"), eq(Set.of()), eq(DOMAIN));

        rolePanelSvc.addPolicies(DOMAIN, "r-analyst", List.of("p-data"), COPY);
        verify(roleSvc).replaceRolePostRlt(eq("r-analyst"), eq(new LinkedHashSet<>(List.of("p-mgmt", "p-obj", "p-data"))), eq(DOMAIN));

        rolePanelSvc.removePolicies(DOMAIN, "r-analyst", List.of("p-mgmt"), COPY);
        verify(roleSvc).replaceRolePostRlt(eq("r-analyst"), eq(new LinkedHashSet<>(List.of("p-obj"))), eq(DOMAIN));

        assertNull(rolePanelSvc.assignRefusal(DOMAIN, "r-analyst", COPY).get("reason"));
        assertEquals(COPY.get("role.readonly.domainMemberManaged"),
                rolePanelSvc.assignRefusal(DOMAIN, "r-member", COPY).getString("reason"));
        assertTrue(rolePanelSvc.memberCandidates(DOMAIN, "r-member", COPY).isEmpty());
        assertTrue(rolePanelSvc.policyCandidates(DOMAIN, "r-member", COPY).isEmpty());
        assertEquals("ROLE_DOMAIN_MEMBER_PROTECTED", assertThrows(GovernancePanelRefusal.class,
                () -> rolePanelSvc.addMembers(DOMAIN, "r-member", List.of("u-bob"), COPY)).code());
        assertEquals("ROLE_USER_INVALID", assertThrows(GovernancePanelRefusal.class,
                () -> rolePanelSvc.addMembers(DOMAIN, "r-analyst", List.of("u-other-domain"), COPY)).code());
    }

    private static SysUser user(String id, String loginCode, String userName) {
        SysUser user = new SysUser();
        user.setId(id);
        user.setLoginCode(loginCode);
        user.setUserName(userName);
        user.setActive(1);
        user.setEnable(1);
        return user;
    }

    private static SysDomainMembership membership(String userId) {
        SysDomainMembership membership = new SysDomainMembership();
        membership.setDomainId(DOMAIN);
        membership.setUserId(userId);
        return membership;
    }

    private static SysDataPermission dataRule(String postId) {
        SysDataPermission permission = new SysDataPermission();
        permission.setPostId(postId);
        return permission;
    }

    private static SysPost policy(String id, String name, int type) {
        SysPost post = new SysPost();
        post.setId(id);
        post.setDomainId(DOMAIN);
        post.setPostName(name);
        post.setPostType(type);
        return post;
    }

    private static Workflow workflow(String id, String name, WorkflowStep... steps) {
        Workflow workflow = new Workflow();
        workflow.setId(id);
        workflow.setDomainId(DOMAIN);
        workflow.setName(name);
        workflow.setSteps(List.of(steps));
        return workflow;
    }

    private static WorkflowStep step(int no, String name) {
        WorkflowStep step = new WorkflowStep();
        step.setStepNo(no);
        step.setName(name);
        return step;
    }

    private static WorkflowStepGrant grant(String workflowId, int stepNo, String roleId, GrantScope scope) {
        return new WorkflowStepGrant(DOMAIN, workflowId, 3, stepNo, roleId, "a-1", scope);
    }

    private static SysRole role(String id, String name, int type) {
        SysRole role = new SysRole();
        role.setId(id);
        role.setDomainId(DOMAIN);
        role.setRoleName(name);
        role.setRoleType(type);
        return role;
    }

    /** Each organization grant reaching a member is one row naming whom it is given to and where it is edited. */
    @Test
    void memberGrantSourcesGroupRolesAndSharesByGrantAndNameTheGivingOrganization() {
        var member = "u-alice";
        when(userDao.getById(member)).thenReturn(user(member, "alice", "Alice"));
        when(membershipDao.queryList(any())).thenReturn(List.of(membership(member)));
        var dataPermission = new UserDataPermission();
        var leadShare = new OrganizationShareView("position", "pos-lead", "org-east", "self_subtree", "org-east", null);
        when(userPermissionSvc.getEffectivePermissionView(member, DOMAIN)).thenReturn(new EffectivePermissionView(
                List.of(), List.of(
                        new OrganizationRoleGrantView("g1", "subtree", "org-sales", "org-sales", "r-analyst"),
                        new OrganizationRoleGrantView("g2", "position", "pos-lead", "org-east", "r-analyst")),
                List.of(regularRole), dataPermission, dataPermission, dataPermission,
                List.of(new OrganizationShareSource(leadShare, List.of("org-east"), 3, List.of())),
                Map.of("org-sales", List.of("公司", "销售部"), "org-east", List.of("公司", "销售部", "华东组")),
                Map.of("pos-lead", List.of("公司", "销售部", "华东组", "组长")), Map.of()));

        var rows = userPanelSvc.effectiveGrantSources(DOMAIN, member, COPY);

        assertEquals(List.of("subtree:org-sales", "position:pos-lead"),
                rows.stream().map(row -> row.getString("primaryKey")).toList());
        var sales = rows.getFirst().getJSONObject("fields");
        assertEquals("公司 / 销售部及下级全体成员", sales.getString("source"));
        assertEquals(List.of(), sales.getJSONArray("shares"));
        var lead = rows.get(1).getJSONObject("fields");
        assertEquals("岗位「公司 / 销售部 / 华东组 / 组长」", lead.getString("source"));
        assertEquals("r-analyst", lead.getJSONArray("roles").getJSONObject(0).getString("primaryKey"));
        assertEquals(List.of("华东组及下级全体成员（3 人）"), lead.getJSONArray("shares"));
        assertEquals("platform:OrgUnit", lead.getJSONObject("organization").getString("className"));
        assertEquals("org-east", lead.getJSONObject("organization").getString("primaryKey"));
    }

    @Test
    void roleAndMemberEffectiveAccessResolveTriggerNamesOnWorkersUsingTheViewer() throws Exception {
        var grant = new AuthorizationTypes.ObjectGrant("p-trigger",
                new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.TRIGGER, "trigger-nightly"),
                AuthorizationTypes.Verb.USE, null);
        when(authorizationStore.policies(DOMAIN, Set.of("r-analyst"))).thenReturn(List.of(
                new AuthorizationTypes.PolicyRef("r-analyst", "p-trigger", AuthorizationTypes.PolicyKind.OBJECT)));
        when(authorizationStore.effectivePolicyObjectGrants(DOMAIN, "p-trigger")).thenReturn(List.of(grant));
        when(postDao.getByIds(any())).thenReturn(List.of(policy("p-trigger", "Trigger policy", 3)));

        var member = "u-alice";
        when(userDao.getById(member)).thenReturn(user(member, "alice", "Alice"));
        when(membershipDao.queryList(any())).thenReturn(List.of(membership(member)));
        when(roleDao.getByIds(any())).thenReturn(List.of(regularRole));
        var dataPermission = new UserDataPermission();
        when(userPermissionSvc.getEffectivePermissionView(member, DOMAIN)).thenReturn(new EffectivePermissionView(
                List.of(regularRole), List.of(), List.of(regularRole), dataPermission, dataPermission,
                dataPermission, List.of(), Map.of(), Map.of(), Map.of()));
        when(authorizationPolicies.subjectAttribution(DOMAIN, member)).thenReturn(
                new AuthorizationTypes.SubjectAttribution(false, List.of(new AuthorizationTypes.PolicyAttribution(
                        "p-trigger", List.of("r-analyst"), Set.of(), List.of(grant)))));

        var trigger = mock(Trigger.class);
        when(trigger.id()).thenReturn("trigger-nightly");
        when(trigger.definition()).thenReturn(new TaskDefinition(
                "Nightly Sync", null, null, null, null, "UTC", null, null, "action", "posting"));
        when(taskStore.candidates(DOMAIN, null, null, null)).thenReturn(List.of(trigger));
        when(definitions.canRead(eq(VIEWER), any())).thenReturn(true);

        try (var worker = Executors.newSingleThreadExecutor()) {
            for (String category : new String[] {"object", null}) {
                var roleRows = worker.submit(
                        () -> rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", category, null, COPY)).get();
                var memberRows = worker.submit(
                        () -> userPanelSvc.effectiveAccess(VIEWER, member, category, null, COPY)).get();
                for (var rows : List.of(roleRows, memberRows)) {
                    var row = rows.stream().map(JSONObject.class::cast)
                            .filter(record -> "object:TRIGGER:trigger-nightly".equals(record.getString("primaryKey")))
                            .findFirst().orElseThrow();
                    assertEquals(COPY.get("policy.kind.trigger") + " · Nightly Sync", row.getJSONObject("fields").getString("object"));
                }
            }
        }
    }

    @Test
    void effectiveAccessAndCountsShareRoleSetOwnerForRegularAdminReservedRolesAndMembers() {
        SysPost objPolicy = policy("p-obj", "Sales Objects", 3);
        SysPost mgmtPolicy = policy("p-mgmt", "Policy Readers", 1);
        SysPost dataPolicy = policy("p-data", "Order Data", 2);
        SysPost memberDefaultPolicy = policy("p-member-default", "Domain Member Default", 3);
        when(postDao.getByIds(any())).thenAnswer(inv -> {
            java.util.Collection<String> ids = inv.getArgument(0);
            return List.of(objPolicy, mgmtPolicy, dataPolicy, memberDefaultPolicy).stream()
                    .filter(p -> ids.contains(p.getId())).toList();
        });

        var entryGrant = new AuthorizationTypes.ObjectGrant(
                "p-obj", new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.ENTRY, "app/home"),
                AuthorizationTypes.Verb.ENTER, null);
        var panelGrant = new AuthorizationTypes.ObjectGrant(
                "p-obj", new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.PANEL, "panel-1"),
                AuthorizationTypes.Verb.USE, null);
        var actionGrant = new AuthorizationTypes.ObjectGrant(
                "p-obj", new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.ACTION, "act-1"),
                AuthorizationTypes.Verb.EXECUTE, new GrantScope(GrantScope.Kind.all, null, null));
        var memberEntryGrant = new AuthorizationTypes.ObjectGrant(
                "p-member-default", new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.ENTRY, "app/workspace"),
                AuthorizationTypes.Verb.ENTER, null);

        when(authorizationStore.policies(DOMAIN, Set.of("r-analyst"))).thenReturn(List.of(
                new AuthorizationTypes.PolicyRef("r-analyst", "p-obj", AuthorizationTypes.PolicyKind.OBJECT),
                new AuthorizationTypes.PolicyRef("r-analyst", "p-mgmt", AuthorizationTypes.PolicyKind.MANAGEMENT)));
        when(authorizationStore.policies(DOMAIN, Set.of("r-admin"))).thenReturn(List.of());
        when(authorizationStore.policies(DOMAIN, Set.of("r-member"))).thenReturn(List.of(
                new AuthorizationTypes.PolicyRef("r-member", "p-member-default", AuthorizationTypes.PolicyKind.OBJECT)));
        when(authorizationStore.managementOperations(DOMAIN, Set.of("p-mgmt")))
                .thenReturn(Set.of(AuthorizationPolicies.READ));
        when(authorizationStore.effectivePolicyObjectGrants(DOMAIN, "p-obj"))
                .thenReturn(List.of(entryGrant, panelGrant, actionGrant));
        when(authorizationStore.effectivePolicyObjectGrants(DOMAIN, "p-member-default"))
                .thenReturn(List.of(memberEntryGrant));

        doReturn(List.of(
                new PermissionPolicyObjectForm.EntryItem("app/home", "Home", "Sales App", "app", "/home"),
                new PermissionPolicyObjectForm.EntryItem("app/workspace", "Workspace", "Home App", "app", "/workspace")))
                .when(objectForm).entryCatalog(eq(DOMAIN), any());
        doReturn("Orders Panel").when(objectForm).objectName(
                eq(VIEWER), eq(AuthorizationTypes.Kind.PANEL), eq("panel-1"), any(), any());
        doReturn("Approve Order").when(objectForm).objectName(
                eq(VIEWER), eq(AuthorizationTypes.Kind.ACTION), eq("act-1"), any(), any());

        when(roleSvc.getRolePosts("r-analyst", DOMAIN)).thenReturn(List.of(
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-data").postType(2).build()));
        when(roleSvc.getRolePosts("r-admin", DOMAIN)).thenReturn(List.of());
        when(roleSvc.getRolePosts("r-member", DOMAIN)).thenReturn(List.of());
        SysDataPermission rowPerm = new SysDataPermission();
        rowPerm.setPostId("p-data");
        rowPerm.setClassName("Order");
        rowPerm.setDataType(1);
        rowPerm.setPermission("{\"and\":[{\"field\":\"dept\",\"operator\":\"=\",\"value\":{\"$param\":{\"source\":\"org\",\"attribute\":\"self\"}}}]}");
        SysDataPermission fieldPerm = new SysDataPermission();
        fieldPerm.setPostId("p-data");
        fieldPerm.setClassName("Order");
        fieldPerm.setDataType(2);
        fieldPerm.setPermission("{\"amount\":1}");
        when(dataPermissionDao.queryList(any())).thenReturn(List.of(rowPerm, fieldPerm));
        when(adminService.getJSONRule(DOMAIN)).thenReturn(Map.of("classDef", List.of(Map.of(
                "className", "Order", "showName", "  订单  ",
                "attrs", List.of(Map.of("name", "amount", "showName", "金额"))))));

        Workflow wf = workflow("wf-1", "报销审批", step(1, "财务审核"));
        when(workflowStepGrantDao.inDomain(DOMAIN)).thenReturn(List.of(
                new WorkflowStepGrantDao.Entry(grant("wf-1", 1, "r-analyst", new GrantScope(GrantScope.Kind.all, null, null)), true)));
        when(workflowDao.queryActiveById("wf-1", DOMAIN)).thenReturn(wf);

        // 1. Regular role: all 5 categories + counts + category filter + clickable role/policy references.
        JSONObject roleCounts = rolePanelSvc.effectiveAccessCounts(DOMAIN, "r-analyst", COPY);
        JSONObject outputs = roleCounts.getJSONObject("outputs");
        assertEquals(1L, outputs.getLongValue("entryCount"));
        assertEquals(1L, outputs.getLongValue("systemInterfaceCount"));
        assertEquals(2L, outputs.getLongValue("objectCount"));
        assertEquals(1L, outputs.getLongValue("businessDataCount"));
        assertEquals(1L, outputs.getLongValue("workflowStepCount"));
        assertEquals(6L, outputs.getLongValue("totalCount"));

        JSONArray entryRows = rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", "entry", null, COPY);
        assertEquals(1, entryRows.size());
        JSONObject entryFields = entryRows.getJSONObject(0).getJSONObject("fields");
        assertEquals(COPY.get("effectiveAccess.category.entry"), entryFields.getString("category"));
        assertEquals("Home /home", entryFields.getString("object"));
        assertEquals("Sales App", entryFields.getString("scope"));
        JSONArray entrySources = entryFields.getJSONArray("sources");
        assertEquals(2, entrySources.size());
        assertEquals("platform:Role", entrySources.getJSONObject(0).getString("className"));
        assertEquals("r-analyst", entrySources.getJSONObject(0).getString("primaryKey"));
        assertEquals("platform:PermissionPolicy", entrySources.getJSONObject(1).getString("className"));
        assertEquals("p-obj", entrySources.getJSONObject(1).getString("primaryKey"));

        JSONObject catalog = JSONObject.of("panels", List.of(Map.of("id", "panel-1", "label", "Named Orders Panel")));
        doReturn("Named Orders Panel").when(objectForm).objectName(
                eq(VIEWER), eq(AuthorizationTypes.Kind.PANEL), eq("panel-1"), eq(catalog), any());
        JSONArray unfiltered = rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", null, catalog, COPY);
        assertTrue(unfiltered.stream().anyMatch(row -> ((JSONObject) row).getString("label").contains("Named Orders Panel")));
        assertEquals(unfiltered, rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", "", catalog, COPY));
        assertEquals(rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", null, null, COPY),
                rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", " ", catalog, COPY));

        JSONArray interfaceRows = rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", "systemInterface", null, COPY);
        assertEquals(1, interfaceRows.size());
        assertEquals(COPY.get("policy.op." + AuthorizationPolicies.READ),
                interfaceRows.getJSONObject(0).getJSONObject("fields").getString("object"));
        assertEquals(COPY.get("policy.access.read"),
                interfaceRows.getJSONObject(0).getJSONObject("fields").getString("permission"));

        JSONArray businessRows = rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", "businessData", null, COPY);
        assertEquals(1, businessRows.size());
        assertEquals("订单", businessRows.getJSONObject(0).getJSONObject("fields").getString("object"));

        JSONArray stepRows = rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", "workflowStep", null, COPY);
        assertEquals(1, stepRows.size());
        assertEquals("报销审批", stepRows.getJSONObject(0).getJSONObject("fields").getString("object"));
        assertEquals("1. 财务审核", stepRows.getJSONObject(0).getJSONObject("fields").getString("permission"));

        assertThrows(GovernancePanelRefusal.class,
                () -> rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", "bogus", null, COPY));

        // 2. Reserved domain_member role can also view its permission summary.
        JSONObject reservedCounts = rolePanelSvc.effectiveAccessCounts(DOMAIN, "r-member", COPY);
        assertEquals(1L, reservedCounts.getJSONObject("outputs").getLongValue("entryCount"));
        JSONArray reservedEntries = rolePanelSvc.effectiveAccess(VIEWER, "r-member", "entry", null, COPY);
        assertEquals(1, reservedEntries.size());
        assertEquals("Workspace /workspace", reservedEntries.getJSONObject(0).getJSONObject("fields").getString("object"));

        // 3. Admin role holds every management operation directly from the role (no policy ref).
        JSONObject adminCounts = rolePanelSvc.effectiveAccessCounts(DOMAIN, "r-admin", COPY);
        assertEquals(2L, adminCounts.getJSONObject("outputs").getLongValue("systemInterfaceCount"));
        JSONArray adminGroups = rolePanelSvc.effectiveAccess(VIEWER, "r-admin", "systemInterface", null, COPY);
        assertEquals(2, adminGroups.size());
        assertEquals(COPY.get("policy.op." + AuthorizationPolicies.CHANGE),
                adminGroups.getJSONObject(0).getJSONObject("fields").getString("object"));
        assertEquals(COPY.get("policy.access.change"),
                adminGroups.getJSONObject(0).getJSONObject("fields").getString("permission"));
        assertEquals(1, adminGroups.getJSONObject(0).getJSONObject("fields").getJSONArray("sources").size());
        assertEquals("r-admin", adminGroups.getJSONObject(0).getJSONObject("fields").getJSONArray("sources").getJSONObject(0).getString("primaryKey"));

        // 4. Member delegates to the exact same owner, combining regular + reserved roles.
        SysUser alice = user("u-alice", "alice", "Alice");
        when(membershipDao.queryList(any())).thenReturn(List.of(membership("u-alice")));
        when(userDao.getById("u-alice")).thenReturn(alice);
        when(roleSvc.getUserRoles(Set.of("u-alice"), DOMAIN)).thenReturn(Map.of("u-alice", List.of(regularRole)));
        when(userSvc.getPermissionAttributes(Set.of("u-alice"), DOMAIN)).thenReturn(Map.of());
        when(roleDao.getByIds(any())).thenReturn(List.of(regularRole, reservedRole));
        var memberDataPerm = new io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission();
        memberDataPerm.setFullData(true);
        var effectiveView = new io.ontomato.dataengine.service.sys.bean.EffectivePermissionView(
                List.of(regularRole), List.of(), List.of(regularRole),
                memberDataPerm, new io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission(),
                memberDataPerm, List.of(), Map.of(), Map.of(), Map.of());
        when(userPermissionSvc.getEffectivePermissionView("u-alice", DOMAIN)).thenReturn(effectiveView);
        when(authorizationPolicies.subjectAttribution(DOMAIN, "u-alice")).thenReturn(
                new AuthorizationTypes.SubjectAttribution(false, List.of(
                        new AuthorizationTypes.PolicyAttribution("p-obj", List.of("r-analyst"), Set.of(), List.of(entryGrant, panelGrant)),
                        new AuthorizationTypes.PolicyAttribution("p-member-default", List.of("r-member"), Set.of(), List.of(memberEntryGrant)))));

        when(objectPermissionService.openableMemberEntries(DOMAIN, "u-alice"))
                .thenReturn(Set.of("app/home", "app/workspace"));
        JSONObject memberCounts = userPanelSvc.effectiveAccessCounts(DOMAIN, "u-alice", COPY);
        assertEquals(2L, memberCounts.getJSONObject("outputs").getLongValue("entryCount"));
        assertEquals(1L, memberCounts.getJSONObject("outputs").getLongValue("objectCount"));
        assertEquals(1L, memberCounts.getJSONObject("outputs").getLongValue("businessDataCount"));
        assertEquals(1L, memberCounts.getJSONObject("outputs").getLongValue("workflowStepCount"));
        assertEquals(5L, memberCounts.getJSONObject("outputs").getLongValue("totalCount"));

        JSONArray memberEntries = userPanelSvc.effectiveAccess(VIEWER, "u-alice", "entry", null, COPY);
        assertEquals(2, memberEntries.size());
        // Reserved domain-member policy source renders as localized domain-wide label.
        JSONArray memberObjects = userPanelSvc.effectiveAccess(VIEWER, "u-alice", "object",
                JSONObject.of("panels", List.of(
                        Map.of("id", "panel-authored", "label", "My Panel", "ownerId", "u-alice"),
                        Map.of("id", "builtin-product-panel", "label", "Builtin Panel"))),
                COPY);
        assertTrue(memberObjects.stream().anyMatch(row -> {
            var fields = ((JSONObject) row).getJSONObject("fields");
            return fields.getString("object").contains("My Panel")
                    && fields.getJSONArray("sources").contains(COPY.get("objectPerm.author"));
        }));
        assertFalse(memberObjects.stream().anyMatch(row ->
                ((JSONObject) row).getJSONObject("fields").getString("object").contains("Builtin Panel")));

        // 5. Legacy TRIGGER/VIEW rows are ignored in role & member counts/rows, and member effective access
        //    drops org-scoped ACTION/EXECUTE when the member has no applicable organization roots.
        var legacyTriggerView = new AuthorizationTypes.ObjectGrant(
                "p-obj", new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.TRIGGER, "tr-legacy"),
                AuthorizationTypes.Verb.VIEW, null);
        var orgActionGrant = new AuthorizationTypes.ObjectGrant(
                "p-obj", new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.ACTION, "act-org"),
                AuthorizationTypes.Verb.EXECUTE,
                new io.ontomato.dataengine.bean.workflow.GrantScope(
                        io.ontomato.dataengine.bean.workflow.GrantScope.Kind.self_organization, "Order", "dept"));
        when(authorizationPolicies.subjectAttribution(DOMAIN, "u-alice")).thenReturn(
                new AuthorizationTypes.SubjectAttribution(false, List.of(
                        new AuthorizationTypes.PolicyAttribution("p-obj", List.of("r-analyst"), Set.of(),
                                List.of(entryGrant, panelGrant, legacyTriggerView, orgActionGrant)),
                        new AuthorizationTypes.PolicyAttribution("p-member-default", List.of("r-member"), Set.of(),
                                List.of(memberEntryGrant)))));
        when(objectPermissionService.resolveMemberSubject(DOMAIN, "u-alice")).thenReturn(
                new SubjectContext(
                        new VerifiedIdentity(DOMAIN, "u-alice", CredentialLimit.UNRESTRICTED),
                        new AuthorizationTypes.RoleResolution(
                                Set.of("r-analyst"), Set.of("r-analyst"), List.of(), Set.of(), Map.of(), false),
                        Map.of(), Set.of(), Set.of()));
        when(objectPermissionService.isActionScopeApplicable(any(), any(), any(), eq(orgActionGrant.scope()))).thenReturn(false);

        JSONObject memberCountsAfter = userPanelSvc.effectiveAccessCounts(DOMAIN, "u-alice", COPY);
        assertEquals(1L, memberCountsAfter.getJSONObject("outputs").getLongValue("objectCount"));
        JSONArray memberObjectsAfter = userPanelSvc.effectiveAccess(VIEWER, "u-alice", "object", null, COPY);
        assertEquals(1, memberObjectsAfter.size());

        // 6. Authored/coauthored application entries appear in member effective entry access and effectivePermissions
        //    with Author source, while never leaking into role-level summaries.
        when(objectPermissionService.openableMemberEntries(DOMAIN, "u-alice"))
                .thenReturn(Set.of("app/home", "app/workspace", "app-mine/main"));
        when(objectPermissionService.authoredJavaEntries(DOMAIN, "u-alice")).thenReturn(List.of("app-mine/main"));
        when(authorizationPolicies.subjectPolicyGrants(DOMAIN, "u-alice")).thenReturn(
                new AuthorizationPolicies.SubjectPolicyGrants(List.of(), List.of(entryGrant, memberEntryGrant), false));
        JSONObject authoredCounts = userPanelSvc.effectiveAccessCounts(DOMAIN, "u-alice", COPY);
        assertEquals(3L, authoredCounts.getJSONObject("outputs").getLongValue("entryCount"));
        JSONArray authoredEntries = userPanelSvc.effectiveAccess(VIEWER, "u-alice", "entry", null, COPY);
        assertEquals(3, authoredEntries.size());
        assertTrue(authoredEntries.stream().anyMatch(row -> {
            var fields = ((JSONObject) row).getJSONObject("fields");
            return fields.getString("object").contains("app-mine/main")
                    && fields.getJSONArray("sources").contains(COPY.get("objectPerm.author"));
        }));
        JSONObject authoredSummary = userPanelSvc.effectivePermissions(DOMAIN, "u-alice", COPY);
        assertEquals(3, authoredSummary.getJSONObject("fields").getIntValue("entryPermissionCount"));
        assertTrue(authoredSummary.getJSONObject("fields").getList("entryPermissions", String.class)
                .contains("app-mine/main"));
    }

    @Test
    void objectCountsUseTheSameConcreteExpansionAsRows() {
        var wildcard = new AuthorizationTypes.ObjectGrant("p-obj",
                new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.PANEL, "*"),
                AuthorizationTypes.Verb.USE, null);
        var expanded = List.of("new-panel", "builtin-product-frame").stream()
                .map(id -> new JdbcAuthorizationStore.EffectiveObjectGrant(
                        new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.PANEL, id),
                        AuthorizationTypes.Verb.USE, wildcard)).toList();
        when(authorizationStore.policies(DOMAIN, Set.of("r-analyst"))).thenReturn(List.of(
                new AuthorizationTypes.PolicyRef("r-analyst", "p-obj", AuthorizationTypes.PolicyKind.OBJECT)));
        when(authorizationStore.effectivePolicyObjectGrants(DOMAIN, "p-obj")).thenReturn(List.of(wildcard));
        when(authorizationStore.expandObjectGrants(DOMAIN, null, List.of(wildcard))).thenReturn(expanded);
        when(postDao.getByIds(any())).thenReturn(List.of(policy("p-obj", "Panels", PolicyTypes.OBJECT)));
        var rows = rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", "object", null, COPY);
        assertEquals(Set.of("object:PANEL:new-panel", "object:PANEL:builtin-product-frame"),
                rows.stream().map(row -> ((JSONObject) row).getString("primaryKey")).collect(java.util.stream.Collectors.toSet()));
        var counts = rolePanelSvc.effectiveAccessCounts(DOMAIN, "r-analyst", COPY).getJSONObject("outputs");
        assertEquals(rows.size(), counts.getLongValue("objectCount"));
        assertEquals(1, counts.getLongValue("wildcardObjectGrantCount"));
        assertEquals("*", rows.getJSONObject(0).getJSONObject("fields").getJSONObject("wildcardSources").getJSONArray("value")
                .getJSONObject(0).getString("targetKey"));
    }

    @Test
    void marketPanelAuthorHasUseInBothEffectiveRowsAndCounts() {
        String member = "u-alice";
        when(userDao.getById(member)).thenReturn(user(member, "alice", "Alice"));
        when(membershipDao.queryList(any())).thenReturn(List.of(membership(member)));
        var dataPermission = new UserDataPermission();
        when(userPermissionSvc.getEffectivePermissionView(member, DOMAIN)).thenReturn(new EffectivePermissionView(
                List.of(), List.of(), List.of(), dataPermission, dataPermission, dataPermission,
                List.of(), Map.of(), Map.of(), Map.of()));
        when(authorizationPolicies.subjectAttribution(DOMAIN, member))
                .thenReturn(new AuthorizationTypes.SubjectAttribution(false, List.of()));
        var target = new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.PANEL, "installed-panel");
        when(authorizationStore.storedOwnerFacts(target)).thenReturn(
                new AuthorizationTypes.OwnerFacts(member, AuthorizationTypes.DefinitionState.PUBLISHED));
        when(authorizationStore.deniesRequestedVerb(target, AuthorizationTypes.Verb.EDIT)).thenReturn(true);
        var catalog = JSONObject.of("panels", List.of(Map.of("id", target.id(), "label", "Installed", "ownerId", member)));
        var rows = userPanelSvc.effectiveAccess(VIEWER, member, "object", catalog, COPY);
        assertEquals(1, rows.size());
        assertEquals(COPY.get("policy.verb.use"), rows.getJSONObject(0).getJSONObject("fields").getString("permission"));
        var counts = userPanelSvc.effectiveAccessCounts(DOMAIN, member, catalog, COPY).getJSONObject("outputs");
        assertEquals(rows.size(), counts.getLongValue("objectCount"));
    }

    @Test
    void exactAndWildcardMemberEntriesBothUseOpenability() {
        when(objectPermissionService.openableMemberEntries(DOMAIN, "u-alice")).thenReturn(Set.of("app/open"));
        for (String key : List.of("app/panel-blocked", "*", "app/*")) {
            var grant = new AuthorizationTypes.ObjectGrant("p-obj",
                    new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.ENTRY, key),
                    AuthorizationTypes.Verb.ENTER, null);
            assertEquals(List.of("app/open"), rolePanelSvc.effectiveEntryIds(DOMAIN, "u-alice", List.of(grant)));
        }
    }

    @Test
    void fullDataPolicySummaryAndEffectiveAttributionMatchOwnerFacts() {
        SysRole analystRole = role("r-analyst", "Analyst", 0);
        SysPost fullDataPolicy = policy("p-full", "All Data Permissions", PolicyTypes.BUSINESS_DATA);
        fullDataPolicy.setFullData(1);
        SysPost regularDataPolicy = policy("p-regular", "Orders Read", PolicyTypes.BUSINESS_DATA);
        regularDataPolicy.setFullData(0);

        when(roleDao.getById("r-analyst")).thenReturn(analystRole);
        when(roleSvc.getRolePosts("r-analyst", DOMAIN)).thenReturn(List.of(
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-full").postType(PolicyTypes.BUSINESS_DATA).build(),
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-regular").postType(PolicyTypes.BUSINESS_DATA).build()));
        when(postDao.getByIds(any())).thenReturn(List.of(fullDataPolicy, regularDataPolicy));
        when(postDao.queryList(any())).thenReturn(List.of(fullDataPolicy, regularDataPolicy));
        when(rolePostDao.queryList(any())).thenReturn(List.of(
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-full").build(),
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-regular").build()));
        when(dataPermissionDao.queryList(any())).thenReturn(List.of(dataRule("p-regular")));
        when(authorizationStore.countManagementOperationsByPolicy(eq(DOMAIN), any())).thenReturn(Map.of());

        JSONArray assigned = rolePanelSvc.policies(DOMAIN, "r-analyst", COPY);
        assertEquals(2, assigned.size());
        assertEquals(COPY.get("policy.fullData.summary"),
                assigned.getJSONObject(0).getJSONObject("fields").getString("grantSummary"));
        assertEquals(COPY.format("role.policySummary.data", Map.of("count", 1L)),
                assigned.getJSONObject(1).getJSONObject("fields").getString("grantSummary"));

        // Effective business data summary attributes full data only to fullData=1 policies.
        JSONArray effectiveData = rolePanelSvc.effectiveAccess(VIEWER, "r-analyst", "businessData", null, COPY);
        assertEquals(1, effectiveData.size());
        JSONObject rowFields = effectiveData.getJSONObject(0).getJSONObject("fields");
        assertEquals(COPY.get("user.effective.allClasses"), rowFields.getString("object"));
        assertEquals(COPY.get("user.effective.allRows"), rowFields.getString("permission"));
        assertEquals(COPY.get("user.effective.allColumns"), rowFields.getString("scope"));
        JSONArray sources = rowFields.getJSONArray("sources");
        assertEquals(2, sources.size());
        assertEquals("r-analyst", sources.getJSONObject(0).getString("primaryKey"));
        assertEquals("Analyst", sources.getJSONObject(0).getString("label"));
        assertEquals("p-full", sources.getJSONObject(1).getString("primaryKey"));
        assertEquals("→ All Data Permissions", sources.getJSONObject(1).getString("label"));

        // Policy candidates include the full-data summary in both grantSummary and picker subtitle.
        when(roleSvc.getRolePosts("r-analyst", DOMAIN)).thenReturn(List.of());
        JSONArray candidates = rolePanelSvc.policyCandidates(DOMAIN, "r-analyst", COPY);
        JSONObject fullCandidate = candidates.stream()
                .map(JSONObject.class::cast)
                .filter(item -> "p-full".equals(item.getString("primaryKey")))
                .findFirst()
                .orElseThrow();
        assertEquals(COPY.get("policy.fullData.summary"),
                fullCandidate.getJSONObject("fields").getString("grantSummary"));
        assertEquals(COPY.get("policy.type.businessData") + " · " + COPY.get("policy.fullData.summary"),
                fullCandidate.getString("subtitle"));

        // Contribution policies and role form /postIds options also expose the full-data summary.
        when(roleSvc.getRolePosts("r-analyst", DOMAIN)).thenReturn(List.of(
                SysRolePostRlt.builder().roleId("r-analyst").postId("p-full").postType(PolicyTypes.BUSINESS_DATA).build()));
        JSONArray contributions = rolePanelSvc.contributionPolicies(DOMAIN, "r-analyst", COPY);
        assertEquals(1, contributions.size());
        assertEquals(COPY.get("policy.fullData.summary"),
                contributions.getJSONObject(0).getJSONObject("fields").getString("grantSummary"));

        JSONObject roleForm = rolePanelSvc.form(DOMAIN, "r-analyst", null, COPY);
        JSONArray policyOpts = fieldByPath(roleForm.getJSONArray("fields"), "/postIds")
                .getJSONObject("control").getJSONArray("options");
        JSONObject fullOpt = policyOpts.stream()
                .map(JSONObject.class::cast)
                .filter(opt -> "p-full".equals(opt.getString("value")))
                .findFirst()
                .orElseThrow();
        assertEquals(COPY.get("policy.type.businessData") + " · " + COPY.get("policy.fullData.summary"),
                fullOpt.getString("description"));
    }

    private static JSONObject fieldByPath(JSONArray fields, String path) {
        return fields.stream().map(JSONObject.class::cast)
                .filter(f -> path.equals(f.getString("path")))
                .findFirst()
                .orElseThrow(() -> new AssertionError("Missing field " + path));
    }
}
