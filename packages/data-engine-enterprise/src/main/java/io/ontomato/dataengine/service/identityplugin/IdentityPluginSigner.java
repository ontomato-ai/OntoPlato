package io.ontomato.dataengine.service.identityplugin;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Clock;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.IdentityPluginException;

/**
 * 平台与身份插件之间的双向 HMAC-SHA256 签名、时间窗与按插件分桶 Nonce 防重放校验器。
 */
@Component
public class IdentityPluginSigner {

    public static final long MAX_CLOCK_SKEW_SECONDS = 300L;
    private static final int MAX_NONCES_PER_PLUGIN = 10_000;
    private static final String SIGNATURE_PREFIX = "v1=";

    private final Clock clock;
    private final SecureRandom random = new SecureRandom();
    private final ConcurrentHashMap<String, ConcurrentHashMap<String, Long>> seenNonces = new ConcurrentHashMap<>();

    @Autowired
    public IdentityPluginSigner() {
        this(Clock.systemUTC());
    }

    public IdentityPluginSigner(Clock clock) {
        this.clock = clock;
    }

    /** 生成 Platform -> Plugin 出站请求的 5 个标准签名头。 */
    public Map<String, String> signHeaders(String pluginId, String sharedSecret,
            String method, String pathAndQuery, byte[] bodyBytes) {
        long timestamp = clock.instant().getEpochSecond();
        String nonce = generateNonce();
        String signature = SIGNATURE_PREFIX + computeSignature(
                sharedSecret, method, pathAndQuery, pluginId, timestamp, nonce, bodyBytes);
        Map<String, String> headers = new LinkedHashMap<>();
        headers.put(IdentityPluginContract.HEADER_CONTRACT_VERSION, IdentityPluginContract.CONTRACT_VERSION);
        headers.put(IdentityPluginContract.HEADER_PLUGIN_ID, pluginId);
        headers.put(IdentityPluginContract.HEADER_TIMESTAMP, String.valueOf(timestamp));
        headers.put(IdentityPluginContract.HEADER_NONCE, nonce);
        headers.put(IdentityPluginContract.HEADER_SIGNATURE, signature);
        return headers;
    }

    /**
     * 校验 Plugin -> Platform 入站请求（如身份申报 assertions）：
     * 严格按契约版本 -> 插件 ID -> 时间窗 -> 签名常量时间比对 -> Nonce 防重放顺序校验，
     * 避免未验签请求污染 Nonce 缓存。
     */
    public void verifyIncoming(String expectedPluginId, String sharedSecret,
            String method, String pathAndQuery, byte[] bodyBytes,
            String contractVersion, String headerPluginId,
            String timestampHeader, String nonce, String signatureHeader) {
        if (!IdentityPluginContract.CONTRACT_VERSION.equals(contractVersion)) {
            throw new IdentityPluginException(400, "INVALID_REQUEST",
                    "Unsupported or missing contract version header", false);
        }
        if (headerPluginId == null || !headerPluginId.equals(expectedPluginId)) {
            throw new IdentityPluginException(401, "AUTH_SIGNATURE_INVALID",
                    "Plugin ID header mismatch", false);
        }
        if (timestampHeader == null || timestampHeader.isBlank()) {
            throw new IdentityPluginException(401, "AUTH_TIMESTAMP_SKEW",
                    "Missing timestamp header", false);
        }
        long timestamp;
        try {
            timestamp = Long.parseLong(timestampHeader.trim());
        } catch (NumberFormatException e) {
            throw new IdentityPluginException(401, "AUTH_TIMESTAMP_SKEW",
                    "Invalid timestamp header", false);
        }
        long now = clock.instant().getEpochSecond();
        if (Math.abs(now - timestamp) > MAX_CLOCK_SKEW_SECONDS) {
            throw new IdentityPluginException(401, "AUTH_TIMESTAMP_SKEW",
                    "Request timestamp outside allowed 300s window", false);
        }
        if (nonce == null || nonce.length() < 8 || nonce.length() > 128 || nonce.isBlank()) {
            throw new IdentityPluginException(401, "AUTH_SIGNATURE_INVALID",
                    "Invalid or missing nonce header", false);
        }
        if (signatureHeader == null || !signatureHeader.startsWith(SIGNATURE_PREFIX)) {
            throw new IdentityPluginException(401, "AUTH_SIGNATURE_INVALID",
                    "Missing or malformed signature header", false);
        }
        String suppliedHex = signatureHeader.substring(SIGNATURE_PREFIX.length());
        String expectedHex = computeSignature(
                sharedSecret, method, pathAndQuery, expectedPluginId, timestamp, nonce, bodyBytes);
        if (!MessageDigest.isEqual(
                expectedHex.getBytes(StandardCharsets.UTF_8),
                suppliedHex.getBytes(StandardCharsets.UTF_8))) {
            throw new IdentityPluginException(401, "AUTH_SIGNATURE_INVALID",
                    "Invalid request signature", false);
        }
        recordNonceOrReject(expectedPluginId, nonce, now);
    }

    static String computeSignature(String sharedSecret, String method, String pathAndQuery,
            String pluginId, long timestamp, String nonce, byte[] bodyBytes) {
        String canonical = canonicalString(method, pathAndQuery, pluginId, timestamp, nonce, bodyBytes);
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(sharedSecret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return HexFormat.of().formatHex(mac.doFinal(canonical.getBytes(StandardCharsets.UTF_8)));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("Unable to compute HMAC-SHA256 signature", e);
        }
    }

    static String canonicalString(String method, String pathAndQuery, String pluginId,
            long timestamp, String nonce, byte[] bodyBytes) {
        return String.join("\n",
                method.toUpperCase(),
                pathAndQuery,
                pluginId,
                String.valueOf(timestamp),
                nonce,
                sha256Hex(bodyBytes == null ? new byte[0] : bodyBytes));
    }

    static String sha256Hex(byte[] bytes) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(digest.digest(bytes));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }

    private void recordNonceOrReject(String pluginId, String nonce, long nowSeconds) {
        ConcurrentHashMap<String, Long> bucket = seenNonces.computeIfAbsent(pluginId, k -> new ConcurrentHashMap<>());
        long cutoff = nowSeconds - MAX_CLOCK_SKEW_SECONDS;
        if (bucket.size() >= MAX_NONCES_PER_PLUGIN) {
            bucket.entrySet().removeIf(entry -> entry.getValue() < cutoff);
        }
        Long previous = bucket.putIfAbsent(nonce, nowSeconds);
        if (previous != null) {
            if (previous >= cutoff) {
                throw new IdentityPluginException(401, "AUTH_NONCE_REPLAYED",
                        "Request nonce has already been used", false);
            }
            if (!bucket.replace(nonce, previous, nowSeconds)) {
                throw new IdentityPluginException(401, "AUTH_NONCE_REPLAYED",
                        "Request nonce has already been used", false);
            }
        }
    }

    private String generateNonce() {
        byte[] bytes = new byte[16];
        random.nextBytes(bytes);
        return HexFormat.of().formatHex(bytes);
    }
}
