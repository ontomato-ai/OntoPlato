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
import io.ontomato.dataengine.service.sys.SSOSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.panel.UserGovernancePanelSvc;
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
                new GovernancePanelController(panel, null, null, null, null),
                new SSOController(null, sso, users, null))
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        var requests = java.util.List.of(
                post("/user/generateApiKey"), post("/user/regenerateApiKey"), post("/user/issueApiKeyBatch"),
                post("/panel/governance/users/generate-api-key"),
                post("/panel/governance/users/regenerate-api-key"),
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
    void aDirectOperatorCanStillReceiveTheGeneratedKey() throws Exception {
        UserSvc users = mock(UserSvc.class);
        User caller = mock(User.class);
        when(caller.getDomainId()).thenReturn("d1");
        when(users.generateApiKey("u1", "d1")).thenReturn("fixture-generated-key");
        var mvc = MockMvcBuilders.standaloneSetup(new UserController(users, null, null, null))
                .setMessageConverters(new MappingJackson2HttpMessageConverter()).build();

        try (var identity = Mockito.mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(caller);
            mvc.perform(post("/user/generateApiKey").contentType(MediaType.APPLICATION_JSON)
                    .content("{\"userId\":\"u1\"}")).andExpect(status().isOk())
                    .andExpect(content().json("{\"data\":\"fixture-generated-key\"}"));
        }
    }
}
