package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.util.HashSet;
import java.util.Set;

import org.junit.jupiter.api.Test;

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

    private static String callWithApiKey(DomainIdentityContractTest.Fixture f, SaServletFilter filter, String key) {
        f.request(null, "/api/a");
        f.headers.put("X-API-Key", key);
        filter.beforeAuth.run(null);
        return StpUtil.getTokenValue();
    }

}
