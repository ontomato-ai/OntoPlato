package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import java.util.Set;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;

import cn.dev33.satoken.stp.StpUtil;
import io.ontomato.dataengine.controller.sys.SSOController;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.util.SaTokenSession;

/**
 * The member's internal Key of a domain: obtained only with the member's own login of that domain, authenticating
 * like the external Key, and issued, revoked and replaced independently of it.
 */
class InternalApiKeyTest {

    static ResponseEntity<R<String>> issue(DomainIdentityContractTest.Fixture f, String token) {
        return f.ssoController.issueInternalApiKey(new SSOController.TokenParam(null, null, token, null), f.servlet);
    }

    @Test
    void internalAndExternalKeysAreIssuedAndRevokedIndependently() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String token = f.login("alice", "A");
        String external = f.userSvc.createApiKey("alice", "A", "test").apiKey();
        String internal = issue(f, token).getBody().getData();

        User viaInternal = f.keyIdentity(internal);
        assertEquals("alice", viaInternal.getId());
        assertEquals("A", viaInternal.getDomainId());
        assertNotNull(f.keyIdentity(external));

        // Managing the external Key, singly or in batch, leaves the internal one working.
        f.userSvc.revokeApiKeys("alice", "A");
        assertNull(f.keyIdentity(external));
        assertNotNull(f.keyIdentity(internal));
        String batchKey = f.userSvc.issueApiKeyBatch(List.of("alice"), true, "batch", "A").getFirst().apiKey();
        assertNotNull(f.keyIdentity(internal));

        // Reissuing the internal Key replaces only the internal one.
        String replacement = issue(f, f.login("alice", "A")).getBody().getData();
        assertNull(f.keyIdentity(internal));
        assertNotNull(f.keyIdentity(replacement));
        assertNotNull(f.keyIdentity(batchKey));
    }

    @Test
    void removingTheMemberEndsBothKeysOfThatDomainOnly() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        String internalA = issue(f, f.login("alice", "A")).getBody().getData();
        String internalB = issue(f, f.login("alice", "B")).getBody().getData();
        String externalA = f.userSvc.createApiKey("alice", "A", "test").apiKey();

        f.userSvc.deleteByIds(Set.of("alice"), "A");
        assertNull(f.keyIdentity(internalA));
        assertNull(f.keyIdentity(externalA));
        assertEquals("B", f.keyIdentity(internalB).getDomainId());

        // Rejoining starts without Keys: the old internal Key does not come back.
        f.memberships.add("alice", "A", false);
        assertNull(f.keyIdentity(internalA));
    }

    @Test
    void onlyTheMembersOwnInteractiveLoginObtainsAnInternalKey() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        assertEquals(HttpStatus.UNAUTHORIZED, issue(f, "not-a-token").getStatusCode());
        assertEquals(HttpStatus.UNAUTHORIZED, issue(f, null).getStatusCode());
        assertEquals(HttpStatus.FORBIDDEN, issue(f, f.login("superAdmin", null)).getStatusCode());

        // A session that a Key opened cannot mint the internal Key, even though it names the member.
        String external = f.userSvc.createApiKey("alice", "A", "test").apiKey();
        String keySession = f.login("alice", "A");
        StpUtil.getTokenSessionByToken(keySession).set(SaTokenSession.API_KEY_HASH, ApiKeyUtil.hashApiKey(external));
        assertEquals(HttpStatus.FORBIDDEN, issue(f, keySession).getStatusCode());

        String login = f.login("alice", "B");
        String internal = issue(f, login).getBody().getData();
        assertEquals("B", f.keyIdentity(internal).getDomainId());
    }
}
