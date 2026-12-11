package io.ontomato.dataengine.config;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.controller.AuditLogController;
import io.ontomato.dataengine.controller.BusinessConfigController;
import io.ontomato.dataengine.controller.MaintenanceController;
import io.ontomato.dataengine.controller.ModelSettingsController;
import io.ontomato.dataengine.controller.ObserveLogController;
import io.ontomato.dataengine.controller.PrincipalDirectoryController;
import io.ontomato.dataengine.controller.WorkflowController;
import io.ontomato.dataengine.controller.GovernanceDirectoryController;
import io.ontomato.dataengine.controller.sys.GovernancePanelController;
import io.ontomato.dataengine.controller.sys.PolicyConfigurationController;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.SessionRegistryDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.logging.ServiceLogStore;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.service.ActionTrialService;
import io.ontomato.dataengine.service.AuditLogService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantQuery;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.MaintenanceService;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.sys.impl.MemberWorkflowGrantSink;
import io.ontomato.dataengine.service.sys.impl.MemberPlatformAccessQuery;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.sys.impl.ParameterizedRowPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.PostPermissionSvcImpl;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient;
import io.ontomato.dataengine.service.agent.RetrieverAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Decision;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.impl.WorkflowMetricGenerator;
import io.ontomato.dataengine.service.impl.WorkflowServiceImpl;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.panel.RoleGovernancePanelSvc;
import io.ontomato.dataengine.service.vector.VectorRebuildService;
import io.ontomato.dataengine.service.vector.VectorRebuildStatus;
import io.ontomato.dataengine.util.SpringBeanUtil;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.test.web.servlet.setup.StandaloneMockMvcBuilder;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.handler.MappedInterceptor;
import org.springframework.transaction.support.TransactionOperations;
import org.springframework.web.server.ResponseStatusException;

/** Exercises the actual MVC handlers and authorization dispatch with synthetic policy facts. */
class ManagementRequestAccessTest {

    private final BusinessConfigService businessConfigService = mock(BusinessConfigService.class);
    private final VectorRebuildService vectorRebuildService = mock(VectorRebuildService.class);
    private final RetrieverAccess retrieverAccess = mock(RetrieverAccess.class);
    private final AgentRuntimeClient modelsRuntime = mock(AgentRuntimeClient.class);
    private final io.ontomato.dataengine.service.agent.OntologyAgentModelSettings agentModels = mock(io.ontomato.dataengine.service.agent.OntologyAgentModelSettings.class);
    private final ActionTrialService actionTrials = mock(ActionTrialService.class);
    private final AuditLogService audits = mock(AuditLogService.class);
    private final MaintenanceService maintenance = mock(MaintenanceService.class);
    private final ServiceLogStore logs = mock(ServiceLogStore.class);
    private final WorkflowDao workflows = mock(WorkflowDao.class);
    private final SysPostDao policyRows = mock(SysPostDao.class);
    private final SysDataPermissionDao dataRules = mock(SysDataPermissionDao.class);
    private final MemberWorkflowGrantSink workflowGrants = mock(MemberWorkflowGrantSink.class);
    private final MemberCapabilityGrantQuery workflowGrantQuery = mock(MemberCapabilityGrantQuery.class);
    private final MemberPlatformAccessQuery platformAccess = mock(MemberPlatformAccessQuery.class);
    private final MemberPrincipalDirectory principalDirectory = mock(MemberPrincipalDirectory.class);
    private final RoleGovernancePanelSvc rolePanel = mock(RoleGovernancePanelSvc.class);
    private Map<String, ManagementOperations.Access> granted = Map.of();
    private List<ObjectGrant> objectGrants = List.of();
    private boolean administrator;
    private boolean expired;
    private String testSessionToken;
    private ManagementRequestAccess management;
    private AuthorizationService authorization;
    private UserDetail current;
    private MockMvc mvc;
    private final io.ontomato.dataengine.service.ActionService actionService = mock(io.ontomato.dataengine.service.ActionService.class);

    /** Exposes what BaseConfiguration registered. */
    static class CapturingRegistry extends InterceptorRegistry {
        List<Object> registered() {
            return getInterceptors();
        }
    }

    @BeforeEach
    void setUp() {
        // HTTP checks consume the cached user; no direct-query permission bean is installed.
        SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
        when(identity.getCurrentUser()).thenAnswer(invocation -> current);
        when(identity.workbenchSubjectId(any())).thenAnswer(invocation ->
                invocation.<io.ontomato.dataengine.core.bean.User>getArgument(0).getId());
        when(identity.getCurrentCredentialExpiresAt()).thenAnswer(invocation -> {
            if (expired) throw new ResponseStatusException(org.springframework.http.HttpStatus.UNAUTHORIZED);
            return null;
        });
        var operations = new ManagementOperations(List.of(new BusinessConfigController.Operations(),
                new ModelSettingsController.Operations(), new AuditLogController.Operations(),
                new MaintenanceController.Operations(), new ObserveLogController.Operations(),
                new WorkflowController.Operations(), new io.ontomato.dataengine.service.authorization.ObjectSave(),
                () -> List.of(
                        new ManagementOperations.Operation(AuthorizationPolicies.READ, "Read policies", ManagementOperations.Access.READ),
                        new ManagementOperations.Operation(AuthorizationPolicies.CHANGE, "Change policies", ManagementOperations.Access.CHANGE)),
                () -> List.of(new ManagementOperations.Operation(GovernanceDirectoryController.ROLES_READ,
                        "Read roles", ManagementOperations.Access.READ)),
                () -> List.of(
                        new ManagementOperations.Operation("members.save", "Edit members", ManagementOperations.Access.CHANGE),
                        new ManagementOperations.Operation("members.add", "Add members", ManagementOperations.Access.CHANGE),
                        new ManagementOperations.Operation("members.api-keys.issue-batch", "Issue API keys in bulk",
                                ManagementOperations.Access.CHANGE, "member-api-keys"))));
        var subjects = mock(AuthorizationSubjects.class);
        when(subjects.resolveRoles(anyString(), anyString())).thenAnswer(invocation -> new RoleResolution(
                Set.of("role"), Set.of("role"), List.of(), Set.of(), Map.of(), administrator));
        var policies = mock(JdbcAuthorizationStore.class);
        when(policies.policies("d1", Set.of("role"))).thenReturn(List.of(
                new PolicyRef("role", "policy", PolicyKind.MANAGEMENT),
                new PolicyRef("role", "objects", PolicyKind.OBJECT)));
        when(policies.managementOperations("d1", Set.of("policy"))).thenAnswer(invocation ->
                operations.list().stream().filter(op -> {
                    var tier = granted.get(op.group());
                    return tier == op.access() || tier == ManagementOperations.Access.CHANGE;
                }).map(ManagementOperations.Operation::id).collect(java.util.stream.Collectors.toSet()));
        when(policies.objectGrants(any(), any(), eq(Set.of("objects")))).thenAnswer(invocation -> objectGrants.stream()
                .filter(grant -> grant.target().equals(invocation.getArgument(0)) && grant.verb() == invocation.getArgument(1))
                .toList());
        authorization = new AuthorizationService(subjects, policies, operations,
                mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));
        management = new ManagementRequestAccess(identity, authorization, operations);
        GenericApplicationContext context = new GenericApplicationContext();
        context.registerBean(SaTokenIdentityService.class, () -> identity);
        context.registerBean(ManagementRequestAccess.class, () -> management);
        context.refresh();
        new SpringBeanUtil().setApplicationContext(context);

        when(businessConfigService.get("d1")).thenAnswer(invocation -> storedConfig());

        BusinessConfigController controller = new BusinessConfigController();
        ReflectionTestUtils.setField(controller, "management", management);
        var auditController = new AuditLogController();
        ReflectionTestUtils.setField(auditController, "management", management);
        ReflectionTestUtils.setField(auditController, "auditLogService", audits);
        var maintenanceController = new MaintenanceController();
        ReflectionTestUtils.setField(maintenanceController, "management", management);
        ReflectionTestUtils.setField(maintenanceController, "maintenanceService", maintenance);
        var logController = new ObserveLogController(logs, mock(SessionRegistryDao.class));
        ReflectionTestUtils.setField(logController, "management", management);
        ReflectionTestUtils.setField(controller, "sandboxPermissions", mock(io.ontomato.dataengine.service.SandboxPermissionService.class));
        ReflectionTestUtils.setField(controller, "businessConfigService", businessConfigService);
        ReflectionTestUtils.setField(controller, "langService", mock(LangService.class));
        ReflectionTestUtils.setField(controller, "vectorRebuildService", vectorRebuildService);
        // No adapter installed: reaching the controller answers 200 with success false.
        ReflectionTestUtils.setField(controller, "dataAdapterRegistry",
                new DataAdapterRegistry(List.of(), new DataRagConfig(), new io.ontomato.dataengine.core.db.jdbc.JdbcProps()));

        SSOProps props = new SSOProps();
        BaseConfiguration configuration = new BaseConfiguration();
        configuration.setSSOProps(props);
        CapturingRegistry registry = new CapturingRegistry();
        configuration.addInterceptors(registry);
        new ManagementEndpointConfig(context.getBeanProvider(ManagementRequestAccess.class)).addInterceptors(registry);

        var access = new io.ontomato.dataengine.service.agent.OntologyAgentAccess(null, identity, null, null);
        var modelController = new ModelSettingsController(modelsRuntime, access, agentModels, retrieverAccess, management);
        ReflectionTestUtils.setField(modelController, "vectors", vectorRebuildService);
        var actionController = new io.ontomato.dataengine.controller.ActionController(new io.ontomato.dataengine.service.agent.AgentExecutionScope(org.mockito.Mockito.mock(io.ontomato.dataengine.service.agent.OntologyAgentAccess.class)));
        ReflectionTestUtils.setField(actionController, "actionService", actionService);
        ReflectionTestUtils.setField(actionController, "actionTrials", actionTrials);
        var sandboxPermissions = mock(io.ontomato.dataengine.service.SandboxPermissionService.class);
        when(sandboxPermissions.read("d1")).thenReturn(com.alibaba.fastjson2.JSONObject.of("status", "unchecked"));
        ReflectionTestUtils.setField(actionController, "sandboxPermissions", sandboxPermissions);
        ReflectionTestUtils.setField(actionController, "identityService", identity);
        ReflectionTestUtils.setField(actionController, "businessConfigService", businessConfigService);
        // No Case signing key means no signed assertion: the ordinary member path this test covers.
        ReflectionTestUtils.setField(actionController, "caseExecutionGuard",
                new io.ontomato.dataengine.security.CaseExecutionGuard(""));
        var metrics = mock(WorkflowMetricGenerator.class);
        when(metrics.generate(any())).thenReturn(new WorkflowMetricGenerator.Generated(List.of(), List.of()));
        var workflowService = new WorkflowServiceImpl(workflows, mock(ActionDao.class), workflowGrants,
                mock(AdminService.class), metrics, TransactionOperations.withoutTransaction(),
                new CapabilityDefinitions(authorization, identity),
                mock(io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory.class),
                mock(io.ontomato.dataengine.service.identity.AgentExecutionIdentity.class),
                mock(io.ontomato.dataengine.service.identity.UserCredentials.class));
        var workflowController = new WorkflowController();
        ReflectionTestUtils.setField(workflowController, "platformAccess", platformAccess);
        ReflectionTestUtils.setField(workflowController, "workflowService", workflowService);
        ReflectionTestUtils.setField(workflowController, "workflowDao", workflows);
        ReflectionTestUtils.setField(workflowController, "grants", workflowGrantQuery);
        ReflectionTestUtils.setField(workflowController, "authorizationStore", policies);
        ReflectionTestUtils.setField(workflowController, "management", management);
        var policyConfiguration = new PolicyConfigurationController(
                new AuthorizationPolicies(policies, operations, authorization, mock(ActionDao.class), mock(AdminService.class), null, null, null),
                authorization, identity, new PostPermissionSvcImpl(policyRows, dataRules, mock(ParameterizedRowPermissionSvc.class)));
        var directoryController = new PrincipalDirectoryController(identity, principalDirectory);
        var governanceController = new GovernancePanelController(null, rolePanel, null, null, null, null);
        StandaloneMockMvcBuilder builder = MockMvcBuilders
                .standaloneSetup(controller, modelController, actionController, auditController, maintenanceController, logController,
                        workflowController, policyConfiguration, directoryController, governanceController)
                .setControllerAdvice(new AuthExceptionHandler(), new BaseControllerAdvice());
        cn.dev33.satoken.SaManager.setConfig(new cn.dev33.satoken.config.SaTokenConfig()
                .setTokenName("tk").setIsPrint(false).setDataRefreshPeriod(-1));
        cn.dev33.satoken.SaManager.setSaTokenDao(new cn.dev33.satoken.dao.SaTokenDaoDefaultImpl());
        cn.dev33.satoken.SaManager.setSaTokenContext(new cn.dev33.satoken.spring.SaTokenContextForSpringInJakartaServlet());
        cn.dev33.satoken.stp.StpUtil.setStpLogic(new cn.dev33.satoken.stp.StpLogic("login"));
        cn.dev33.satoken.SaManager.setStpInterface(new cn.dev33.satoken.stp.StpInterface() {
            public List<String> getPermissionList(Object loginId, String loginType) {
                return List.of();
            }
            public List<String> getRoleList(Object loginId, String loginType) { return List.of(); }
        });
        var request = new org.springframework.mock.web.MockHttpServletRequest();
        var response = new org.springframework.mock.web.MockHttpServletResponse();
        org.springframework.web.context.request.RequestContextHolder.setRequestAttributes(
                new org.springframework.web.context.request.ServletRequestAttributes(request, response));
        try {
            cn.dev33.satoken.stp.StpUtil.login("u1");
            testSessionToken = cn.dev33.satoken.stp.StpUtil.getTokenValue();
        } finally {
            org.springframework.web.context.request.RequestContextHolder.resetRequestAttributes();
        }
        builder.defaultRequest(get("/").header("tk", testSessionToken));
        for (Object interceptor : registry.registered()) {
            if (interceptor instanceof MappedInterceptor mapped) {
                builder.addInterceptors(new HandlerInterceptor() {
                    @Override
                    public boolean preHandle(jakarta.servlet.http.HttpServletRequest req,
                            jakarta.servlet.http.HttpServletResponse res, Object handler) throws Exception {
                        return !mapped.matches(req) || mapped.preHandle(req, res, handler);
                    }
                });
            } else {
                builder.addInterceptors((HandlerInterceptor) interceptor);
            }
        }
        mvc = builder.build();
    }

    private static BusinessConfig storedConfig() {
        BusinessConfig config = new BusinessConfig();
        return config;
    }

    private static UserDetail user(String domainId, String... menus) {
        UserDetail user = new UserDetail();
        user.setId("u1");
        user.setEnable(true);
        user.setDomainId(domainId);
        user.setRoles(List.of());
        return user;
    }

    private String body(MockHttpServletRequestBuilder request, int expectedStatus) throws Exception {
        return mvc.perform(request).andExpect(status().is(expectedStatus)).andReturn().getResponse()
                .getContentAsString();
    }

    private static MockHttpServletRequestBuilder withJson(MockHttpServletRequestBuilder request, String json) {
        return request.contentType(MediaType.APPLICATION_JSON).content(json);
    }

    @Test
    void memberManagementRefusalMatchesLocalizedAvailabilityAndApiKeyGroupIsIndependent() throws Exception {
        current = user("d1");
        granted = Map.of("members", ManagementOperations.Access.READ);
        var subject = authorization.resolveSubject(new VerifiedIdentity("d1", "u1", CredentialLimit.UNRESTRICTED));
        Map<String, Decision> decisions;
        LocaleContextHolder.setLocale(Locale.SIMPLIFIED_CHINESE);
        try {
            decisions = authorization.decideManagement(subject, List.of("members.save", "members.add", "members.api-keys.issue-batch"));
        } finally {
            LocaleContextHolder.resetLocaleContext();
        }
        var denied = new Decision(false, "MANAGEMENT_FORBIDDEN", "你没有执行此管理操作的权限。");
        assertEquals(denied, decisions.get("members.save"));
        assertEquals(denied, decisions.get("members.add"));
        assertFalse(decisions.get("members.api-keys.issue-batch").allowed());

        try (var ignored = io.ontomato.dataengine.logging.ServiceLogContext.open(Map.of("correlationId", "corr-mgmt-403"))) {
            mvc.perform(withJson(post("/panel/governance/users/add-member").header("Accept-Language", "zh-CN"), "{}"))
                    .andExpect(status().isForbidden())
                    .andExpect(jsonPath("$.code").value(decisions.get("members.add").code()))
                    .andExpect(jsonPath("$.message").value(decisions.get("members.add").reason()))
                    .andExpect(jsonPath("$.correlationId").value("corr-mgmt-403"))
                    .andExpect(jsonPath("$.success").doesNotExist())
                    .andExpect(jsonPath("$.error").doesNotExist());
        }

        granted = Map.of("members", ManagementOperations.Access.READ, "member-api-keys", ManagementOperations.Access.CHANGE);
        var withKeys = authorization.decideManagement(subject, List.of("members.api-keys.issue-batch", "members.save"));
        assertTrue(withKeys.get("members.api-keys.issue-batch").allowed());
        assertFalse(withKeys.get("members.save").allowed());
    }

    @Test
    void aDomainMemberCanSearchRoleCandidatesButCannotReadRoleDetails() throws Exception {
        current = user("d1");
        when(principalDirectory.searchRoles("d1", "review", 25))
                .thenReturn(List.of(new MemberPrincipalDirectory.PrincipalOption("r1", "Reviewer")));

        mvc.perform(withJson(post(PrincipalDirectoryController.PATH),
                        "{\"kind\":\"role\",\"keyword\":\"review\",\"limit\":25}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.options[0].id").value("r1"))
                .andExpect(jsonPath("$.options[0].name").value("Reviewer"))
                .andExpect(jsonPath("$.options[0].kind").value("role"));

        body(withJson(post("/panel/governance/roles/record"), "{\"id\":\"r1\"}"), 403);
        verifyNoInteractions(rolePanel);
    }

    @Test
    void businessDataEndpointsPreserveTheirManagementGateAndRejectObjectPolicies() throws Exception {
        current = user("d1");
        String path = "/platform/governance/policy-configuration/data";
        var object = new SysPost();
        object.setDomainId("d1");
        object.setPostType(PolicyTypes.OBJECT);
        when(policyRows.getById("objects")).thenReturn(object);
        var rule = new SysDataPermission();
        rule.setPostId("objects");
        when(dataRules.getById("wrong-type")).thenReturn(rule);
        body(withJson(post(path), "{\"policyId\":\"objects\"}"), 403);
        verifyNoInteractions(policyRows, dataRules);

        granted = Map.of("authorization", ManagementOperations.Access.CHANGE);
        body(withJson(post(path), "{\"policyId\":\"objects\"}"), 400);
        body(withJson(post(path + "/save"), """
                {"postId":"objects","className":"Order","dataType":1,"permission":"*"}
                """), 400);
        body(withJson(post(path + "/delete"), "{\"id\":\"wrong-type\"}"), 400);
        verify(dataRules).getById("wrong-type");
        verifyNoMoreInteractions(dataRules);

        var data = new SysPost();
        data.setDomainId("d1");
        data.setPostType(PolicyTypes.BUSINESS_DATA);
        when(policyRows.getById("data")).thenReturn(data);
        body(withJson(post(path), "{\"policyId\":\"data\"}"), 200);
        verify(dataRules).queryList(any());

        // Management replace endpoint rejects duplicate group IDs and invalid groups with 400 at the HTTP boundary.
        body(withJson(post("/platform/governance/policy-configuration/management/replace"), """
                {"policyId":"policy","groups":[
                  {"groupId":"authorization","access":"READ"},
                  {"groupId":"authorization","access":"CHANGE"}]}
                """), 400);
        body(withJson(post("/platform/governance/policy-configuration/management/replace"), """
                {"policyId":"policy","groups":[{"groupId":"unknown-group","access":"READ"}]}
                """), 400);
    }

    @Test
    void actionExecutionReachesItsOwnerWithoutAnApiGrantAndPreservesPermissionRefusal() throws Exception {
        current = user("d1");
        var config = storedConfig(); config.setDslCookerTimeout(60000L);
        when(businessConfigService.get("d1")).thenReturn(config);
        var result = new io.ontomato.dataengine.bean.PythonExecuteResult();
        result.setResult("{\"completed\":true}");
        when(actionService.execute(eq("a"), any(), eq("en"), eq(current), any(), eq(1), any(), any(),
                eq(testSessionToken)))
                .thenReturn(result).thenThrow(new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.FORBIDDEN, "Action permission denied"));
        var request = post("/action/execute").header("Accept-Language", "en").param("id", "a").param("param", "{}");
        assertTrue(com.alibaba.fastjson2.JSON.parseObject(body(request, 200)).getBooleanValue("success"));
        var denied = com.alibaba.fastjson2.JSON.parseObject(body(request, 403));
        assertEquals(403, denied.getIntValue("code"));
        assertFalse(denied.getBooleanValue("success"));
        verify(actionService, times(2)).execute(eq("a"), any(), eq("en"), eq(current), any(), eq(1), any(), any(),
                eq(testSessionToken));
    }

    @Test
    void actionTrialReachesItsOwnerWithoutAGenericApiGrantAndPreservesTheRefusal() throws Exception {
        current = user("d1");
        var config = storedConfig();
        config.setDslCookerTimeout(60_000L);
        when(businessConfigService.get("d1")).thenReturn(config);
        when(actionTrials.trialSavedAction(eq("a"), eq(null), eq(null), eq("en"), eq(current), eq(null), eq(1),
                eq(testSessionToken)))
                .thenReturn(com.alibaba.fastjson2.JSONObject.of("trialId", "trial", "status", "PASSED"))
                .thenThrow(new OwnerRefusal("ACTION_TRIAL_FORBIDDEN", "Action execution permission is required"));

        var request = withJson(post("/action/trial").header("Accept-Language", "en"), """
                {"id":"a"}""");
        mvc.perform(request).andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data.trialId").value("trial"));
        mvc.perform(request).andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(false))
                .andExpect(jsonPath("$.code").value("ACTION_TRIAL_FORBIDDEN"));
        verify(actionTrials, times(2)).trialSavedAction(eq("a"), eq(null), eq(null), eq("en"), eq(current), eq(null),
                eq(1), eq(testSessionToken));
    }

    @Test
    void aDomainMemberCanReadActionSandboxCapabilityWithoutAnApiGrant() throws Exception {
        current = user("d1", "intelligence-engine");
        mvc.perform(get("/action/sandboxCapability"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data.status").value("unchecked"));
    }

    @Test
    void workflowSaveRequiresSaveAndExistingObjectEdit() throws Exception {
        current = user("d1");
        var create = withJson(post("/workflow/save"), "{\"name\":\"New\"}");
        var edit = withJson(post("/workflow/save"), "{\"id\":\"wf\",\"name\":\"Changed\"}");
        var stored = storedWorkflow(Workflow.STATUS_INACTIVE);
        when(workflows.queryByIdForUpdate("wf", "d1")).thenReturn(stored);
        when(workflows.insertDraft(any())).thenReturn(stored);
        when(workflows.updateDraft(any())).thenReturn(stored);

        body(create, 403);
        granted = Map.of("workflow", ManagementOperations.Access.CHANGE);
        body(edit, 403);
        verify(workflows, never()).insertDraft(any());
        verify(workflows, never()).updateDraft(any());
        mvc.perform(create).andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));

        objectGrants = List.of(workflowGrant("wf", Verb.EDIT));
        stored.setStatus(Workflow.STATUS_DRAFT);
        body(edit, 403);
        verify(workflows, never()).updateDraft(any());
        objectGrants = List.of();
        stored.setCoauthorIds(List.of("u1"));
        mvc.perform(edit).andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));
        stored.setStatus(Workflow.STATUS_INACTIVE);
        stored.setCoauthorIds(List.of());
        objectGrants = List.of(workflowGrant("wf", Verb.EDIT));
        mvc.perform(edit).andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));
        clearInvocations(workflows);
        current = user("d2");
        body(edit, 403);
        verify(workflows).queryByIdForUpdate("wf", "d2");
        verify(workflows, never()).queryByIdForUpdate("wf", "d1");
        verify(workflows, never()).updateDraft(any());
        verify(workflows, never()).insertDraft(any());
    }

    @Test
    void workflowManagementSeparatesGrantsReadFromLifecycleChange() throws Exception {
        current = user("d1");
        var activate = withJson(post("/workflow/activate"), "{\"id\":\"wf\"}");
        var deactivate = withJson(post("/workflow/deactivate"), "{\"id\":\"wf\"}");
        var read = post("/workflow/grants");
        var stored = storedWorkflow(Workflow.STATUS_INACTIVE);
        when(workflows.queryByIdForUpdate("wf", "d1")).thenReturn(stored);
        when(workflows.publishVersion(stored)).thenReturn(2);
        granted = Map.of("roles", ManagementOperations.Access.READ);
        var readRoles = post("/workflow/platform-access");
        for (var request : List.of(activate, deactivate, read)) body(request, 403);
        verifyNoInteractions(workflows, workflowGrants, workflowGrantQuery);
        when(platformAccess.rolesInDomain("d1")).thenReturn(List.of(
                new MemberPlatformAccessQuery.RoleAccess("creator", "Creator", List.of(), false, true)));
        mvc.perform(readRoles).andExpect(status().isOk())
                .andExpect(jsonPath("$.data[0].canCreateWorkflow").value(true));

        granted = Map.of("workflow", ManagementOperations.Access.READ);
        body(readRoles, 403);
        body(activate, 403);
        body(deactivate, 403);
        verifyNoInteractions(workflows, workflowGrants);
        mvc.perform(read).andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));
        verify(workflowGrantQuery).grantsInDomain("d1");

        granted = Map.of("workflow", ManagementOperations.Access.CHANGE);
        body(readRoles, 403);
        mvc.perform(read).andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));
        mvc.perform(activate).andExpect(status().isOk()).andExpect(jsonPath("$.data.status").value("ACTIVE"));
        mvc.perform(deactivate).andExpect(status().isOk()).andExpect(jsonPath("$.data.status").value("INACTIVE"));
    }

    @Test
    void workflowDeleteRequiresEditAndKeepsAnActiveWorkflowIntact() throws Exception {
        current = user("d1");
        var delete = withJson(post("/workflow/delete"), "{\"id\":\"wf\"}");
        var stored = storedWorkflow(Workflow.STATUS_ACTIVE);
        when(workflows.queryByIdForUpdate("wf", "d1")).thenReturn(stored);
        body(delete, 403);
        objectGrants = List.of(workflowGrant("wf", Verb.EDIT));
        mvc.perform(delete).andExpect(status().isOk())
                .andExpect(jsonPath("$.message").value("Deactivate a workflow before deleting it"));
        verifyNoInteractions(workflowGrants);
        verify(workflows, never()).updateLifecycle(any());
        verify(workflows, never()).appendEvent(any(), any(), any());
        verify(workflows, never()).delete(any());
        verify(workflows, never()).deleteVersionRows(any());

        stored.setStatus(Workflow.STATUS_INACTIVE);
        objectGrants = List.of();
        body(delete, 403);
        stored.setCreatedBy("u1");
        mvc.perform(delete).andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));
        verify(workflowGrants).revokeWorkflow("d1", "wf");
        verify(workflows).delete("wf");
        verify(workflows).deleteVersionRows("wf");
    }

    private static ObjectGrant workflowGrant(String id, Verb verb) {
        return new ObjectGrant("objects", new ObjectTarget("d1", Kind.WORKFLOW, id), verb, null);
    }

    private static Workflow storedWorkflow(String status) {
        var workflow = new Workflow();
        workflow.setId("wf");
        workflow.setName("Workflow");
        workflow.setDomainId("d1");
        workflow.setStatus(status);
        workflow.setVersion(1);
        workflow.setSteps(List.of());
        workflow.setCreatedBy("author");
        return workflow;
    }

    @Test
    void managedReadsAndWritesRequireTheirOwnOperations() throws Exception {
        current = user("d1", "system-config", "audit-logs", "system-monitoring");
        for (var request : List.of(
                get("/businessConfig/getConfig"),
                get("/businessConfig/generalForm"),
                get("/businessConfig/vectorRebuildStatus"),
                get("/businessConfig/getConfigAndDesc"),
                get("/maintenance/getserviceinfo"),
                get("/observe/logs"),
                withJson(post("/businessConfig/saveKnowledgeMaxResult"), "{\"knowledgeMaxResult\":4}"),
                withJson(post("/businessConfig/saveDslCookerTimeout"), "{\"dslCookerTimeout\":1000}"),
                withJson(post("/businessConfig/saveLang"), "{\"lang\":\"en\"}"),
                withJson(post("/businessConfig/useDataAdapter"), "{\"type\":\"duckdb\"}"),
                withJson(post("/businessConfig/useMultiDataSource"), "{}"),
                withJson(post("/businessConfig/testDataAdapter"), "{\"type\":\"duckdb\"}"),
                post("/businessConfig/checkSandboxPermission"))) {
            body(request, 403);
        }
        verify(businessConfigService, never()).get(anyString());
        verify(businessConfigService, never()).set(any(), anyString());
        verifyNoInteractions(vectorRebuildService, audits, maintenance, logs);
    }

    @Test
    void vectorReadDoesNotGrantChangeAndAdministratorCanManageIt() throws Exception {
        current = user("d1");
        granted = Map.of("settings", ManagementOperations.Access.READ);
        var result = new VectorRebuildStatus();
        result.setState(VectorRebuildStatus.State.PENDING);
        when(vectorRebuildService.status("d1")).thenReturn(result);
        mvc.perform(get("/businessConfig/vectorRebuildStatus"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.state").value("PENDING"));
        var impact = post("/internal/panel/vector-rebuild/impact").header(ControllerConst.LANG_HEADER_KEY, "en");
        mvc.perform(impact).andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data").value(org.hamcrest.Matchers.nullValue()));
        result.setCanRebuild(true);
        mvc.perform(impact).andExpect(status().isOk())
                .andExpect(jsonPath("$.data.objects[0].target.objectType").value("platform:ModelUsage"))
                .andExpect(jsonPath("$.data.objects[0].target.primaryKey").value("domain"))
                .andExpect(jsonPath("$.data.total").value(1));
        granted = Map.of();
        body(impact, 403);
        granted = Map.of("settings", ManagementOperations.Access.READ);
        var start = post("/businessConfig/rebuildVectors").header(ControllerConst.LANG_HEADER_KEY, "en");
        var pause = post("/businessConfig/pauseVectorRebuild").header(ControllerConst.LANG_HEADER_KEY, "en");
        body(start, 403);
        body(pause, 403);
        verify(vectorRebuildService, never()).start(anyString(), anyString());
        verify(vectorRebuildService, never()).pause(anyString(), anyString());

        granted = Map.of();
        administrator = true;
        body(start, 200);
        body(pause, 200);
        verify(vectorRebuildService).start("d1", "en");
        verify(vectorRebuildService).pause("d1", "en");
    }

    @Test
    void generalReadIsSeparateAndOnlyChangeCanSave() throws Exception {
        current = user("d1");
        granted = Map.of("settings", ManagementOperations.Access.READ);
        mvc.perform(get("/businessConfig/generalForm"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.fields.lang").exists());
        var save = withJson(post("/businessConfig/saveKnowledgeMaxResult"), "{\"knowledgeMaxResult\":4}");
        body(save, 403);
        verify(businessConfigService, never()).set(any(), anyString());

        granted = Map.of("settings", ManagementOperations.Access.CHANGE);
        body(save, 200);
        verify(businessConfigService).set(org.mockito.ArgumentMatchers.argThat(c -> c.getKnowledgeMaxResult() == 4), eq("d1"));
        body(get("/businessConfig/generalForm"), 200);
    }

    @Test
    void adapterMetadataAndExplicitProbeAndSaveGrantsAreSeparate() throws Exception {
        current = user("d1");
        mvc.perform(get("/businessConfig/dataAdapters"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.adapters").isArray());
        granted = Map.of("settings", ManagementOperations.Access.READ);
        assertFalse(body(get("/businessConfig/getConfig"), 200).contains("embeddingModelProperties"));
        body(withJson(post("/businessConfig/testDataAdapter"), "{\"type\":\"duckdb\"}"), 403);
        body(post("/businessConfig/checkSandboxPermission"), 403);
        body(withJson(post("/businessConfig/useMultiDataSource"), "{}"), 403);
        verify(businessConfigService, never()).set(any(), anyString());

        granted = Map.of("settings", ManagementOperations.Access.CHANGE);
        mvc.perform(withJson(post("/businessConfig/testDataAdapter"), "{\"type\":\"duckdb\"}"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.success").value(false));
        mvc.perform(post("/businessConfig/checkSandboxPermission"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));
        body(withJson(post("/businessConfig/useDataAdapter"), "{\"type\":\"duckdb\"}"), 200);
        mvc.perform(withJson(post("/businessConfig/useMultiDataSource"), "{\"dataSources\":[]}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.problems[0].path").value("dataSources"));
    }

    @Test
    void auditAndMonitoringUseIndependentReadsAndPreserveTheSystemAdministrator() throws Exception {
        current = user("d1");
        granted = Map.of("settings", ManagementOperations.Access.READ);
        body(get("/maintenance/getserviceinfo"), 403);
        body(get("/observe/logs"), 403);

        granted = Map.of("audit-logs", ManagementOperations.Access.READ);
        body(get("/maintenance/getserviceinfo"), 403);

        granted = Map.of("system-monitoring", ManagementOperations.Access.READ);
        body(get("/maintenance/getserviceinfo"), 200);
        body(get("/observe/logs"), 200);
        body(get("/businessConfig/getConfigAndDesc"), 200);
        verify(businessConfigService).getDiagnosticConfig("d1");

        granted = Map.of();
        current = user(null);
        body(get("/maintenance/getserviceinfo"), 401);
        current.setId("superAdmin");
        body(get("/maintenance/getserviceinfo"), 200);
    }

    @Test
    void serviceAndQueryCredentialsCannotSupplyOrReplaceTheCurrentUser() throws Exception {
        current = null;
        body(get("/businessConfig/getConfig").header(WorkbenchServiceAuthentication.HEADER, "service"), 401);
        current = user("d1");
        administrator = true;
        body(get("/businessConfig/getConfig").requestAttr(QueryGrantService.ATTRIBUTE, JSONObject.of("userId", "u1")), 403);
        expired = true;
        body(get("/businessConfig/getConfig"), 401);
        verify(businessConfigService, never()).get(anyString());
        assertEquals(500, assertThrows(ResponseStatusException.class, () -> management.require("unknown")).getStatusCode().value());
        assertEquals(500, assertThrows(ResponseStatusException.class, () -> management.require("")).getStatusCode().value());
    }

    @Test
    void retrieverModelUsesObjectAuthorizationWhileModelingTasksUseManagement() throws Exception {
        current = user("d1");
        var retrieverId = io.ontomato.dataengine.service.agent.OntologyAgentStore.RETRIEVER;
        var taskId = io.ontomato.dataengine.service.agent.ActionCreationService.AGENT;
        var subject = new SubjectContext(new VerifiedIdentity("d1", "u1", CredentialLimit.UNRESTRICTED),
                null, Map.of(), Set.of(), Set.of());
        when(retrieverAccess.subject(any())).thenReturn(subject);
        when(retrieverAccess.decide(subject, Verb.EDIT))
                .thenReturn(new Decision(true, null, null));
        when(agentModels.read("d1", retrieverId)).thenReturn(com.alibaba.fastjson2.JSONObject.of("id", retrieverId));
        mvc.perform(get("/ontology/ai/agent-models/" + retrieverId))
                .andExpect(status().isOk()).andExpect(jsonPath("$.data.editable").value(true));
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put("/ontology/ai/agent-models/" + retrieverId)
                .contentType(MediaType.APPLICATION_JSON).content("{}")).andExpect(status().isOk());
        verify(agentModels).read("d1", retrieverId);
        verify(agentModels).save(eq("d1"), eq(retrieverId), any());

        mvc.perform(get("/ontology/ai/agent-models")).andExpect(status().isForbidden());
        mvc.perform(get("/ontology/ai/agent-models/" + taskId)).andExpect(status().isForbidden());
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put("/ontology/ai/agent-models/" + taskId)
                .contentType(MediaType.APPLICATION_JSON).content("{}")).andExpect(status().isForbidden());

        granted = Map.of("settings", ManagementOperations.Access.CHANGE);
        doThrow(new AgentHttpException(403, "OBJECT_FORBIDDEN", "Denied"))
                .when(retrieverAccess).require(eq(subject), any());
        when(retrieverAccess.decide(subject, Verb.VIEW)).thenReturn(new Decision(false, "OBJECT_FORBIDDEN", "Denied"));
        mvc.perform(get("/ontology/ai/agent-models")).andExpect(status().isOk());
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put("/ontology/ai/agent-models/" + taskId)
                .contentType(MediaType.APPLICATION_JSON).content("{}")).andExpect(status().isOk());
        mvc.perform(get("/ontology/ai/agent-models/" + retrieverId)).andExpect(status().isForbidden());
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put("/ontology/ai/agent-models/" + retrieverId)
                .contentType(MediaType.APPLICATION_JSON).content("{}")).andExpect(status().isForbidden());
        verify(agentModels).list("d1", false);
        verify(agentModels).save(eq("d1"), eq(taskId), any());
    }

    @Test
    void modelManagementRequiresOperationGrantsButOptionsOnlyNeedIdentity() throws Exception {
        current = user("d1");
        for (String path : List.of("/model-settings", "/ontology/ai/agent-models"))
            mvc.perform(get(path)).andExpect(status().isForbidden());
        mvc.perform(post("/model-settings/save").contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isForbidden());
        for (String path : List.of("/model-settings/test", "/model-settings/discover"))
            mvc.perform(post(path).contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isForbidden());
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put("/ontology/ai/agent-models/any")
                .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isForbidden());
        verifyNoInteractions(modelsRuntime, agentModels);
        when(modelsRuntime.json(eq("d1"), anyString(), eq("/v1/models/options"), eq("GET"), org.mockito.ArgumentMatchers.isNull(), org.mockito.ArgumentMatchers.isNull()))
                .thenReturn(com.alibaba.fastjson2.JSONObject.of("models", List.of(), "defaultModel", null));
        mvc.perform(get("/model-options"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));
        granted = Map.of("settings", ManagementOperations.Access.READ);
        when(modelsRuntime.json(eq("d1"), anyString(), eq("/v1/models/settings"), eq("GET"), org.mockito.ArgumentMatchers.isNull(), org.mockito.ArgumentMatchers.isNull()))
                .thenReturn(com.alibaba.fastjson2.JSONObject.of("models", List.of(), "defaultModel", null));
        mvc.perform(get("/model-settings")).andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));

        var save = withJson(post("/model-settings/save"), "{}");
        var discover = withJson(post("/model-settings/discover"), "{}");
        body(save, 403);
        body(discover, 403);

        granted = Map.of("settings", ManagementOperations.Access.CHANGE);
        when(modelsRuntime.json(eq("d1"), eq("model-settings"), eq("/v1/models/settings"), eq("PUT"), any(), eq(null)))
                .thenReturn(new JSONObject());
        when(vectorRebuildService.saveModelSettings(eq("d1"), any())).thenAnswer(invocation ->
                invocation.<io.ontomato.dataengine.service.vector.VectorRebuildTracker.Change<JSONObject, Exception>>getArgument(1).run());
        mvc.perform(save).andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));
        mvc.perform(discover).andExpect(status().isOk()).andExpect(jsonPath("$.success").value(true));
    }

    @Test
    void theModelTestResultIsDeliveredOnTheAsyncDispatchWithoutJudgingItAgain() throws Exception {
        current = user("d1");
        granted = Map.of("settings", ManagementOperations.Access.CHANGE);
        when(modelsRuntime.testModel(eq("d1"), any())).thenReturn(java.util.concurrent.CompletableFuture.completedFuture(
                com.alibaba.fastjson2.JSONObject.of("type", "chat", "content", "pong")));
        var started = mvc.perform(withJson(post("/model-settings/test"), "{\"model\":{}}"))
                .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.request().asyncStarted())
                .andReturn();
        // The dispatch that delivers the deferred result has no identity context of its own.
        current = null;
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.asyncDispatch(started))
                .andExpect(status().isOk()).andExpect(jsonPath("$.data.content").value("pong"));
    }
}
