package io.ontomato.dataengine.core.utils;

import io.ontomato.dataengine.core.exception.ServiceException;
import com.alibaba.fastjson2.JSONObject;
import java.security.KeyFactory;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.security.spec.MGF1ParameterSpec;
import java.security.spec.X509EncodedKeySpec;
import java.util.Arrays;
import java.util.Base64;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.OAEPParameterSpec;
import javax.crypto.spec.PSource;
import javax.crypto.spec.SecretKeySpec;

import cn.hutool.core.util.CharsetUtil;
import cn.hutool.crypto.asymmetric.KeyType;
import cn.hutool.crypto.asymmetric.RSA;

/**
 * Public-key encryption for outbound login requests using a target instance's RSA public key.
 * A null private key must not be sent through a helper that substitutes a default key pair.
 */
public final class ProductionLoginCipher {
    private static final SecureRandom RANDOM = new SecureRandom();

    private ProductionLoginCipher() {
    }

    public static JSONObject envelope(String user, String password, String challenge, String publicKey) {
        byte[] key = new byte[32];
        byte[] iv = new byte[12];
        RANDOM.nextBytes(key);
        RANDOM.nextBytes(iv);
        try {
            var base64 = Base64.getEncoder();
            String normalized = publicKey.replace("-----BEGIN PUBLIC KEY-----", "")
                    .replace("-----END PUBLIC KEY-----", "").replaceAll("\\s+", "");
            var rsaKey = KeyFactory.getInstance("RSA").generatePublic(
                    new X509EncodedKeySpec(Base64.getDecoder().decode(normalized)));
            Cipher wrap = Cipher.getInstance("RSA/ECB/OAEPPadding");
            wrap.init(Cipher.ENCRYPT_MODE, rsaKey,
                    new OAEPParameterSpec("SHA-256", "MGF1", MGF1ParameterSpec.SHA256, PSource.PSpecified.DEFAULT));
            Cipher seal = Cipher.getInstance("AES/GCM/NoPadding");
            seal.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, iv));
            byte[] content = JSONObject.of("challenge", challenge, "loginCode", user, "password", password)
                    .toJSONString().getBytes(StandardCharsets.UTF_8);
            return JSONObject.of("envelope", JSONObject.of("wrappedKey", base64.encodeToString(wrap.doFinal(key)),
                    "iv", base64.encodeToString(iv), "contents", base64.encodeToString(seal.doFinal(content))));
        } catch (Exception invalid) {
            throw new ServiceException("Could not encrypt the production login request");
        } finally {
            Arrays.fill(key, (byte) 0);
        }
    }

    public static String encrypt(String source, String publicKey) {
        if (publicKey == null || publicKey.isBlank()) {
            throw new ServiceException("Login public key is required");
        }
        try {
            String normalized = publicKey
                    .replace("-----BEGIN PUBLIC KEY-----", "")
                    .replace("-----END PUBLIC KEY-----", "")
                    .replaceAll("\\s+", "");
            RSA rsa = new RSA(null, normalized);
            return rsa.encryptBase64(source, CharsetUtil.CHARSET_UTF_8, KeyType.PublicKey);
        } catch (Exception e) {
            throw new ServiceException("Invalid username or password!");
        }
    }
}
