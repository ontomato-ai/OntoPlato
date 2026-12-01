package io.ontomato.dataengine.core.utils;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

class ProductionLoginCipherTest {

    @AfterEach
    void tearDown() {
        EnterpriseAuthCrypto.clearActive();
    }

    @Test
    void outboundPublicCipherDecryptsWithTheActiveEnterpriseLoginKey() {
        EnterpriseAuthCrypto crypto = AuthCryptoTestSupport.installEphemeral();
        String plain = "production-login";
        assertEquals(plain, UserEncryptUtil.decrypt(ProductionLoginCipher.encrypt(plain, crypto.publicKeyBase64())));
    }
}
