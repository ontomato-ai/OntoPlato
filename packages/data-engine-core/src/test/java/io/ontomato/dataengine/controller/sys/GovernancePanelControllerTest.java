package io.ontomato.dataengine.controller.sys;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.AuthExceptionHandler;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.config.DatabaseExceptionAdvice;
import io.ontomato.dataengine.config.ManagementEndpointConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.ApiKeyBatchResult;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.service.sys.panel.PermissionPolicyGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.handler.MappedInterceptor;

class GovernancePanelControllerTest {

    @Test
    void unwrapSavePayloadNeverAllowsValuesIdToOverrideOuterTargetId() {
        JSONObject createAttempt = JSONObject.of(
                "values", JSONObject.of("id", "spoofed-id", "loginCode", "alice"));
        JSONObject unwrappedCreate = GovernancePanelController.unwrapSavePayload(createAttempt);
        assertFalse(unwrappedCreate.containsKey("id"), "Create payload must strip spoofed values.id");
        assertEquals("alice", unwrappedCreate.getString("loginCode"));

        JSONObject updateAttempt = JSONObject.of(
                "id", "real-id",
                "values", JSONObject.of("id", "spoofed-id", "loginCode", "alice"));
        JSONObject unwrappedUpdate = GovernancePanelController.unwrapSavePayload(updateAttempt);
        assertEquals("real-id", unwrappedUpdate.getString("id"), "Outer target id must always win over values.id");
    }

    @Test
    void resetsPasswordFromJsonAndReturnsOnlyMemberId() throws Exception {
        User caller = mock(User.class);
        when(caller.getDomainId()).thenReturn("d1");
        UserGovernancePanelSvc members = mock(UserGovernancePanelSvc.class);
        when(members.resetPassword(eq("d1"), eq("u1"), eq("FixturePassword!"), any()))
                .thenReturn(JSONObject.of("id", "u1"));
        var mvc = MockMvcBuilders.standaloneSetup(new GovernancePanelController(members, null, null, null, null, null))
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(caller);
            mvc.perform(post("/panel/governance/users/reset-password")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"id":"u1","newPassword":"FixturePassword!"}
                            """))
                    .andExpect(status().isOk())
                    .andExpect(content().json("""
                            {"success":true,"data":{"id":"u1"}}
                            """, org.springframework.test.json.JsonCompareMode.STRICT));
        }
    }

    @Test
    void bindsPolicySaveThroughJacksonAndMapsForbiddenStatus() throws Exception {
        User caller = mock(User.class);
        when(caller.getDomainId()).thenReturn("d1");
        PermissionPolicyGovernancePanelSvc policies = mock(PermissionPolicyGovernancePanelSvc.class);
        when(policies.save(eq(caller), any(), any()))
                .thenThrow(new ResponseStatusException(HttpStatus.FORBIDDEN, "Management permission denied"));
        var mvc = MockMvcBuilders.standaloneSetup(new GovernancePanelController(null, null, policies, null, null, null))
                .setControllerAdvice(new BaseControllerAdvice())
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(caller);
            mvc.perform(post("/panel/governance/policies/save")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {
                              "id": "p1",
                              "values": {"managementGroups": {"authorization": "READ"}},
                              "submittedFields": ["/managementGroups"]
                            }
                            """))
                    .andExpect(status().isOk())
                    .andExpect(content().json("""
                            {"success":false,"code":"FORBIDDEN","message":"Management permission denied"}
                            """, org.springframework.test.json.JsonCompareMode.STRICT));
        }
    }

    @Test
    void serializesDuplicatePolicyNameRefusalOnPostNameField() throws Exception {
        User caller = mock(User.class);
        when(caller.getDomainId()).thenReturn("d1");
        PermissionPolicyGovernancePanelSvc policies = mock(PermissionPolicyGovernancePanelSvc.class);
        when(policies.save(eq(caller), any(), any()))
                .thenThrow(new OwnerFieldRefusal(PostSvc.POLICY_NAME_EXISTS, "/postName", "already_exists", "该类型下已有同名策略"));
        var mvc = MockMvcBuilders.standaloneSetup(new GovernancePanelController(null, null, policies, null, null, null))
                .setControllerAdvice(new BaseControllerAdvice())
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(caller);
            mvc.perform(post("/panel/governance/policies/save")
                    .header(ControllerConst.LANG_HEADER_KEY, "zh-CN")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {
                              "values": {"postName": "对象权限", "postType": 3}
                            }
                            """))
                    .andExpect(status().isOk())
                    .andExpect(content().json("""
                            {
                              "success": false,
                              "code": "POLICY_NAME_EXISTS",
                              "message": "该类型下已有同名策略",
                              "errors": [
                                {"field": "/postName", "code": "already_exists", "message": "该类型下已有同名策略"}
                              ]
                            }
                            """, org.springframework.test.json.JsonCompareMode.STRICT));
        }
    }

    @Test
    void postApiSerializesDuplicatePolicyNameRefusalOnPostNameField() throws Exception {
        User caller = mock(User.class);
        when(caller.getDomainId()).thenReturn("d1");
        PostSvc postSvc = mock(PostSvc.class);
        when(postSvc.saveOrUpdate(any(), eq("zh-CN")))
                .thenThrow(new OwnerFieldRefusal(PostSvc.POLICY_NAME_EXISTS, "/postName", "already_exists", "该类型下已有同名策略"));
        var mvc = MockMvcBuilders.standaloneSetup(new PostController(postSvc))
                .setControllerAdvice(new BaseControllerAdvice())
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(caller);
            mvc.perform(post("/post/saveOrUpdate")
                    .header(ControllerConst.LANG_HEADER_KEY, "zh-CN")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"postName": "对象权限", "postType": 3}
                            """))
                    .andExpect(status().isOk())
                    .andExpect(content().json("""
                            {
                              "success": false,
                              "code": "POLICY_NAME_EXISTS",
                              "message": "该类型下已有同名策略",
                              "errors": [
                                {"field": "/postName", "code": "already_exists", "message": "该类型下已有同名策略"}
                              ]
                            }
                            """, org.springframework.test.json.JsonCompareMode.STRICT));
        }
    }

    @Test
    void memberApiKeyManagementFollowsMemberApiKeysGroupAcrossPanelAndDirectEndpoints() throws Exception {
        User caller = mock(User.class);
        when(caller.getId()).thenReturn("u-operator");
        when(caller.getDomainId()).thenReturn("d1");
        when(caller.isEnable()).thenReturn(true);

        var granted = new AtomicReference<Map<String, ManagementOperations.Access>>(Map.of());
        var identity = mock(SaTokenIdentityService.class);
        when(identity.getCurrentUser()).thenReturn(caller);
        when(identity.workbenchSubjectId(caller)).thenReturn("u-operator");
        var operations = new ManagementOperations(List.of(new UserController.Operations()));
        var subjects = mock(AuthorizationSubjects.class);
        when(subjects.resolveRoles(anyString(), anyString())).thenReturn(new RoleResolution(
                Set.of("r-operator"), Set.of("r-operator"), List.of(), Set.of(), Map.of(), false));
        var store = mock(JdbcAuthorizationStore.class);
        when(store.policies("d1", Set.of("r-operator"))).thenReturn(List.of(
                new PolicyRef("r-operator", "p-mgmt", PolicyKind.MANAGEMENT)));
        when(store.managementOperations("d1", Set.of("p-mgmt"))).thenAnswer(invocation ->
                operations.list().stream().filter(op -> granted.get().get(op.group()) == ManagementOperations.Access.CHANGE
                        || granted.get().get(op.group()) == op.access()).map(ManagementOperations.Operation::id)
                        .collect(java.util.stream.Collectors.toSet()));
        var authorization = new AuthorizationService(subjects, store, operations,
                mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));
        var access = new ManagementRequestAccess(identity, authorization, operations);

        var context = new GenericApplicationContext();
        context.registerBean(ManagementRequestAccess.class, () -> access);
        context.refresh();
        var registry = new InterceptorRegistry() {
            List<Object> registered() { return getInterceptors(); }
        };
        new ManagementEndpointConfig(context.getBeanProvider(ManagementRequestAccess.class)).addInterceptors(registry);

        var userSvc = mock(UserSvc.class);
        var userDao = mock(SysUserDao.class);
        var domainDao = mock(SysDomainDao.class);
        var membershipDao = mock(SysDomainMembershipDao.class);
        var targetMember = new SysDomainMembership();
        targetMember.setDomainId("d1");
        targetMember.setUserId("u-target");
        targetMember.setIsAdmin(0);
        when(membershipDao.queryList(any())).thenReturn(List.of(targetMember));
        var targetUser = new SysUser();
        targetUser.setId("u-target");
        targetUser.setLoginCode("target");
        targetUser.setUserName("Target");
        targetUser.setActive(1);
        when(userDao.getByIds(any())).thenReturn(List.of(targetUser));
        var domain = new SysDomain();
        domain.setId("d1");
        domain.setName("Default");
        when(domainDao.getById("d1")).thenReturn(domain);
        when(userSvc.apiKeyHolders(eq("d1"), any())).thenReturn(Set.of("u-target"));
        when(userSvc.issueApiKeyBatch(eq(List.of("u-target")), eq(false), eq("d1")))
                .thenReturn(List.of(new ApiKeyBatchResult("u-target", "target", true, "otm_issued")));

        var panelSvc = new UserGovernancePanelSvc(userSvc, null, null, null, null, userDao, null, domainDao, membershipDao, null);
        var builder = MockMvcBuilders.standaloneSetup(
                new GovernancePanelController(panelSvc, null, null, null, null, null),
                new UserController(userSvc, null, null, null))
                .setControllerAdvice(new AuthExceptionHandler(), new BaseControllerAdvice())
                .setMessageConverters(new MappingJackson2HttpMessageConverter());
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
        var mvc = builder.build();

        try (var current = mockStatic(SystemUtils.class, org.mockito.Mockito.CALLS_REAL_METHODS);
                var session = mockStatic(SaTokenSession.class)) {
            current.when(SystemUtils::getCurUser).thenReturn(caller);
            session.when(SaTokenSession::isInteractiveLogin).thenReturn(true);

            // Non-admin with members:READ + member-api-keys:CHANGE can inspect, batch-issue, and revoke on both paths.
            granted.set(Map.of(
                    "members", ManagementOperations.Access.READ,
                    "member-api-keys", ManagementOperations.Access.CHANGE));
            mvc.perform(post("/panel/governance/users/api-key/batch/inspect")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"scope":"selected","userIds":["u-target"],"regenerate":false}
                            """))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.success").value(true))
                    .andExpect(jsonPath("$.data.targetCount").value(1));
            mvc.perform(post("/panel/governance/users/issue-api-key-batch")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"scope":"selected","userIds":["u-target"],"regenerate":false}
                            """))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.success").value(true))
                    .andExpect(jsonPath("$.data.issuedCount").value(1));
            mvc.perform(post("/panel/governance/users/revoke-api-key")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"id":"u-target"}
                            """))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.success").value(true))
                    .andExpect(jsonPath("$.data.id").value("u-target"));
            mvc.perform(post("/user/issueApiKeyBatch")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"userIds":["u-target"],"regenerate":false}
                            """))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.data[0].issued").value(true));
            mvc.perform(post("/user/revokeApiKey")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"userId":"u-target"}
                            """))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.data").value(true));

            // Non-interactive (API-key) sessions and agent callbacks remain forbidden for batch issuance on both paths.
            session.when(SaTokenSession::isInteractiveLogin).thenReturn(false);
            mvc.perform(post("/panel/governance/users/issue-api-key-batch")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"scope":"selected","userIds":["u-target"],"regenerate":false}
                            """))
                    .andExpect(status().isForbidden());
            mvc.perform(post("/user/issueApiKeyBatch")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"userIds":["u-target"],"regenerate":false}
                            """))
                    .andExpect(status().isForbidden());
            session.when(SaTokenSession::isInteractiveLogin).thenReturn(true);
            mvc.perform(post("/panel/governance/users/issue-api-key-batch")
                    .header(CredentialDelivery.AGENT_EXECUTION_HEADER, "verified-run")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"scope":"selected","userIds":["u-target"],"regenerate":false}
                            """))
                    .andExpect(status().isForbidden());
            mvc.perform(post("/user/issueApiKeyBatch")
                    .header(CredentialDelivery.AGENT_EXECUTION_HEADER, "verified-run")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"userIds":["u-target"],"regenerate":false}
                            """))
                    .andExpect(status().isForbidden());
            verify(userSvc, times(2)).issueApiKeyBatch(List.of("u-target"), false, "d1");
            verify(userSvc, times(2)).revokeApiKeys("u-target", "d1");

            // Non-admin with members:CHANGE only (without member-api-keys) is rejected on both panel and direct paths.
            session.when(SaTokenSession::isInteractiveLogin).thenReturn(true);
            granted.set(Map.of("members", ManagementOperations.Access.CHANGE));
            mvc.perform(post("/panel/governance/users/issue-api-key-batch")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"scope":"selected","userIds":["u-target"],"regenerate":false}
                            """))
                    .andExpect(status().isForbidden());
            mvc.perform(post("/panel/governance/users/revoke-api-key")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"id":"u-target"}
                            """))
                    .andExpect(status().isForbidden());
            mvc.perform(post("/user/issueApiKeyBatch")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"userIds":["u-target"],"regenerate":false}
                            """))
                    .andExpect(status().isForbidden());
            mvc.perform(post("/user/revokeApiKey")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"userId":"u-target"}
                            """))
                    .andExpect(status().isForbidden());
            verify(userSvc, times(2)).issueApiKeyBatch(List.of("u-target"), false, "d1");
            verify(userSvc, times(2)).revokeApiKeys("u-target", "d1");
            verify(userSvc, never()).issueApiKeyBatch(List.of("u-target"), true, "d1");
        }
    }

    @Test
    void legacyRestAndPanelEndpointsSerializeLocalizedOwnerRefusalWithStableCode() throws Exception {
        User caller = mock(User.class);
        when(caller.getDomainId()).thenReturn("d1");
        UserSvc userSvc = mock(UserSvc.class);
        UserGovernancePanelSvc panelSvc = mock(UserGovernancePanelSvc.class);
        org.springframework.context.i18n.LocaleContextHolder.setLocale(java.util.Locale.SIMPLIFIED_CHINESE);
        try {
            var refusal = GovernanceRefusals.memberDomainAdminElsewhere();
            when(userSvc.addMember(eq("admin-other"), eq(Set.of()), eq("d1"))).thenThrow(refusal);
            when(panelSvc.addToDomain(eq("d1"), eq("admin-other"), eq(null), eq(List.of()), any())).thenThrow(refusal);
            var mvc = MockMvcBuilders.standaloneSetup(
                    new UserController(userSvc, null, null, null),
                    new GovernancePanelController(panelSvc, null, null, null, null, null))
                    .setControllerAdvice(new BaseControllerAdvice())
                    .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

            try (var identity = mockStatic(SystemUtils.class)) {
                identity.when(SystemUtils::getCurUser).thenReturn(caller);
                mvc.perform(post("/user/addMember")
                        .header(ControllerConst.LANG_HEADER_KEY, "zh-CN")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"userId":"admin-other","roleIds":[]}
                                """))
                        .andExpect(status().isOk())
                        .andExpect(jsonPath("$.success").value(false))
                        .andExpect(jsonPath("$.code").value("MEMBER_DOMAIN_ADMIN_ELSEWHERE"))
                        .andExpect(jsonPath("$.message").value("内置域管理员不能加入其他域。"));

                mvc.perform(post("/panel/governance/users/add-member")
                        .header(ControllerConst.LANG_HEADER_KEY, "zh-CN")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"userId":"admin-other","roleIds":[]}
                                """))
                        .andExpect(status().isOk())
                        .andExpect(jsonPath("$.success").value(false))
                        .andExpect(jsonPath("$.code").value("MEMBER_DOMAIN_ADMIN_ELSEWHERE"))
                        .andExpect(jsonPath("$.message").value("内置域管理员不能加入其他域。"));
            }
        } finally {
            org.springframework.context.i18n.LocaleContextHolder.resetLocaleContext();
        }
    }

    @Test
    void delegatesDatabaseExceptionsToDatabaseExceptionAdviceInsteadOfSwallowingSql() throws Exception {
        User caller = mock(User.class);
        when(caller.getDomainId()).thenReturn("d1");
        PermissionPolicyGovernancePanelSvc policies = mock(PermissionPolicyGovernancePanelSvc.class);
        when(policies.save(eq(caller), any(), any()))
                .thenThrow(new org.springframework.dao.DataIntegrityViolationException("ERROR: duplicate key value violates unique constraint \"sys_post_pkey\""));
        var mvc = MockMvcBuilders.standaloneSetup(new GovernancePanelController(null, null, policies, null, null, null))
                .setControllerAdvice(new DatabaseExceptionAdvice(), new BaseControllerAdvice())
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(caller);
            mvc.perform(post("/panel/governance/policies/save")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"values": {"postName": "dup", "postType": 3}}
                            """))
                    .andExpect(status().isInternalServerError())
                    .andExpect(jsonPath("$.code").value(DatabaseExceptionAdvice.DATABASE_ERROR_CODE))
                    .andExpect(jsonPath("$.message").doesNotExist());
        }
    }

}
