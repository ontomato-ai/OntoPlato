package io.ontomato.dataengine.controller.sys;

import java.io.IOException;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

import org.springframework.http.CacheControl;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.VerifiedExternalIdentity;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginSigner;
import io.ontomato.dataengine.service.sys.SSOSvc;
import jakarta.servlet.http.HttpServletRequest;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

/**
 * 跳转登录插件向平台申报已验证身份、换取一次性登录票据的内部接口（POST /internal/identity-plugins/{pluginId}/assertions）。
 *
 * <p>仅在内部网络可达（网关对 /internal/* 外网返回 404），强制执行每插件独立密钥 HMAC-SHA256 签名 + 300s 窗口 + Nonce 防重放校验，
 * 且强制校验 redirect 仅限站内相对路径；内置 superAdmin 与域内置管理员一律拒签。
 */
@Slf4j
@RestController
@Owned
@RequiredArgsConstructor
public class IdentityPluginAssertionController {

    public static final String PATH_TEMPLATE = "/internal/identity-plugins/{pluginId}/assertions";
    private static final ObjectMapper JSON = new ObjectMapper();

    private final IdentityPluginRegistry registry;
    private final IdentityPluginSigner signer;
    private final SSOSvc ssoSvc;

    @PostMapping(value = PATH_TEMPLATE, produces = MediaType.APPLICATION_JSON_VALUE)
    public ResponseEntity<Map<String, Object>> assertIdentity(
            @PathVariable("pluginId") String pluginId,
            @RequestHeader(value = IdentityPluginContract.HEADER_CONTRACT_VERSION, required = false) String contractVersion,
            @RequestHeader(value = IdentityPluginContract.HEADER_PLUGIN_ID, required = false) String headerPluginId,
            @RequestHeader(value = IdentityPluginContract.HEADER_TIMESTAMP, required = false) String timestamp,
            @RequestHeader(value = IdentityPluginContract.HEADER_NONCE, required = false) String nonce,
            @RequestHeader(value = IdentityPluginContract.HEADER_SIGNATURE, required = false) String signature,
            @RequestBody(required = false) byte[] rawBody,
            HttpServletRequest request) {

        IdentityPluginConfig plugin = registry.find(pluginId).orElse(null);
        if (plugin == null) {
            return errorResponse(404, "PLUGIN_NOT_FOUND", "Identity plugin not found: " + pluginId, false, false);
        }
        if (!plugin.allows(Capability.REDIRECT)) {
            return errorResponse(403, "CAPABILITY_DISABLED",
                    "Identity plugin [" + pluginId + "] is not authorized for redirect login", false, false);
        }

        byte[] bodyBytes = rawBody == null ? new byte[0] : rawBody;
        String pathAndQuery = "/internal/identity-plugins/" + pluginId + "/assertions";
        String qs = request == null ? null : request.getQueryString();
        if (qs != null && !qs.isEmpty()) {
            pathAndQuery = pathAndQuery + "?" + qs;
        }

        try {
            signer.verifyIncoming(pluginId, plugin.sharedSecret(), "POST", pathAndQuery, bodyBytes,
                    contractVersion, headerPluginId, timestamp, nonce, signature);
        } catch (IdentityPluginException e) {
            log.warn("Rejected identity plugin assertion signature: pluginId={}, code={}", pluginId, e.errorCode());
            return errorResponse(e.httpStatus(), e.errorCode(), e.getMessage(), e.retryable(), false);
        }

        AssertionPayload payload;
        try {
            payload = parsePayload(bodyBytes);
        } catch (IdentityPluginException e) {
            return errorResponse(e.httpStatus(), e.errorCode(), e.getMessage(), false, false);
        }

        try {
            SSOSvc.PluginTicketIssueResult issued = ssoSvc.issuePluginLoginTicket(
                    payload.identity(), pluginId, payload.domainHint());
            String callbackUrl = buildCallbackUrl(registry.publicBasePath(), issued.ticket(), payload.redirect());
            log.info("Issued login ticket for identity plugin assertion: pluginId={}, loginCode={}, requestId={}, domainSelection={}",
                    pluginId, payload.identity().loginCode(), payload.requestId(), issued.requiresDomainSelection());

            Map<String, Object> body = new LinkedHashMap<>();
            body.put("contractVersion", IdentityPluginContract.CONTRACT_VERSION);
            body.put("status", "ticket_issued");
            body.put("ticket", issued.ticket());
            body.put("callbackUrl", callbackUrl);
            body.put("expiresInSeconds", issued.expiresInSeconds());
            return ResponseEntity.ok()
                    .cacheControl(CacheControl.noStore())
                    .body(body);
        } catch (IdentityPluginException e) {
            log.info("Refused identity plugin assertion: pluginId={}, loginCode={}, requestId={}, code={}",
                    pluginId, payload.identity().loginCode(), payload.requestId(), e.errorCode());
            return errorResponse(e.httpStatus(), e.errorCode(), e.getMessage(), e.retryable(), true);
        }
    }

    private AssertionPayload parsePayload(byte[] bodyBytes) {
        if (bodyBytes.length == 0) {
            throw new IdentityPluginException(400, "INVALID_REQUEST", "Request body is required", false);
        }
        JsonNode root;
        try {
            root = JSON.readTree(bodyBytes);
        } catch (IOException e) {
            throw new IdentityPluginException(400, "INVALID_REQUEST", "Malformed JSON body", false);
        }
        if (root == null || !root.isObject()) {
            throw new IdentityPluginException(400, "INVALID_REQUEST", "Request body must be a JSON object", false);
        }
        String bodyVersion = textOrNull(root, "contractVersion");
        if (!IdentityPluginContract.CONTRACT_VERSION.equals(bodyVersion)) {
            throw new IdentityPluginException(400, "INVALID_REQUEST",
                    "Body contractVersion must be " + IdentityPluginContract.CONTRACT_VERSION, false);
        }
        String requestId = textOrNull(root, "requestId");
        JsonNode idNode = root.get("identity");
        if (idNode == null || !idNode.isObject()) {
            throw new IdentityPluginException(400, "INVALID_REQUEST", "identity object is required", false);
        }
        String loginCode = trimOrNull(textOrNull(idNode, "loginCode"));
        if (loginCode == null) {
            throw new IdentityPluginException(400, "INVALID_REQUEST", "identity.loginCode is required", false);
        }
        String domainHint = trimOrNull(textOrNull(root, "domainHint"));
        String redirect = trimOrNull(textOrNull(root, "redirect"));
        if (redirect != null && !IdentityPluginContract.isSafeRelativeRedirect(redirect)) {
            throw new IdentityPluginException(400, "INVALID_REQUEST",
                    "redirect must be a same-site relative path starting with '/'", false);
        }
        VerifiedExternalIdentity identity = new VerifiedExternalIdentity(
                loginCode,
                trimOrNull(textOrNull(idNode, "userName")),
                trimOrNull(textOrNull(idNode, "email")),
                trimOrNull(textOrNull(idNode, "mobileNumber")),
                trimOrNull(textOrNull(idNode, "imsAddress")),
                trimOrNull(textOrNull(idNode, "notes")));
        return new AssertionPayload(requestId, identity, domainHint, redirect);
    }

    private ResponseEntity<Map<String, Object>> errorResponse(int status, String code, String message,
            boolean retryable, boolean includeCallbackUrl) {
        Map<String, Object> error = new LinkedHashMap<>();
        error.put("code", code);
        error.put("message", message);
        error.put("retryable", retryable);

        Map<String, Object> body = new LinkedHashMap<>();
        body.put("contractVersion", IdentityPluginContract.CONTRACT_VERSION);
        body.put("error", error);
        if (includeCallbackUrl) {
            body.put("errorCallbackUrl", registry.publicBasePath() + "/#/auth/callback?errorCode="
                    + URLEncoder.encode(code, StandardCharsets.UTF_8));
        }
        return ResponseEntity.status(status)
                .cacheControl(CacheControl.noStore())
                .body(body);
    }

    private static String buildCallbackUrl(String basePath, String ticket, String redirect) {
        StringBuilder sb = new StringBuilder();
        sb.append(basePath).append("/#/auth/callback?ticket=")
                .append(URLEncoder.encode(ticket, StandardCharsets.UTF_8));
        if (redirect != null) {
            sb.append("&redirect=").append(URLEncoder.encode(redirect, StandardCharsets.UTF_8));
        }
        return sb.toString();
    }

    private static String textOrNull(JsonNode node, String field) {
        if (node == null) return null;
        JsonNode value = node.get(field);
        return value != null && value.isTextual() ? value.asText() : null;
    }

    private static String trimOrNull(String value) {
        if (value == null) return null;
        String trimmed = value.trim();
        return trimmed.isEmpty() ? null : trimmed;
    }

    private record AssertionPayload(
            String requestId,
            VerifiedExternalIdentity identity,
            String domainHint,
            String redirect) {}
}
