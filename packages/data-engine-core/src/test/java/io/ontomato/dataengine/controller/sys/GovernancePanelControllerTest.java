package io.ontomato.dataengine.controller.sys;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.panel.PermissionPolicyGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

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
    void readsPendingGrantsAcrossTheDomainForTheListPageHeader() throws Exception {
        User caller = mock(User.class);
        when(caller.getDomainId()).thenReturn("d1");
        PermissionPolicyGovernancePanelSvc policies = mock(PermissionPolicyGovernancePanelSvc.class);
        when(policies.pendingSummary(eq("d1"), any())).thenReturn(JSONObject.of(
                "total", 3,
                "policies", List.of(JSONObject.of("policyId", "p1", "policyName", "Policy", "count", 3))));
        var mvc = MockMvcBuilders.standaloneSetup(new GovernancePanelController(null, null, policies, null, null, null))
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(caller);
            mvc.perform(post("/panel/governance/policies/pending/summary")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("{}"))
                    .andExpect(status().isOk())
                    .andExpect(content().json("""
                            {"success":true,"data":{"total":3,"policies":[{"policyId":"p1","policyName":"Policy","count":3}]}}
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
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(caller);
            mvc.perform(post("/panel/governance/policies/save")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {
                              "id": "p1",
                              "values": {"managementOperationIds": ["authorization.policies.read"]},
                              "submittedFields": ["/managementOperationIds"]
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

}
