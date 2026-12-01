package io.ontomato.dataengine.util;

import java.security.SecureRandom;

import io.ontomato.dataengine.core.utils.EnterpriseAuthCrypto;

/**
 * API Key generation and hashing utility.
 * Hashing shares the deployment salt owned by {@link EnterpriseAuthCrypto}.
 */
public class ApiKeyUtil {

    private static final SecureRandom SECURE_RANDOM = new SecureRandom();

    /**
     * Generate a raw API Key (40 characters)
     */
    public static String generateRawKey() {
        byte[] bytes = new byte[24];
        SECURE_RANDOM.nextBytes(bytes);
        String hex = bytesToHex(bytes);
        // take the first 40 characters
        return "ak_" + hex.substring(0, 37);
    }

    /**
     * Hash the raw API Key (used for storage)
     */
    public static String hashApiKey(String rawKey) {
        return EnterpriseAuthCrypto.current().hashApiKey(rawKey);
    }

    private static String bytesToHex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            sb.append(String.format("%02x", b));
        }
        return sb.toString();
    }
}
