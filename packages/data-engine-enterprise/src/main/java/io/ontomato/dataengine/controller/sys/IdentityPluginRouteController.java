package io.ontomato.dataengine.controller.sys;

import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginManifestCache;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginManifestCache.HealthStatus;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;

/**
 * 网关 auth_request 内部子请求仲裁入口（GET /internal/identity-plugins/route）。
 *
 * <p>仅对已登记、已启用且授权 redirect 能力的身份插件返回 204 并给出受限转发头（强制锁定在插件 /v1/redirect/* 前缀，
 * 并通过 X-Identity-Plugin-Cookie-Path 由网关限制插件 Cookie 作用域）；其余一律返回 403（避免 Nginx auth_request 将 404 转为 500）。
 */
@RestController
@Owned
public class IdentityPluginRouteController {

    public static final String PATH = "/internal/identity-plugins/route";
    public static final String HEADER_REQUEST_URI = "X-Identity-Plugin-Request-Uri";
    public static final String HEADER_FORWARDED_PREFIX = "X-Forwarded-Prefix";
    public static final String HEADER_UPSTREAM = "X-Identity-Plugin-Upstream";
    public static final String HEADER_PROXY_PATH = "X-Identity-Plugin-Proxy-Path";
    public static final String HEADER_PREFIX = "X-Identity-Plugin-Prefix";
    public static final String HEADER_COOKIE_PATH = "X-Identity-Plugin-Cookie-Path";

    private final IdentityPluginRegistry registry;
    private final IdentityPluginManifestCache manifestCache;

    @Autowired
    public IdentityPluginRouteController(IdentityPluginRegistry registry, IdentityPluginManifestCache manifestCache) {
        this.registry = registry;
        this.manifestCache = manifestCache;
    }

    @GetMapping(PATH)
    public ResponseEntity<Void> route(
            @RequestHeader(value = HEADER_REQUEST_URI, required = false) String requestUri,
            @RequestHeader(value = HEADER_FORWARDED_PREFIX, defaultValue = "") String rawPrefix) {
        if (requestUri == null || requestUri.isBlank()) {
            return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
        }
        String prefix = normalizePrefix(rawPrefix);
        int queryIdx = requestUri.indexOf('?');
        String path = queryIdx >= 0 ? requestUri.substring(0, queryIdx) : requestUri;
        String query = queryIdx >= 0 ? requestUri.substring(queryIdx) : "";

        String start = prefix + "/identity-plugins/";
        if (!path.startsWith(start)) {
            return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
        }
        String rest = path.substring(start.length());
        String[] parts = rest.split("/", 2);
        String pluginId = parts[0];
        if (!IdentityPluginContract.PLUGIN_ID_PATTERN.matcher(pluginId).matches()) {
            return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
        }
        String tail = parts.length == 2 ? parts[1] : "";
        if (!isSafeTail(tail) || hasControlChars(query)) {
            return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
        }

        IdentityPluginConfig plugin = registry.find(pluginId).orElse(null);
        if (plugin == null || !plugin.allows(Capability.REDIRECT)) {
            return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
        }
        if (manifestCache != null) {
            var state = manifestCache.getState(pluginId).orElse(null);
            if (state != null && state.status() == HealthStatus.INCOMPATIBLE) {
                return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
            }
        }

        String publicPluginPrefix = prefix + "/identity-plugins/" + pluginId;
        String proxyPath = "/v1/redirect/" + tail + query;
        return ResponseEntity.noContent()
                .header(HEADER_UPSTREAM, plugin.baseUrl())
                .header(HEADER_PROXY_PATH, proxyPath)
                .header(HEADER_PREFIX, publicPluginPrefix)
                .header(HEADER_COOKIE_PATH, publicPluginPrefix + "/")
                .build();
    }

    private static boolean isSafeTail(String tail) {
        if (tail.isEmpty()) {
            return true;
        }
        String lower = tail.toLowerCase(Locale.ROOT);
        if (lower.contains("%2e") || lower.contains("%2f") || lower.contains("%5c") || tail.indexOf('\\') >= 0) {
            return false;
        }
        if (hasControlChars(tail)) {
            return false;
        }
        String decoded;
        try {
            decoded = URLDecoder.decode(tail.replace("+", "%2B"), StandardCharsets.UTF_8);
        } catch (IllegalArgumentException e) {
            return false;
        }
        if (decoded.indexOf('\\') >= 0 || hasControlChars(decoded)) {
            return false;
        }
        for (String seg : decoded.split("/")) {
            if (".".equals(seg) || "..".equals(seg)) {
                return false;
            }
        }
        return true;
    }

    private static boolean hasControlChars(String value) {
        if (value == null || value.isEmpty()) {
            return false;
        }
        for (int i = 0; i < value.length(); i++) {
            char ch = value.charAt(i);
            if (ch < 0x20 || ch == 0x7f) {
                return true;
            }
        }
        return false;
    }

    private static String normalizePrefix(String raw) {
        if (raw == null || raw.isBlank()) {
            return "";
        }
        String trimmed = raw.trim();
        while (trimmed.endsWith("/")) {
            trimmed = trimmed.substring(0, trimmed.length() - 1);
        }
        return trimmed;
    }
}
