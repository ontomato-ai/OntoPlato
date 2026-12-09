package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.util.HashSet;
import java.util.List;
import java.util.Set;

import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

import cn.dev33.satoken.SaManager;
import cn.dev33.satoken.filter.SaServletFilter;
import cn.dev33.satoken.stp.StpUtil;
import io.ontomato.dataengine.util.SystemUtils;

/** API Key calls share the account's login slots with the page and must never log the page's tk out. */
class ApiKeyLoginTest {

    @Test
    void repeatedApiKeyCallsReuseOneTokenAndKeepThePageLoggedIn() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String page = f.login("alice", "A");
        String key = f.userSvc.createApiKey("alice", "A", "test").apiKey();
        SaServletFilter filter = f.loginFilter("");
        Set<String> keyTokens = new HashSet<>();
        for (int i = 0; i < 30; i++) {
            keyTokens.add(callWithApiKey(f, filter, key));
            assertEquals("A", SystemUtils.getCurUser().getDomainId());
        }
        assertEquals("alice", StpUtil.getLoginIdByToken(page));
        assertEquals(1, keyTokens.size());
    }

    @Test
    void expiredApiKeyTokensDoNotAccumulateUntilThePageIsLoggedOut() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String page = f.login("alice", "A");
        String key = f.userSvc.createApiKey("alice", "A", "test").apiKey();
        SaServletFilter filter = f.loginFilter("");
        for (int i = 0; i < 30; i++) {
            String token = callWithApiKey(f, filter, key);
            // What the API Key session timeout does to the token between two calls.
            SaManager.getSaTokenDao().delete(StpUtil.stpLogic.splicingKeyTokenValue(token));
        }
        assertEquals("alice", StpUtil.getLoginIdByToken(page));
    }

    @Test
    void aKeyCannotMintKeysWhileThePageLoginCan() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        var controller = new io.ontomato.dataengine.controller.sys.UserController(f.userSvc, f.permissions, null, null);
        String key = f.userSvc.createApiKey("admin-a", "A", "leaked").apiKey();
        SaServletFilter filter = f.loginFilter("");

        // Through the real filter a Key identifies the administrator, yet neither creates nor issues Keys.
        callWithApiKey(f, filter, key);
        assertEquals("admin-a", SystemUtils.getCurUser().getId());
        var create = assertThrows(ResponseStatusException.class, () -> controller.createOwnApiKey(
                new io.ontomato.dataengine.controller.sys.UserController.CreateApiKey("more"), f.servlet));
        assertEquals(403, create.getStatusCode().value());
        var batch = assertThrows(ResponseStatusException.class, () -> controller.issueApiKeyBatch(
                new io.ontomato.dataengine.controller.sys.UserController.ApiKeyBatchRequest(List.of("alice"), false), f.servlet));
        assertEquals(403, batch.getStatusCode().value());
        assertEquals(1, f.userSvc.listApiKeys("admin-a", "A").size());
        assertTrue(f.userSvc.listApiKeys("alice", "A").isEmpty());

        // The administrator's own page login does both.
        f.request(f.login("admin-a", "A"), "/api/a");
        filter.beforeAuth.run(null);
        assertNotNull(controller.createOwnApiKey(
                new io.ontomato.dataengine.controller.sys.UserController.CreateApiKey("laptop"), f.servlet).getData().apiKey());
        assertTrue(controller.issueApiKeyBatch(
                new io.ontomato.dataengine.controller.sys.UserController.ApiKeyBatchRequest(List.of("alice"), false), f.servlet)
                .getData().getFirst().issued());
    }

    private static String callWithApiKey(DomainIdentityContractTest.Fixture f, SaServletFilter filter, String key) {
        f.request(null, "/api/a");
        f.headers.put("X-API-Key", key);
        filter.beforeAuth.run(null);
        return StpUtil.getTokenValue();
    }

}
