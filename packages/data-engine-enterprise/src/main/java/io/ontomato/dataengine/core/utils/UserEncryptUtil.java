package io.ontomato.dataengine.core.utils;

/**
 * Facade delegating login/password transport RSA encryption and salted password hashing
 * to {@link EnterpriseAuthCrypto}. Holds no hardcoded cryptographic material.
 */
public class UserEncryptUtil {

    private UserEncryptUtil() {
    }

    /**
     * Decrypts a Base64 RSA ciphertext produced with the active instance public key.
     *
     * @param ciphertext Base64 ciphertext
     * @return decrypted UTF-8 plaintext
     */
    public static String decrypt(String ciphertext) {
        return EnterpriseAuthCrypto.current().decrypt(ciphertext);
    }

    /**
     * Encrypts plaintext with the active instance RSA public key.
     *
     * @param source UTF-8 plaintext
     * @return Base64 ciphertext
     */
    public static String encrypt(String source) {
        return EnterpriseAuthCrypto.current().encrypt(source);
    }

    /**
     * Returns the active X.509 SPKI RSA public key encoded as Base64.
     */
    public static String publicKeyBase64() {
        return EnterpriseAuthCrypto.current().publicKeyBase64();
    }

    /**
     * Computes the persisted salted password digest.
     *
     * @param source plaintext password
     * @return hex SHA-256 digest
     */
    public static String dbPasswdEnc(String source) {
        return EnterpriseAuthCrypto.current().hashPassword(source);
    }
}
