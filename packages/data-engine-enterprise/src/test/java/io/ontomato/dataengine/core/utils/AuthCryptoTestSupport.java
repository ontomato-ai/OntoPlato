package io.ontomato.dataengine.core.utils;

/**
 * Installs an ephemeral in-memory RSA-2048 key pair and test-only salt for unit tests
 * that exercise {@link UserEncryptUtil} and {@link ApiKeyUtil} outside a Spring context.
 */
public final class AuthCryptoTestSupport {

    public static final String TEST_SALT = "unit-test-auth-salt";

    private AuthCryptoTestSupport() {
    }

    public static EnterpriseAuthCrypto installEphemeral() {
        return EnterpriseAuthCrypto.install(EnterpriseAuthCrypto.createEphemeral(TEST_SALT));
    }

    public static EnterpriseAuthCrypto ensureInstalled() {
        return EnterpriseAuthCrypto.isInitialized() ? EnterpriseAuthCrypto.current() : installEphemeral();
    }
}
