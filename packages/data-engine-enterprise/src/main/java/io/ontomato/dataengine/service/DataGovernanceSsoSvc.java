package io.ontomato.dataengine.service;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.time.Duration;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

import org.springframework.stereotype.Service;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import io.ontomato.dataengine.config.DataGovernanceProps;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

/**
 * Exchanges a logged-in user for a jump address on the external data governance platform. The request is
 * signed exactly like the workbench server used to sign it: service path /api/v1/sso/tickets, an HMAC-SHA256
 * over "POST\npath\ntimestamp\nnonce\nbody" with SSO_CLIENT_SECRET, and the same headers. The external platform
 * is unchanged, so the algorithm, parameters and configuration names may not drift.
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class DataGovernanceSsoSvc {

    static final String SSO_TICKET_PATH = "/api/v1/sso/tickets";

    static final String ONTOLOGY_MODELING_ENTRY_TYPE = "ontology_modeling";

    private static final Duration TIMEOUT = Duration.ofSeconds(30);

    private static final ObjectMapper JSON = new ObjectMapper();

    private final DataGovernanceProps props;

    /** The signed-in user, as the workbench identity carried it before the move. */
    public record Requester(String userId, String loginCode, String userName, String domainName) {}

    /**
     * One signed ticket request and the platform's jump address. A failure carries the HTTP status the caller
     * should answer with; only the missing configuration has a stable code, as before.
     */
    public static class SsoException extends RuntimeException {

        private static final long serialVersionUID = 1L;

        private final int status;

        private final String code;

        SsoException(int status, String message, String code) {
            super(message);
            this.status = status;
            this.code = code;
        }

        public int status() {
            return status;
        }

        public String code() {
            return code;
        }
    }

    public String createSsoUrl(Requester identity, String targetPath, String entryType) {
        String governanceUrl = props.getUrl() == null ? "" : props.getUrl().trim();
        String clientSecret = props.getSso().getClientSecret();
        if (governanceUrl.isEmpty() || clientSecret == null || clientSecret.trim().isEmpty()) {
            log.warn("Data governance SSO is not configured: userId={}", identity.userId());
            throw new SsoException(503, "数据治理 SSO 未配置，请设置 DATA_GOVERNANCE_URL 和 SSO_CLIENT_SECRET",
                    "DATA_GOVERNANCE_SSO_NOT_CONFIGURED");
        }

        boolean ontologyModeling = ONTOLOGY_MODELING_ENTRY_TYPE.equals(entryType);
        String userId = identity.userId() == null ? "" : identity.userId();
        String loginCode = trimToNull(identity.loginCode());
        String userName = loginCode == null ? userId : loginCode;
        String displayName = trimToNull(identity.userName());
        if (displayName == null) {
            displayName = userName;
        }

        Map<String, String> body = new LinkedHashMap<>();
        body.put("provider", props.getSso().getProvider());
        body.put("external_user_id", userId);
        body.put("username", userName);
        body.put("display_name", displayName);
        body.put("email", "");
        body.put("mobile", "");
        if (ontologyModeling) {
            body.put("entry_type", ONTOLOGY_MODELING_ENTRY_TYPE);
            body.put("namespace", resolveDomainNamespace(identity.domainName()));
        } else {
            body.put("target_path", targetPath == null ? "" : targetPath);
        }

        String bodyJson;
        try {
            bodyJson = JSON.writeValueAsString(body);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Data governance SSO request body cannot be serialized", e);
        }
        long timestamp = System.currentTimeMillis() / 1000;
        String nonce = UUID.randomUUID().toString();
        String signature = sign(clientSecret, timestamp, nonce, bodyJson);
        log.info("Data governance SSO ticket request prepared: userId={}, entryType={}, namespace={}, targetPath={}",
                userId, ontologyModeling ? ONTOLOGY_MODELING_ENTRY_TYPE : "default", body.get("namespace"),
                body.get("target_path"));

        HttpResponse<String> response = sendTicketRequest(governanceUrl, bodyJson, timestamp, nonce, signature);
        if (response.statusCode() < 200 || response.statusCode() >= 300) {
            JsonNode error = parse(response.body());
            String message = error == null ? null : text(error, "message");
            if (message == null || message.isEmpty()) {
                message = "SSO ticket request failed with status " + response.statusCode();
            }
            log.warn("Data governance SSO ticket creation failed: status={}, userId={}", response.statusCode(), userId);
            throw new SsoException(response.statusCode(), message, null);
        }

        JsonNode data = parse(response.body());
        String upstreamRedirectUrl = data == null ? null : text(data.path("data"), "redirect_url");
        if (upstreamRedirectUrl == null || upstreamRedirectUrl.isEmpty()) {
            throw new SsoException(502, "数据治理平台未返回跳转地址", null);
        }
        String redirectUrl = ontologyModeling ? upstreamRedirectUrl
                : upstreamRedirectUrl.replaceFirst("^https?://[^/]+",
                        java.util.regex.Matcher.quoteReplacement(governanceUrl));
        log.info("Data governance SSO ticket created: userId={}, entryType={}, namespace={}, redirect={}", userId,
                ontologyModeling ? ONTOLOGY_MODELING_ENTRY_TYPE : "default", body.get("namespace"),
                safeUrl(redirectUrl));
        return redirectUrl;
    }

    /** The transport seam: tests answer the fixed request locally instead of reaching a governance platform. */
    HttpResponse<String> sendTicketRequest(String governanceUrl, String bodyJson, long timestamp, String nonce,
            String signature) {
        HttpRequest request = HttpRequest.newBuilder(URI.create(governanceUrl + SSO_TICKET_PATH))
                .timeout(TIMEOUT)
                .header("Content-Type", "application/json")
                .header("X-SSO-Client-Id", props.getSso().getClientId())
                .header("X-SSO-Timestamp", String.valueOf(timestamp))
                .header("X-SSO-Nonce", nonce)
                .header("X-SSO-Signature", signature)
                .POST(HttpRequest.BodyPublishers.ofString(bodyJson, StandardCharsets.UTF_8))
                .build();
        try (HttpClient http = HttpClient.newBuilder().connectTimeout(TIMEOUT).build()) {
            return http.send(request, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
        } catch (IOException e) {
            throw new SsoException(502, "数据治理平台请求失败", null);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new SsoException(502, "数据治理平台请求被中断", null);
        }
    }

    /** HMAC-SHA256 over the canonical request text, lowercase hex, as the external platform verifies it. */
    static String sign(String clientSecret, long timestamp, String nonce, String bodyJson) {
        String signText = String.join("\n", "POST", SSO_TICKET_PATH, String.valueOf(timestamp), nonce, bodyJson);
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(clientSecret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return HexFormat.of().formatHex(mac.doFinal(signText.getBytes(StandardCharsets.UTF_8)));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("Data governance SSO request cannot be signed", e);
        }
    }

    private static String resolveDomainNamespace(String domainName) {
        String namespace = domainName == null ? "" : domainName.trim();
        if (namespace.isEmpty()) {
            throw new SsoException(400, "当前登录域缺少域名称，不能继续跳转", null);
        }
        return namespace;
    }

    private static String trimToNull(String value) {
        if (value == null) {
            return null;
        }
        String trimmed = value.trim();
        return trimmed.isEmpty() ? null : trimmed;
    }

    private static JsonNode parse(String body) {
        if (body == null || body.isBlank()) {
            return null;
        }
        try {
            return JSON.readTree(body);
        } catch (IOException e) {
            return null;
        }
    }

    private static String text(JsonNode node, String field) {
        if (node == null) {
            return null;
        }
        JsonNode value = node.get(field);
        return value != null && value.isTextual() ? value.asText() : null;
    }

    /** A redirect URL can carry the one-time ticket in its query; only origin and path may be logged. */
    private static String safeUrl(String value) {
        try {
            URI uri = URI.create(value);
            return uri.getScheme() + "://" + uri.getAuthority() + (uri.getPath() == null ? "" : uri.getPath());
        } catch (IllegalArgumentException e) {
            return "[invalid-url]";
        }
    }
}
