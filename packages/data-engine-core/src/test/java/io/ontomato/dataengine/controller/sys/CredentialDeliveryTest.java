package io.ontomato.dataengine.controller.sys;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.utils.AuthCrypto;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.service.sys.SSOSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.util.SystemUtils;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class CredentialDeliveryTest {

    @Test
    void callbacksAreRefusedBeforeGeneratingOrExchangingCredentials() throws Exception {
        UserSvc users = mock(UserSvc.class);
        SSOSvc sso = mock(SSOSvc.class);
        UserGovernancePanelSvc panel = mock(UserGovernancePanelSvc.class);
        var mvc = MockMvcBuilders.standaloneSetup(
                new UserController(users, null, null, null),
                new GovernancePanelController(panel, null, null, null, null, null),
                new SSOController(null, sso, users, null))
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        var requests = java.util.List.of(
                post("/user/apiKeys/create"), post("/user/apiKeys/delete"), post("/user/issueApiKeyBatch"),
                post("/panel/governance/users/issue-api-key-batch"),
                get("/sso/login"), post("/sso/doLogin"), post("/sso/verifyTicket"), post("/sso/issueInternalApiKey"));
        for (var request : requests) {
            var response = mvc.perform(request.header(CredentialDelivery.AGENT_EXECUTION_HEADER, "verified-run")
                    .contentType(MediaType.APPLICATION_JSON).content("{}"))
                    .andExpect(status().isForbidden()).andReturn().getResponse();
            assertFalse(response.containsHeader("tk"));
        }
        verifyNoInteractions(users, panel, sso);
    }

    @Test
    void aMemberSignedInInteractivelyReceivesTheirNewKeyOnce() throws Exception {
        UserSvc users = mock(UserSvc.class);
        User caller = mock(User.class);
        when(caller.getId()).thenReturn("u1");
        when(caller.getDomainId()).thenReturn("d1");
        when(users.createApiKey("u1", "d1", "ci"))
                .thenReturn(new UserSvc.CreatedApiKey("k1", "ci", 1L, null, "fixture-generated-key"));
        var mvc = MockMvcBuilders.standaloneSetup(new UserController(users, null, null, null))
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var current = Mockito.mockStatic(SystemUtils.class, Mockito.CALLS_REAL_METHODS);
                var session = Mockito.mockStatic(SaTokenSession.class)) {
            current.when(SystemUtils::getCurUser).thenReturn(caller);
            session.when(SaTokenSession::isInteractiveLogin).thenReturn(true);
            mvc.perform(post("/user/apiKeys/create").contentType(MediaType.APPLICATION_JSON)
                    .content("{\"name\":\"ci\"}")).andExpect(status().isOk())
                    .andExpect(content().json("{\"data\":{\"id\":\"k1\",\"apiKey\":\"fixture-generated-key\"}}"));
        }
    }

    @Test
    void aKeyOrAKeySessionCannotCreateOrDeleteKeys() throws Exception {
        UserSvc users = mock(UserSvc.class);
        var mvc = MockMvcBuilders.standaloneSetup(new UserController(users, null, null, null))
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var session = Mockito.mockStatic(SaTokenSession.class)) {
            session.when(SaTokenSession::isInteractiveLogin).thenReturn(false);
            for (var request : java.util.List.of(post("/user/apiKeys/create"), post("/user/apiKeys/delete"))) {
                mvc.perform(request.contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"ci\",\"id\":\"k1\"}"))
                        .andExpect(status().isForbidden());
            }
        }
        verifyNoInteractions(users);
    }

    @Test
    void verifyTokenReportsMembershipAndWhetherTheSessionIsInteractive() throws Exception {
        SSOSvc sso = mock(SSOSvc.class);
        var detail = new UserDetail();
        detail.setId("u1");
        detail.setDomainId("d1");
        detail.setUserName("Alice");
        when(sso.verifyToken("interactive-tk")).thenReturn(detail);
        when(sso.verifyToken("key-session-tk")).thenReturn(detail);
        var memberships = mock(DomainMembershipSvc.class);
        when(memberships.get("u1", "d1"))
                .thenReturn(SysDomainMembership.builder().id("membership-1").membershipSeq(41L).build());
        var mvc = MockMvcBuilders.standaloneSetup(new SSOController(null, sso, null, null, null, memberships))
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var session = Mockito.mockStatic(SaTokenSession.class)) {
            session.when(() -> SaTokenSession.isInteractiveToken("interactive-tk")).thenReturn(true);
            session.when(() -> SaTokenSession.isInteractiveToken("key-session-tk")).thenReturn(false);
            mvc.perform(post("/sso/verify").contentType(MediaType.APPLICATION_JSON).content("{\"tk\":\"interactive-tk\"}"))
                    .andExpect(status().isOk())
                    .andExpect(content().json("""
                            {"data":{"id":"u1","domainId":"d1","membershipId":"membership-1","membershipSeq":41,
                            "interactiveLogin":true}}
                            """));
            mvc.perform(post("/sso/verify").contentType(MediaType.APPLICATION_JSON).content("{\"tk\":\"key-session-tk\"}"))
                    .andExpect(status().isOk())
                    .andExpect(content().json("""
                            {"data":{"id":"u1","domainId":"d1","membershipId":"membership-1","membershipSeq":41,
                            "interactiveLogin":false}}
                            """));
        }
    }

    @Test
    void verifyApiKeyReportsMembershipAndNonInteractiveLoginAlongsideUserFields() throws Exception {
        var crypto = AuthCrypto.createEphemeral("fixture-salt");
        var users = mock(UserSvc.class);
        var permissions = mock(UserPermissionSvc.class);
        var memberships = mock(DomainMembershipSvc.class);
        var detail = new UserDetail();
        detail.setId("u1");
        detail.setDomainId("d1");
        detail.setUserName("Alice");
        when(users.getUserByApiKeyHash(crypto.hashApiKey("fixture-api-key"))).thenReturn(detail);
        when(permissions.populateRoles(detail)).thenReturn(detail);
        when(memberships.get("u1", "d1"))
                .thenReturn(SysDomainMembership.builder().id("membership-1").membershipSeq(41L).build());
        var mvc = MockMvcBuilders.standaloneSetup(new SSOController(null, null, users, permissions, null, memberships))
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var activeCrypto = Mockito.mockStatic(AuthCrypto.class)) {
            activeCrypto.when(AuthCrypto::current).thenReturn(crypto);
            mvc.perform(post("/sso/verifyByApiKey").header("x-api-key", "fixture-api-key"))
                    .andExpect(status().isOk())
                    .andExpect(content().json("""
                            {"data":{"id":"u1","domainId":"d1","userName":"Alice","membershipId":"membership-1",
                            "membershipSeq":41,"interactiveLogin":false}}
                            """));
        }
    }
}
