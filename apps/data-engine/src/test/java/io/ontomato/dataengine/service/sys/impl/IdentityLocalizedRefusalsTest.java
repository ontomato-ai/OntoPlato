package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.AuthExceptionAdvice;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import io.ontomato.dataengine.service.sys.impl.DomainIdentityContractTest;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.nio.file.Path;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

/** Verifies localized owner refusals with stable codes across identity entry points in all 8 product locales. */
class IdentityLocalizedRefusalsTest {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final List<String> SUPPORTED_LOCALES = List.of(
            "en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it");

    @Test
    void doLoginReturnsLocalizedOwnerRefusalsAcrossAllEightLocales() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        MockMvc mvc = MockMvcBuilders.standaloneSetup(f.ssoController)
                .setControllerAdvice(new AuthExceptionAdvice(), new BaseControllerAdvice())
                .build();

        // 1. Invalid credentials across all 8 locales.
        String wrongBody = encryptedLogin("alice", "wrong-password", "A");
        for (String locale : SUPPORTED_LOCALES) {
            f.request(null, "/sso/doLogin");
            mvc.perform(post("/sso/doLogin")
                            .header("Accept-Language", locale)
                            .contentType(MediaType.APPLICATION_JSON)
                            .content(wrongBody))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.success").value(false))
                    .andExpect(jsonPath("$.code").value("AUTH_INVALID_CREDENTIALS"))
                    .andExpect(jsonPath("$.message").value(GovernancePanelCopy.of(locale).get("auth.error.invalidCredentials")));
        }

        // 2. Domain not authorized (superAdmin with unknown domain) in zh-CN and en.
        String forbiddenDomainBody = encryptedLogin("superAdmin", "pw", "C");
        for (String locale : List.of("zh-CN", "en")) {
            f.request(null, "/sso/doLogin");
            mvc.perform(post("/sso/doLogin")
                            .header("Accept-Language", locale)
                            .contentType(MediaType.APPLICATION_JSON)
                            .content(forbiddenDomainBody))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.success").value(false))
                    .andExpect(jsonPath("$.code").value("AUTH_DOMAIN_NOT_AUTHORIZED"))
                    .andExpect(jsonPath("$.message").value(GovernancePanelCopy.of(locale).get("auth.error.domainNotAuthorized")));
        }

        // 3. Account with no accessible business domain returns AUTH_NO_ACCESSIBLE_DOMAIN.
        f.userSvc.deleteByIds(Set.of("alice"), "A");
        f.userSvc.deleteByIds(Set.of("alice"), "B");
        String noDomainBody = encryptedLogin("alice", "pw", null);
        for (String locale : List.of("zh-CN", "en")) {
            f.request(null, "/sso/doLogin");
            mvc.perform(post("/sso/doLogin")
                            .header("Accept-Language", locale)
                            .contentType(MediaType.APPLICATION_JSON)
                            .content(noDomainBody))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.success").value(false))
                    .andExpect(jsonPath("$.code").value("AUTH_NO_ACCESSIBLE_DOMAIN"))
                    .andExpect(jsonPath("$.message").value(GovernancePanelCopy.of(locale).get("auth.error.noAccessibleDomain")));
        }

        // 4. Multi-tag Accept-Language headers (as browsers send) resolve to the user's preferred locale.
        assertEquals(
                GovernancePanelCopy.of("zh-CN").get("auth.error.invalidCredentials"),
                GovernancePanelCopy.of("zh-CN,zh;q=0.9,en;q=0.8").get("auth.error.invalidCredentials"));
        assertNotEquals(
                GovernancePanelCopy.of("zh-CN").get("auth.error.invalidCredentials"),
                GovernancePanelCopy.of("en").get("auth.error.invalidCredentials"));
        assertFalse(GovernancePanelCopy.of("zh-CN").get("auth.error.invalidCredentials").contains("Incorrect"));
    }

    @Test
    void verifyTicketAndCredentialEndpointsReturnLocalizedErrors() throws Exception {
        DomainIdentityContractTest.Fixture f = new DomainIdentityContractTest.Fixture();
        MockMvc mvc = MockMvcBuilders.standaloneSetup(f.ssoController)
                .setControllerAdvice(new AuthExceptionAdvice(), new BaseControllerAdvice())
                .build();

        f.request(null, "/sso/verifyTicket");
        mvc.perform(post("/sso/verifyTicket")
                        .header("Accept-Language", "zh-CN")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.success").value(false))
                .andExpect(jsonPath("$.message").value(GovernancePanelCopy.of("zh-CN").get("auth.error.ticketRequired")));

        f.request(null, "/sso/verifyTicket");
        mvc.perform(post("/sso/verifyTicket")
                        .header("Accept-Language", "zh-CN")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"ticket\":\"missing-ticket\"}"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.success").value(false))
                .andExpect(jsonPath("$.message").value(GovernancePanelCopy.of("zh-CN").get("auth.error.ticketInvalid")));

        mvc.perform(post("/sso/verifyByApiKey")
                        .header("Accept-Language", "zh-CN")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"tk\":\"invalid-key\"}"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.success").value(false))
                .andExpect(jsonPath("$.message").value(GovernancePanelCopy.of("zh-CN").get("auth.error.apiKeyInvalid")));
    }

    @Test
    void identityPluginRegistryLocalizesPublicMessageAndSkipsZeroWeightLocales(@TempDir Path root) {
        assertEquals("en", GovernancePanelCopy.of("zz;q=1, fr;q=0").tag());

        Locale previous = LocaleContextHolder.getLocale();
        try (IdentityPluginRegistry registry = new IdentityPluginRegistry(List.of(), root, "")) {
            LocaleContextHolder.setLocale(Locale.JAPANESE);
            IdentityPluginException missing = assertThrows(IdentityPluginException.class,
                    () -> registry.beginLogin("stale-provider", null));
            assertEquals("PLUGIN_NOT_FOUND", missing.errorCode());
            assertEquals(GovernancePanelCopy.of("ja").get("auth.error.pluginNotFound"), missing.getReason());
            assertEquals("Identity plugin not found: stale-provider", missing.operatorReason());
        } finally {
            LocaleContextHolder.setLocale(previous);
        }
    }

    private static String encryptedLogin(String loginCode, String password, String domainId) throws Exception {
        Map<String, Object> body = domainId == null
                ? Map.of("loginCode", UserEncryptUtil.encrypt(loginCode), "password", UserEncryptUtil.encrypt(password))
                : Map.of("loginCode", UserEncryptUtil.encrypt(loginCode), "password", UserEncryptUtil.encrypt(password), "domainId", domainId);
        return JSON.writeValueAsString(body);
    }
}
