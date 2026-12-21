package io.ontomato.dataengine.core.utils;

import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.PrivateKey;
import java.security.PublicKey;
import java.security.SecureRandom;
import java.security.interfaces.RSAPrivateCrtKey;
import java.security.spec.PKCS8EncodedKeySpec;
import java.security.spec.RSAPublicKeySpec;
import java.security.spec.MGF1ParameterSpec;
import java.util.Base64;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.OAEPParameterSpec;
import javax.crypto.spec.PSource;
import javax.crypto.spec.SecretKeySpec;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

import cn.hutool.crypto.digest.DigestUtil;
import lombok.extern.slf4j.Slf4j;

/**
 * Single owner of authentication cryptographic material:
 * <ul>
 *   <li>Validates required {@code SA_TOKEN_JWT_SECRET} and {@code ONTOMATO_AUTH_SALT} at startup (fail-fast, never logging values).</li>
 *   <li>Owns the shared password and API Key hashing salt ({@code SHA-256(plain + "_" + salt)}).</li>
 *   <li>Generates an ephemeral in-memory RSA-2048 key pair per process startup for login/password transport encryption,
 *       or loads {@code ONTOMATO_AUTH_RSA_PRIVATE_KEY} when multiple replicas must share one key pair.</li>
 * </ul>
 */
@Slf4j
@Component
public class AuthCrypto {

    public static final String RSA_ALGORITHM = "RSA/ECB/PKCS1Padding";
    private static final int GENERATED_RSA_BITS = 2048;

    private static volatile AuthCrypto active;

    private final String salt;
    private final PrivateKey privateKey;
    private final PublicKey publicKey;
    private final String publicKeyBase64;

    @Autowired
    public AuthCrypto(Environment environment) {
        String jwtSecret = trimToNull(environment.getProperty("sa-token.jwt-secret-key"));
        if (jwtSecret == null) {
            throw new IllegalStateException(
                    "Missing required SA_TOKEN_JWT_SECRET (sa-token.jwt-secret-key); run deployment configuration preparation first");
        }
        String configuredSalt = trimToNull(environment.getProperty("ontomato.auth.salt"));
        if (configuredSalt == null) {
            throw new IllegalStateException(
                    "Missing required ONTOMATO_AUTH_SALT (ontomato.auth.salt); run deployment configuration preparation first");
        }
        String configuredRsaPrivateKey = trimToNull(environment.getProperty("ontomato.auth.rsa-private-key"));
        KeyPair keyPair = configuredRsaPrivateKey != null
                ? loadRsaKeyPairFromPkcs8(configuredRsaPrivateKey)
                : generateEphemeralRsaKeyPair();
        this.salt = configuredSalt;
        this.privateKey = keyPair.getPrivate();
        this.publicKey = keyPair.getPublic();
        this.publicKeyBase64 = Base64.getEncoder().encodeToString(this.publicKey.getEncoded());
        active = this;
        log.info("Auth crypto initialized (rsaMode={}, keyBits={})",
                configuredRsaPrivateKey != null ? "configured" : "ephemeral-in-memory",
                ((RSAPrivateCrtKey) this.privateKey).getModulus().bitLength());
    }

    private AuthCrypto(String salt, KeyPair keyPair) {
        this.salt = salt;
        this.privateKey = keyPair.getPrivate();
        this.publicKey = keyPair.getPublic();
        this.publicKeyBase64 = Base64.getEncoder().encodeToString(this.publicKey.getEncoded());
    }

    /** Creates an isolated in-memory instance with an ephemeral RSA-2048 key pair (intended for unit tests). */
    public static AuthCrypto createEphemeral(String salt) {
        String normalized = trimToNull(salt);
        if (normalized == null) {
            throw new IllegalArgumentException("salt must not be blank");
        }
        return new AuthCrypto(normalized, generateEphemeralRsaKeyPair());
    }

    /** Registers an instance as the active process holder (intended for unit tests). */
    public static AuthCrypto install(AuthCrypto instance) {
        if (instance == null) {
            throw new IllegalArgumentException("instance must not be null");
        }
        active = instance;
        return instance;
    }

    /** Clears the active holder (intended for unit test teardown). */
    public static void clearActive() {
        active = null;
    }

    public static boolean isInitialized() {
        return active != null;
    }

    public static AuthCrypto current() {
        AuthCrypto holder = active;
        if (holder == null) {
            throw new IllegalStateException("AuthCrypto is not initialized");
        }
        return holder;
    }

    public String publicKeyBase64() {
        return publicKeyBase64;
    }

    public String decrypt(String ciphertext) {
        if (ciphertext == null || ciphertext.isBlank()) {
            throw new LoginCipherDecryptException(new IllegalArgumentException("ciphertext is empty"));
        }
        try {
            byte[] encryptedBytes = Base64.getDecoder().decode(ciphertext.trim());
            Cipher cipher = Cipher.getInstance(RSA_ALGORITHM);
            cipher.init(Cipher.DECRYPT_MODE, privateKey);
            byte[] plainBytes = cipher.doFinal(encryptedBytes);
            return new String(plainBytes, StandardCharsets.UTF_8);
        } catch (Exception e) {
            throw new LoginCipherDecryptException(e);
        }
    }

    public String encrypt(String plaintext) {
        if (plaintext == null) {
            throw new IllegalArgumentException("plaintext must not be null");
        }
        try {
            Cipher cipher = Cipher.getInstance(RSA_ALGORITHM);
            cipher.init(Cipher.ENCRYPT_MODE, publicKey);
            byte[] encryptedBytes = cipher.doFinal(plaintext.getBytes(StandardCharsets.UTF_8));
            return Base64.getEncoder().encodeToString(encryptedBytes);
        } catch (Exception e) {
            throw new IllegalStateException("Failed to encrypt payload with active RSA public key", e);
        }
    }

    /** Opens the authenticated login envelope produced by the browser's Web Crypto API. */
    public byte[] openLoginEnvelope(String wrappedKey, String iv, String contents) {
        try {
            var base64 = Base64.getDecoder();
            if (iv.length() != 16 || wrappedKey.length() > 2048 || contents.length() > 8192) {
                throw new IllegalArgumentException("Invalid login envelope");
            }
            byte[] nonce = base64.decode(iv);
            if (nonce.length != 12) throw new IllegalArgumentException("Invalid login envelope");
            Cipher wrapping = Cipher.getInstance("RSA/ECB/OAEPPadding");
            wrapping.init(Cipher.DECRYPT_MODE, privateKey,
                    new OAEPParameterSpec("SHA-256", "MGF1", MGF1ParameterSpec.SHA256, PSource.PSpecified.DEFAULT));
            byte[] key = wrapping.doFinal(base64.decode(wrappedKey));
            try {
                if (key.length != 32) throw new IllegalArgumentException("Invalid login envelope key");
                Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
                cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, nonce));
                return cipher.doFinal(base64.decode(contents));
            } finally {
                java.util.Arrays.fill(key, (byte) 0);
            }
        } catch (Exception invalid) {
            throw new LoginCipherDecryptException(invalid);
        }
    }

    public String hashPassword(String plaintext) {
        return DigestUtil.sha256Hex(plaintext + "_" + salt);
    }

    public String hashApiKey(String rawKey) {
        return DigestUtil.sha256Hex(rawKey + "_" + salt);
    }

    private static KeyPair generateEphemeralRsaKeyPair() {
        try {
            KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA");
            generator.initialize(GENERATED_RSA_BITS, new SecureRandom());
            return generator.generateKeyPair();
        } catch (Exception e) {
            throw new IllegalStateException("Failed to generate in-memory RSA-2048 key pair", e);
        }
    }

    private static KeyPair loadRsaKeyPairFromPkcs8(String raw) {
        try {
            String normalized = raw
                    .replace("-----BEGIN PRIVATE KEY-----", "")
                    .replace("-----END PRIVATE KEY-----", "")
                    .replace("\\n", "")
                    .replaceAll("\\s+", "");
            byte[] der = Base64.getDecoder().decode(normalized);
            KeyFactory keyFactory = KeyFactory.getInstance("RSA");
            PrivateKey priv = keyFactory.generatePrivate(new PKCS8EncodedKeySpec(der));
            if (!(priv instanceof RSAPrivateCrtKey crt)) {
                throw new IllegalStateException("ONTOMATO_AUTH_RSA_PRIVATE_KEY must be an RSA CRT PKCS#8 private key");
            }
            PublicKey pub = keyFactory.generatePublic(new RSAPublicKeySpec(crt.getModulus(), crt.getPublicExponent()));
            return new KeyPair(pub, priv);
        } catch (IllegalStateException e) {
            throw e;
        } catch (Exception e) {
            throw new IllegalStateException(
                    "Invalid ONTOMATO_AUTH_RSA_PRIVATE_KEY: expected PKCS#8 RSA private key in Base64 or PEM format");
        }
    }

    private static String trimToNull(String value) {
        if (value == null) {
            return null;
        }
        String trimmed = value.trim();
        return trimmed.isEmpty() ? null : trimmed;
    }
}
