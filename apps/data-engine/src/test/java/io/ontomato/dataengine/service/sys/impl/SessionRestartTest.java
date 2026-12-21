package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.time.Duration;
import java.util.HashMap;
import java.util.Map;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.core.io.ClassPathResource;
import org.springframework.core.io.support.ResourcePropertySource;
import org.springframework.mock.env.MockEnvironment;

import cn.dev33.satoken.SaManager;
import cn.dev33.satoken.config.SaTokenConfig;
import cn.dev33.satoken.dao.SaTokenDaoDefaultImpl;
import cn.dev33.satoken.json.SaJsonTemplate;
import cn.dev33.satoken.json.SaJsonTemplateForJackson;
import cn.dev33.satoken.jwt.StpLogicJwtForSimple;
import cn.dev33.satoken.serializer.SaSerializerTemplate;
import cn.dev33.satoken.serializer.impl.SaSerializerTemplateForJson;
import cn.dev33.satoken.stp.StpUtil;
import io.ontomato.dataengine.controller.sys.SSOController.TokenParam;
import io.ontomato.dataengine.dao.sys.SysSaTokenKV;
import io.ontomato.dataengine.dao.sys.SysSaTokenKVDao;
import io.ontomato.dataengine.util.SaTokenSession;

class SessionRestartTest {

    private final Map<String, SysSaTokenKV> rows = new HashMap<>();
    private final SysSaTokenKVDao storage = mock(SysSaTokenKVDao.class);
    private final SaJsonTemplate originalJson = SaManager.getSaJsonTemplate();
    private final SaSerializerTemplate originalSerializer = SaManager.getSaSerializerTemplate();
    private DomainIdentityContractTest.Fixture fixture;

    @BeforeEach
    void setUp() throws Exception {
        fixture = new DomainIdentityContractTest.Fixture();
        when(storage.findUnexpired(anyLong())).thenAnswer(call -> {
            long cutoff = call.getArgument(0);
            return rows.values().stream()
                    .filter(row -> row.getTimeout() == -1 || row.getTimeout() > cutoff)
                    .toList();
        });
        when(storage.upsert(any())).thenAnswer(call -> {
            SysSaTokenKV row = call.getArgument(0);
            rows.put(row.getId(), row);
            return row.getId();
        });
        doAnswer(call -> {
            rows.remove(call.getArgument(0));
            return null;
        }).when(storage).deleteById(any());
        doAnswer(call -> {
            SysSaTokenKV row = rows.get(call.getArgument(0));
            SysSaTokenKV update = call.getArgument(1);
            if (row != null) {
                if (update.getVal() != null) row.setVal(update.getVal());
                if (update.getTimeout() != null) row.setTimeout(update.getTimeout());
            }
            return null;
        }).when(storage).updateSelective(any(), any());
        restart();
    }

    @AfterEach
    void restoreSerialization() {
        SaManager.setSaTokenDao(new SaTokenDaoDefaultImpl());
        SaManager.setSaJsonTemplate(originalJson);
        SaManager.setSaSerializerTemplate(originalSerializer);
    }

    @Test
    void originalLoginSurvivesRestartAndSubsequentSignIns() throws Exception {
        // An upgrade must also preserve a login issued with the former unlimited lifetime.
        SaManager.getConfig().setTimeout(-1);
        String original = fixture.login("alice", "A");
        assertEquals(200, verify(original));

        restart();
        assertEquals(200, verify(original));
        assertEquals(-1, rows.get(StpUtil.stpLogic.splicingKeyTokenValue(original)).getTimeout());
        for (int i = 0; i < 13; i++) {
            fixture.login("alice", "A");
        }
        assertEquals(200, verify(original), "new sign-ins must not evict an existing unexpired login");
    }

    @Test
    void logoutAndRevocationRemainEffectiveAfterRestart() throws Exception {
        String loggedOut = fixture.login("alice", "A");
        String revoked = fixture.login("alice", "A");
        assertEquals(200, verify(loggedOut));
        assertEquals(200, verify(revoked));

        fixture.request(loggedOut, "/sso/logout");
        assertTrue(fixture.ssoController.logout().isSuccess());
        StpUtil.kickoutByTokenValue(revoked);
        assertEquals(401, verify(loggedOut));
        assertEquals(401, verify(revoked));

        restart();
        assertEquals(401, verify(loggedOut));
        assertEquals(401, verify(revoked));
    }

    @Test
    void newLoginExpiresAfterTheConfiguredLifetime() throws Exception {
        long started = System.currentTimeMillis();
        String token = fixture.login("alice", "A");
        SysSaTokenKV mapping = rows.get(StpUtil.stpLogic.splicingKeyTokenValue(token));
        SysSaTokenKV session = rows.get(StpUtil.stpLogic.splicingKeyTokenSession(token));
        long lifetime = Duration.ofDays(180).toMillis();
        assertTrue(mapping.getTimeout() >= started + lifetime);
        assertTrue(session.getTimeout() >= started + lifetime);
        assertTrue(mapping.getTimeout() <= System.currentTimeMillis() + lifetime);

        restart();
        assertEquals(200, verify(token));

        // Age the persisted rows without waiting 180 days.
        long past = System.currentTimeMillis() - 1;
        mapping.setTimeout(past);
        session.setTimeout(past);
        restart();
        assertEquals(401, verify(token));
    }

    @Test
    void oldDomainSessionIsRejectedAfterRemovalRejoinAndRestart() throws Exception {
        String oldToken = fixture.login("alice", "A");
        assertEquals(200, verify(oldToken));

        // Membership binding must survive production Jackson DAO JSON round-trip across restarts.
        restart();
        assertEquals(200, verify(oldToken));

        fixture.userSvc.deleteByIds(java.util.Set.of("alice"), "A");
        fixture.memberships.add("alice", "A", false);

        restart();
        assertEquals(401, verify(oldToken), "old M1 token must not adopt the rejoined M2 membership after JSON round-trip");

        // A freshly issued login under M2 succeeds and survives restart, while a persisted domain session without
        // MEMBERSHIP_ID fails closed with 401.
        String newToken = fixture.login("alice", "A");
        assertEquals(200, verify(newToken));
        restart();
        assertEquals(200, verify(newToken));

        StpUtil.stpLogic.getTokenSessionByToken(newToken, false).delete(SaTokenSession.MEMBERSHIP_ID);
        restart();
        assertEquals(401, verify(newToken), "domain session missing persisted membershipId must fail closed");
    }

    private int verify(String token) {
        fixture.request(null, "/sso/verify");
        return fixture.ssoController.verifyToken(new TokenParam(null, null, token, null), fixture.servlet)
                .getStatusCode().value();
    }

    private void restart() throws Exception {
        var environment = new MockEnvironment();
        environment.getPropertySources().addLast(
                new ResourcePropertySource(new ClassPathResource("datarag-enterprise.properties")));
        var config = Binder.get(environment)
                .bind("sa-token", SaTokenConfig.class).get()
                .setDataRefreshPeriod(-1).setIsPrint(false).setIsLog(false).setIsWriteHeader(false)
                .setJwtSecretKey("session-restart-test-secret");
        SaManager.setConfig(config);
        SaManager.setSaJsonTemplate(new SaJsonTemplateForJackson());
        SaManager.setSaSerializerTemplate(new SaSerializerTemplateForJson());
        StpUtil.setStpLogic(new StpLogicJwtForSimple());
        var dao = new SaTokenDaoImpl(storage);
        dao.afterPropertiesSet();
        SaManager.setSaTokenDao(dao);
        SaTokenSession.invalidateAuthorizationCache();
    }

}
