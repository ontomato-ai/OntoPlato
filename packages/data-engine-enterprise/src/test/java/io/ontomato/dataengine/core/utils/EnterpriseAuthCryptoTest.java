package io.ontomato.dataengine.core.utils;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.util.Base64;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import io.ontomato.dataengine.config.AuthExceptionAdvice;
import io.ontomato.dataengine.config.SSOProps;
import io.ontomato.dataengine.controller.DomainController;
import io.ontomato.dataengine.controller.sys.SSOController;
import io.ontomato.dataengine.service.DomainSvc;
import io.ontomato.dataengine.service.sys.SSOSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.util.ApiKeyUtil;
import org.springframework.test.util.ReflectionTestUtils;

class EnterpriseAuthCryptoTest {

    @AfterEach
    void tearDown() {
        EnterpriseAuthCrypto.clearActive();
    }

    @Test
    void startupFailsFastWhenJwtSecretOrSaltMissingWithoutEchoingValues() {
        MockEnvironment noJwt = new MockEnvironment().withProperty("ontomato.auth.salt", "secret-salt-value");
        IllegalStateException missingJwt = assertThrows(IllegalStateException.class, () -> new EnterpriseAuthCrypto(noJwt));
        assertTrue(missingJwt.getMessage().contains("SA_TOKEN_JWT_SECRET"));
        assertFalse(missingJwt.getMessage().contains("secret-salt-value"));

        MockEnvironment noSalt = new MockEnvironment().withProperty("sa-token.jwt-secret-key", "secret-jwt-value");
        IllegalStateException missingSalt = assertThrows(IllegalStateException.class, () -> new EnterpriseAuthCrypto(noSalt));
        assertTrue(missingSalt.getMessage().contains("ONTOMATO_AUTH_SALT"));
        assertFalse(missingSalt.getMessage().contains("secret-jwt-value"));
    }

    @Test
    void ephemeralStartupGeneratesDistinctRsa2048KeyPairsPerInstance() {
        MockEnvironment env = new MockEnvironment()
                .withProperty("sa-token.jwt-secret-key", "test-jwt-secret")
                .withProperty("ontomato.auth.salt", "test-salt-1");
        EnterpriseAuthCrypto first = new EnterpriseAuthCrypto(env);
        EnterpriseAuthCrypto second = new EnterpriseAuthCrypto(env);

        assertNotEquals(first.publicKeyBase64(), second.publicKeyBase64());
        String cipherFromFirst = ProductionLoginCipher.encrypt("alice", first.publicKeyBase64());
        assertEquals("alice", first.decrypt(cipherFromFirst));
        assertThrows(LoginCipherDecryptException.class, () -> second.decrypt(cipherFromFirst));
        assertEquals(first.hashPassword("pw"), second.hashPassword("pw"));
        assertEquals(first.hashApiKey("ak_demo"), ApiKeyUtil.hashApiKey("ak_demo"));
    }

    @Test
    void configuredPkcs8PrivateKeySharesSamePublicKeyAcrossReplicas() throws Exception {
        KeyPairGenerator gen = KeyPairGenerator.getInstance("RSA");
        gen.initialize(2048);
        KeyPair pair = gen.generateKeyPair();
        String pemPrivate = "-----BEGIN PRIVATE KEY-----\n"
                + Base64.getEncoder().encodeToString(pair.getPrivate().getEncoded())
                + "\n-----END PRIVATE KEY-----";
        String expectedPublic = Base64.getEncoder().encodeToString(pair.getPublic().getEncoded());

        MockEnvironment env = new MockEnvironment()
                .withProperty("sa-token.jwt-secret-key", "test-jwt-secret")
                .withProperty("ontomato.auth.salt", "test-salt-shared")
                .withProperty("ontomato.auth.rsa-private-key", pemPrivate);
        EnterpriseAuthCrypto replicaA = new EnterpriseAuthCrypto(env);
        EnterpriseAuthCrypto replicaB = new EnterpriseAuthCrypto(env);

        assertEquals(expectedPublic, replicaA.publicKeyBase64());
        assertEquals(expectedPublic, replicaB.publicKeyBase64());
        String cipher = ProductionLoginCipher.encrypt("secret-pass", replicaA.publicKeyBase64());
        assertEquals("secret-pass", replicaB.decrypt(cipher));
    }

    @Test
    void ssoPublicKeyEndpointAndExpiredKeyAdviceWorkEndToEnd() throws Exception {
        EnterpriseAuthCrypto crypto = AuthCryptoTestSupport.installEphemeral();
        SSOSvc ssoSvc = mock(SSOSvc.class);
        when(ssoSvc.doLogin(any(), any(), any())).thenAnswer(inv -> {
            UserEncryptUtil.decrypt(inv.getArgument(0));
            return null;
        });
        SSOController controller = new SSOController(
                new SSOProps(), ssoSvc, mock(UserSvc.class), mock(UserPermissionSvc.class));
        MockMvc mvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new AuthExceptionAdvice())
                .build();

        mvc.perform(get("/sso/publicKey"))
                .andExpect(status().isOk())
                .andExpect(header().string("Cache-Control", "no-store"))
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data.publicKey").value(crypto.publicKeyBase64()))
                .andExpect(jsonPath("$.data.algorithm").value("RSA/ECB/PKCS1Padding"));

        EnterpriseAuthCrypto stale = EnterpriseAuthCrypto.createEphemeral("other-salt");
        String staleCipher = ProductionLoginCipher.encrypt("alice", stale.publicKeyBase64());
        mvc.perform(post("/sso/doLogin")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"loginCode\":\"" + staleCipher + "\",\"password\":\"" + staleCipher + "\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(false))
                .andExpect(jsonPath("$.code").value(409))
                .andExpect(jsonPath("$.data").value("AUTH_KEY_EXPIRED"));

        DomainSvc domainSvc = mock(DomainSvc.class);
        when(domainSvc.create(any(), any(), any(), any())).thenAnswer(inv -> {
            UserEncryptUtil.decrypt(inv.getArgument(3));
            return null;
        });
        DomainController domainController = new DomainController();
        ReflectionTestUtils.setField(domainController, "domainSvc", domainSvc);
        MockMvc domainMvc = MockMvcBuilders.standaloneSetup(domainController)
                .setControllerAdvice(new AuthExceptionAdvice())
                .build();
        domainMvc.perform(post("/domain/create")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"domainName\":\"D\",\"domainDesc\":\"\",\"adminLoginCode\":\"dadmin\",\"adminPassword\":\"" + staleCipher + "\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(false))
                .andExpect(jsonPath("$.code").value(409))
                .andExpect(jsonPath("$.data").value("AUTH_KEY_EXPIRED"));
    }
}
