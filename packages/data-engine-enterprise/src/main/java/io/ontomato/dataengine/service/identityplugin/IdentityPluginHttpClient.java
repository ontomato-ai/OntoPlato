package io.ontomato.dataengine.service.identityplugin;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

import org.springframework.stereotype.Component;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.AbsencePolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.ClientContext;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.DepartureMatchBy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.DirectoryManifest;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.DirectorySnapshot;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.DomainDirectorySnapshot;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.GlobalDeparture;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.ManagedScope;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.PasswordAuthResult;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.PluginIcon;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.PluginManifest;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.PluginSkipped;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.RedirectManifest;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.SnapshotMember;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.SnapshotOrganization;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.VerifiedExternalIdentity;
import lombok.extern.slf4j.Slf4j;

/**
 * 平台调用身份插件的签名 HTTP 客户端（v1 契约：自述、账密验证；密码绝不写入日志）。
 */
@Slf4j
@Component
public class IdentityPluginHttpClient {

    public static final String MANIFEST_PATH = "/v1/manifest";
    public static final String PASSWORD_AUTH_PATH = "/v1/auth/password";
    public static final String DIRECTORY_SNAPSHOT_PATH = "/v1/directory/snapshot";
    public static final int MAX_SNAPSHOT_BODY_BYTES = 20 * 1024 * 1024;

    private static final ObjectMapper JSON = new ObjectMapper();
    private final IdentityPluginSigner signer;

    public IdentityPluginHttpClient(IdentityPluginSigner signer) {
        this.signer = signer;
    }

    public PluginManifest fetchManifest(IdentityPluginConfig plugin) {
        Duration timeout = Duration.ofMillis(plugin.timeouts().manifestMs());
        HttpResponse<String> response = execute(plugin, "GET", MANIFEST_PATH, new byte[0], timeout);
        if (response.statusCode() != 200) {
            throw mapErrorResponse(plugin.id(), response);
        }
        return parseManifest(plugin.id(), response.body());
    }

    public PasswordAuthResult verifyPassword(IdentityPluginConfig plugin, String username, String password,
            ClientContext clientContext) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("contractVersion", IdentityPluginContract.CONTRACT_VERSION);
        payload.put("requestId", "req-" + UUID.randomUUID());
        payload.put("username", username);
        payload.put("password", password);
        if (clientContext != null) {
            Map<String, Object> ctx = new LinkedHashMap<>();
            if (clientContext.ip() != null) ctx.put("ip", clientContext.ip());
            if (clientContext.userAgent() != null) ctx.put("userAgent", clientContext.userAgent());
            if (clientContext.locale() != null) ctx.put("locale", clientContext.locale());
            payload.put("clientContext", ctx);
        }
        byte[] body;
        try {
            body = JSON.writeValueAsBytes(payload);
        } catch (IOException e) {
            throw new IllegalStateException("Unable to serialize password auth request", e);
        }
        Duration timeout = Duration.ofMillis(plugin.timeouts().passwordMs());
        HttpResponse<String> response = execute(plugin, "POST", PASSWORD_AUTH_PATH, body, timeout);
        if (response.statusCode() != 200) {
            throw mapErrorResponse(plugin.id(), response);
        }
        return parsePasswordAuthResult(plugin.id(), response.body());
    }

    /** 只读拉取目录快照（绝不传 mode 字段；网络失败、非 200 或契约结构不合法均抛异常中止）。 */
    public DirectorySnapshot fetchDirectorySnapshot(IdentityPluginConfig plugin, String requestId,
            Collection<String> targetDomainIds) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("contractVersion", IdentityPluginContract.CONTRACT_VERSION);
        payload.put("requestId", nonBlank(requestId, "sync-" + UUID.randomUUID()));
        payload.put("targetDomainIds", targetDomainIds == null ? List.of() : List.copyOf(targetDomainIds));
        byte[] body;
        try {
            body = JSON.writeValueAsBytes(payload);
        } catch (IOException e) {
            throw new IllegalStateException("Unable to serialize directory snapshot request", e);
        }
        Duration timeout = Duration.ofMillis(plugin.timeouts().directoryMs());
        HttpResponse<String> response = execute(plugin, "POST", DIRECTORY_SNAPSHOT_PATH, body, timeout);
        if (response.statusCode() != 200) {
            throw mapErrorResponse(plugin.id(), response);
        }
        String respBody = response.body();
        if (respBody != null && respBody.getBytes(StandardCharsets.UTF_8).length > MAX_SNAPSHOT_BODY_BYTES) {
            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                    "Directory snapshot from plugin [" + plugin.id() + "] exceeds maximum 20MB size limit", false);
        }
        return parseDirectorySnapshot(plugin.id(), respBody,
                targetDomainIds == null ? Set.of() : Set.copyOf(targetDomainIds));
    }

    private HttpResponse<String> execute(IdentityPluginConfig plugin, String method, String path,
            byte[] bodyBytes, Duration timeout) {
        Map<String, String> signedHeaders = signer.signHeaders(
                plugin.id(), plugin.sharedSecret(), method, path, bodyBytes);
        HttpRequest.Builder builder = HttpRequest.newBuilder(URI.create(plugin.baseUrl() + path))
                .timeout(timeout)
                .header("Accept", "application/json");
        signedHeaders.forEach(builder::header);
        if ("GET".equals(method)) {
            builder.GET();
        } else {
            builder.header("Content-Type", "application/json")
                    .method(method, HttpRequest.BodyPublishers.ofByteArray(bodyBytes));
        }
        return send(builder.build(), timeout, plugin.id(), path);
    }

    /** 传输接缝：单元测试可覆写本方法进行本地受控调用。 */
    protected HttpResponse<String> send(HttpRequest request, Duration timeout, String pluginId, String path) {
        try (HttpClient client = HttpClient.newBuilder().connectTimeout(timeout).build()) {
            return client.send(request, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
        } catch (IOException e) {
            log.warn("Identity plugin [{}] request {} failed: {}", pluginId, path, e.getMessage());
            throw new IdentityPluginException(502, "UPSTREAM_UNAVAILABLE",
                    "Identity plugin [" + pluginId + "] is unreachable", true, e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IdentityPluginException(502, "UPSTREAM_UNAVAILABLE",
                    "Identity plugin [" + pluginId + "] request interrupted", true, e);
        }
    }

    static PluginManifest parseManifest(String expectedPluginId, String body) {
        JsonNode root = parseJson(body, expectedPluginId);
        String contractVersion = textOrNull(root, "contractVersion");
        if (!IdentityPluginContract.CONTRACT_VERSION.equals(contractVersion)) {
            throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                    "Unsupported contractVersion [" + contractVersion + "] from plugin [" + expectedPluginId + "]", false);
        }
        String id = textOrNull(root, "id");
        if (!expectedPluginId.equals(id)) {
            throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                    "Manifest id [" + id + "] does not match registered id [" + expectedPluginId + "]", false);
        }
        String pluginVersion = nonBlank(textOrNull(root, "pluginVersion"), "0.0.0");
        Map<String, String> displayName = parseLocalizedMap(root.get("displayName"), expectedPluginId, "displayName", true);
        PluginIcon icon = parseIcon(root.get("icon"), expectedPluginId);
        JsonNode capsNode = root.get("capabilities");
        if (capsNode == null || !capsNode.isArray() || capsNode.isEmpty()) {
            throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                    "Manifest capabilities must be a non-empty array", false);
        }
        Set<Capability> capabilities = new LinkedHashSet<>();
        for (JsonNode capNode : capsNode) {
            if (!capNode.isTextual()) {
                throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                        "Manifest capability entry must be a string", false);
            }
            try {
                capabilities.add(Capability.fromWire(capNode.asText()));
            } catch (IllegalArgumentException e) {
                throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE", e.getMessage(), false);
            }
        }
        RedirectManifest redirect = null;
        if (capabilities.contains(Capability.REDIRECT)) {
            JsonNode redNode = root.get("redirect");
            if (redNode == null || !redNode.isObject()) {
                throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                        "Redirect capability requires manifest.redirect object", false);
            }
            String entryPath = textOrNull(redNode, "entryPath");
            if (!IdentityPluginContract.isValidEntryPath(entryPath)) {
                throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                        "Invalid manifest.redirect.entryPath: " + entryPath, false);
            }
            Map<String, String> buttonLabel = parseLocalizedMap(redNode.get("buttonLabel"), expectedPluginId, "redirect.buttonLabel", true);
            boolean supportsRedirectParam = redNode.path("supportsRedirectParam").asBoolean(true);
            redirect = new RedirectManifest(entryPath, buttonLabel, supportsRedirectParam);
        }
        DirectoryManifest directory = null;
        if (capabilities.contains(Capability.DIRECTORY)) {
            JsonNode dirNode = root.get("directory");
            Map<String, String> desc = dirNode != null && dirNode.isObject()
                    ? parseLocalizedMap(dirNode.get("description"), expectedPluginId, "directory.description", false)
                    : Map.of();
            directory = new DirectoryManifest(desc);
        }
        return new PluginManifest(
                contractVersion,
                pluginVersion,
                id,
                displayName,
                icon,
                Collections.unmodifiableSet(capabilities),
                redirect,
                directory);
    }

    static PasswordAuthResult parsePasswordAuthResult(String pluginId, String body) {
        JsonNode root = parseJson(body, pluginId);
        String contractVersion = textOrNull(root, "contractVersion");
        if (!IdentityPluginContract.CONTRACT_VERSION.equals(contractVersion)) {
            throw new IdentityPluginException(502, "CONTRACT_INCOMPATIBLE",
                    "Unexpected contractVersion in password auth response from [" + pluginId + "]", false);
        }
        JsonNode authNode = root.get("authenticated");
        if (authNode == null || !authNode.isBoolean()) {
            throw new IdentityPluginException(502, "BAD_PLUGIN_RESPONSE",
                    "Missing boolean authenticated field from [" + pluginId + "]", false);
        }
        if (!authNode.asBoolean()) {
            String errorCode = nonBlank(textOrNull(root, "errorCode"), "INVALID_CREDENTIALS");
            String message = textOrNull(root, "message");
            return new PasswordAuthResult(false, null, errorCode, message);
        }
        JsonNode idNode = root.get("identity");
        if (idNode == null || !idNode.isObject()) {
            throw new IdentityPluginException(502, "BAD_PLUGIN_RESPONSE",
                    "Authenticated response missing identity object from [" + pluginId + "]", false);
        }
        String loginCode = textOrNull(idNode, "loginCode");
        if (loginCode == null || loginCode.isBlank()) {
            throw new IdentityPluginException(502, "BAD_PLUGIN_RESPONSE",
                    "Authenticated response missing loginCode from [" + pluginId + "]", false);
        }
        VerifiedExternalIdentity identity = new VerifiedExternalIdentity(
                loginCode.trim(),
                trimOrNull(textOrNull(idNode, "userName")),
                trimOrNull(textOrNull(idNode, "email")),
                trimOrNull(textOrNull(idNode, "mobileNumber")),
                trimOrNull(textOrNull(idNode, "imsAddress")),
                trimOrNull(textOrNull(idNode, "notes")));
        return new PasswordAuthResult(true, identity, null, null);
    }

    private static IdentityPluginException mapErrorResponse(String pluginId, HttpResponse<String> response) {
        int status = response.statusCode();
        String code = status >= 500 ? "UPSTREAM_UNAVAILABLE" : "PLUGIN_ERROR";
        String message = "Identity plugin [" + pluginId + "] returned HTTP " + status;
        boolean retryable = status == 502 || status == 503 || status == 504;
        try {
            if (response.body() != null && !response.body().isBlank()) {
                JsonNode root = JSON.readTree(response.body());
                JsonNode err = root.get("error");
                if (err != null && err.isObject()) {
                    String errCode = textOrNull(err, "code");
                    String errMsg = textOrNull(err, "message");
                    if (errCode != null && !errCode.isBlank()) code = errCode;
                    if (errMsg != null && !errMsg.isBlank()) message = errMsg;
                    if (err.has("retryable") && err.get("retryable").isBoolean()) {
                        retryable = err.get("retryable").asBoolean();
                    }
                }
            }
        } catch (IOException ignored) {
            // 保留默认状态码映射
        }
        return new IdentityPluginException(status, code, message, retryable);
    }

    private static PluginIcon parseIcon(JsonNode node, String pluginId) {
        if (node == null || node.isNull()) {
            return new PluginIcon("builtin", "shield", null);
        }
        if (!node.isObject()) {
            throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                    "Invalid manifest.icon in plugin [" + pluginId + "]", false);
        }
        PluginIcon icon = new PluginIcon(
                textOrNull(node, "type"),
                textOrNull(node, "name"),
                textOrNull(node, "dataUrl"));
        try {
            icon.validate();
        } catch (IllegalArgumentException e) {
            throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE", e.getMessage(), false);
        }
        return icon;
    }

    private static Map<String, String> parseLocalizedMap(JsonNode node, String pluginId, String field, boolean required) {
        if (node == null || node.isNull()) {
            if (required) {
                throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                        "Missing required manifest." + field + " in plugin [" + pluginId + "]", false);
            }
            return Map.of();
        }
        if (!node.isObject()) {
            throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                    "manifest." + field + " must be a locale map in plugin [" + pluginId + "]", false);
        }
        Map<String, String> result = new LinkedHashMap<>();
        node.fields().forEachRemaining(entry -> {
            if (entry.getValue().isTextual() && !entry.getValue().asText().isBlank()) {
                result.put(entry.getKey(), entry.getValue().asText().trim());
            }
        });
        if (required && result.isEmpty()) {
            throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                    "manifest." + field + " must contain at least one non-blank translation", false);
        }
        return Collections.unmodifiableMap(result);
    }

    static DirectorySnapshot parseDirectorySnapshot(String pluginId, String body, Set<String> allowedDomainIds) {
        JsonNode root = parseJson(body, pluginId);
        String contractVersion = textOrNull(root, "contractVersion");
        if (!IdentityPluginContract.CONTRACT_VERSION.equals(contractVersion)) {
            throw new IdentityPluginException(422, "CONTRACT_INCOMPATIBLE",
                    "Unsupported contractVersion [" + contractVersion + "] in directory snapshot from [" + pluginId + "]", false);
        }
        String snapshotId = nonBlank(textOrNull(root, "snapshotId"), "snap-" + UUID.randomUUID());
        String generatedAt = trimOrNull(textOrNull(root, "generatedAt"));

        JsonNode domainsNode = root.get("domains");
        if (domainsNode == null || !domainsNode.isArray()) {
            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                    "Directory snapshot from [" + pluginId + "] must include a domains array", false);
        }
        List<DomainDirectorySnapshot> domains = new ArrayList<>();
        Set<String> seenDomains = new LinkedHashSet<>();
        for (JsonNode domainNode : domainsNode) {
            if (domainNode == null || !domainNode.isObject()) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Each domain entry in directory snapshot must be an object", false);
            }
            String domainId = trimOrNull(textOrNull(domainNode, "domainId"));
            if (domainId == null) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Directory snapshot domain entry is missing domainId", false);
            }
            if (!allowedDomainIds.isEmpty() && !allowedDomainIds.contains(domainId)) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Snapshot domainId [" + domainId + "] is outside configured targetDomainIds", false);
            }
            if (!seenDomains.add(domainId)) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Duplicate domainId [" + domainId + "] in directory snapshot", false);
            }
            ManagedScope scope = parseManagedScope(domainNode.get("managedScope"), domainId);
            List<SnapshotOrganization> organizations = parseOrganizations(domainNode.get("organizations"), domainId, scope);
            List<SnapshotMember> members = parseMembers(domainNode.get("members"), domainId, scope);
            List<PluginSkipped> domainSkipped = parseSkipped(domainNode.get("skipped"));
            domains.add(new DomainDirectorySnapshot(domainId, scope, organizations, members, domainSkipped));
        }

        List<GlobalDeparture> globalDepartures = parseGlobalDepartures(root.get("globalDepartures"));
        List<PluginSkipped> topSkipped = parseSkipped(root.get("skipped"));
        return new DirectorySnapshot(contractVersion, snapshotId, generatedAt,
                List.copyOf(domains), List.copyOf(globalDepartures), List.copyOf(topSkipped));
    }

    private static ManagedScope parseManagedScope(JsonNode node, String domainId) {
        if (node == null || !node.isObject()) {
            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                    "Domain [" + domainId + "] is missing managedScope object", false);
        }
        JsonNode rootsNode = node.get("rootOrgPaths");
        if (rootsNode == null || !rootsNode.isArray() || rootsNode.isEmpty()) {
            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                    "Domain [" + domainId + "] managedScope.rootOrgPaths must be a non-empty array", false);
        }
        List<List<String>> rootOrgPaths = new ArrayList<>();
        for (JsonNode pathNode : rootsNode) {
            rootOrgPaths.add(parsePathSegments(pathNode, true,
                    "Domain [" + domainId + "] managedScope.rootOrgPaths"));
        }
        List<String> managedAttrKeys = new ArrayList<>();
        JsonNode attrKeysNode = node.get("managedAttributeKeys");
        if (attrKeysNode != null && !attrKeysNode.isNull()) {
            if (!attrKeysNode.isArray()) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Domain [" + domainId + "] managedScope.managedAttributeKeys must be an array", false);
            }
            Set<String> dedup = new LinkedHashSet<>();
            for (JsonNode keyNode : attrKeysNode) {
                if (!keyNode.isTextual() || keyNode.asText().isBlank()) {
                    throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                            "Domain [" + domainId + "] managedAttributeKeys entries must be non-blank strings", false);
                }
                dedup.add(keyNode.asText().trim());
            }
            managedAttrKeys.addAll(dedup);
        }
        AbsencePolicy absencePolicy;
        try {
            absencePolicy = AbsencePolicy.fromWire(textOrNull(node, "absencePolicy"));
        } catch (IllegalArgumentException e) {
            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                    "Domain [" + domainId + "] " + e.getMessage(), false);
        }
        return new ManagedScope(List.copyOf(rootOrgPaths), List.copyOf(managedAttrKeys), absencePolicy);
    }

    private static List<SnapshotOrganization> parseOrganizations(JsonNode node, String domainId, ManagedScope scope) {
        if (node == null || node.isNull()) {
            return List.of();
        }
        if (!node.isArray()) {
            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                    "Domain [" + domainId + "] organizations must be an array", false);
        }
        List<SnapshotOrganization> result = new ArrayList<>();
        Set<List<String>> seen = new LinkedHashSet<>();
        for (JsonNode orgNode : node) {
            if (orgNode == null || !orgNode.isObject()) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Domain [" + domainId + "] organization entry must be an object", false);
            }
            List<String> path = parsePathSegments(orgNode.get("path"), false,
                    "Domain [" + domainId + "] organizations[].path");
            if (!IdentityPluginContract.isPathUnderAnyRoot(path, scope.rootOrgPaths())) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Domain [" + domainId + "] organization path " + path + " is outside managedScope.rootOrgPaths", false);
            }
            if (seen.add(path)) {
                result.add(new SnapshotOrganization(path));
            }
        }
        return List.copyOf(result);
    }

    private static List<SnapshotMember> parseMembers(JsonNode node, String domainId, ManagedScope scope) {
        if (node == null || node.isNull()) {
            return List.of();
        }
        if (!node.isArray()) {
            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                    "Domain [" + domainId + "] members must be an array", false);
        }
        Set<String> declaredAttrKeys = Set.copyOf(scope.managedAttributeKeys());
        List<SnapshotMember> members = new ArrayList<>();
        Set<String> seenLoginCodes = new LinkedHashSet<>();
        for (JsonNode mNode : node) {
            if (mNode == null || !mNode.isObject()) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Domain [" + domainId + "] member entry must be an object", false);
            }
            String loginCode = trimOrNull(textOrNull(mNode, "loginCode"));
            if (loginCode == null) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Domain [" + domainId + "] member is missing required loginCode", false);
            }
            if (!seenLoginCodes.add(loginCode)) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Domain [" + domainId + "] has duplicate member loginCode [" + loginCode + "]", false);
            }
            JsonNode profileNode = mNode.get("profile");
            VerifiedExternalIdentity profile = new VerifiedExternalIdentity(
                    loginCode,
                    profileNode != null && profileNode.isObject() ? trimOrNull(textOrNull(profileNode, "userName")) : null,
                    profileNode != null && profileNode.isObject() ? trimOrNull(textOrNull(profileNode, "email")) : null,
                    profileNode != null && profileNode.isObject() ? trimOrNull(textOrNull(profileNode, "mobileNumber")) : null,
                    profileNode != null && profileNode.isObject() ? trimOrNull(textOrNull(profileNode, "imsAddress")) : null,
                    profileNode != null && profileNode.isObject() ? trimOrNull(textOrNull(profileNode, "notes")) : null);

            List<List<String>> orgPaths = null;
            JsonNode orgPathsNode = mNode.get("orgPaths");
            if (orgPathsNode != null && !orgPathsNode.isNull()) {
                if (!orgPathsNode.isArray()) {
                    throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                            "Domain [" + domainId + "] member [" + loginCode + "] orgPaths must be an array", false);
                }
                List<List<String>> parsedPaths = new ArrayList<>();
                Set<List<String>> seenPaths = new LinkedHashSet<>();
                for (JsonNode pNode : orgPathsNode) {
                    List<String> path = parsePathSegments(pNode, false,
                            "Domain [" + domainId + "] member [" + loginCode + "] orgPaths");
                    if (!IdentityPluginContract.isPathUnderAnyRoot(path, scope.rootOrgPaths())) {
                        throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                                "Domain [" + domainId + "] member [" + loginCode + "] orgPath " + path
                                        + " is outside managedScope.rootOrgPaths", false);
                    }
                    if (seenPaths.add(path)) {
                        parsedPaths.add(path);
                    }
                }
                orgPaths = List.copyOf(parsedPaths);
            }

            Map<String, List<String>> attrs = new LinkedHashMap<>();
            JsonNode attrsNode = mNode.get("attributes");
            if (attrsNode != null && !attrsNode.isNull()) {
                if (!attrsNode.isObject()) {
                    throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                            "Domain [" + domainId + "] member [" + loginCode + "] attributes must be an object", false);
                }
                attrsNode.fields().forEachRemaining(entry -> {
                    String key = entry.getKey() == null ? "" : entry.getKey().trim();
                    if (key.isEmpty() || !declaredAttrKeys.contains(key)) {
                        throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                                "Domain [" + domainId + "] member [" + loginCode + "] attribute [" + key
                                        + "] is not declared in managedScope.managedAttributeKeys", false);
                    }
                    JsonNode valNode = entry.getValue();
                    if (valNode == null || valNode.isNull()) {
                        attrs.put(key, List.of());
                        return;
                    }
                    if (!valNode.isArray()) {
                        throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                                "Domain [" + domainId + "] member [" + loginCode + "] attribute [" + key
                                        + "] must be an array of strings", false);
                    }
                    Set<String> values = new LinkedHashSet<>();
                    for (JsonNode item : valNode) {
                        if (!item.isTextual()) {
                            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                                    "Domain [" + domainId + "] member [" + loginCode + "] attribute [" + key
                                            + "] values must be strings", false);
                        }
                        String trimmed = item.asText().trim();
                        if (!trimmed.isEmpty()) {
                            values.add(trimmed);
                        }
                    }
                    attrs.put(key, List.copyOf(values));
                });
            }
            members.add(new SnapshotMember(loginCode, profile, orgPaths, Collections.unmodifiableMap(attrs)));
        }
        return List.copyOf(members);
    }

    private static List<GlobalDeparture> parseGlobalDepartures(JsonNode node) {
        if (node == null || node.isNull()) {
            return List.of();
        }
        if (!node.isArray()) {
            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                    "globalDepartures must be an array", false);
        }
        List<GlobalDeparture> result = new ArrayList<>();
        for (JsonNode item : node) {
            if (item == null || !item.isObject()) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "Each globalDepartures item must be an object", false);
            }
            DepartureMatchBy matchBy;
            try {
                matchBy = DepartureMatchBy.fromWire(textOrNull(item, "matchBy"));
            } catch (IllegalArgumentException e) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED", e.getMessage(), false);
            }
            String loginCode = trimOrNull(textOrNull(item, "loginCode"));
            String userName = trimOrNull(textOrNull(item, "userName"));
            if (matchBy == DepartureMatchBy.LOGIN_CODE && loginCode == null) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "globalDepartures item with matchBy=loginCode requires loginCode", false);
            }
            if (matchBy == DepartureMatchBy.USER_NAME && userName == null) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        "globalDepartures item with matchBy=userName requires userName", false);
            }
            result.add(new GlobalDeparture(matchBy, loginCode, userName));
        }
        return List.copyOf(result);
    }

    private static List<PluginSkipped> parseSkipped(JsonNode node) {
        if (node == null || !node.isArray()) {
            return List.of();
        }
        List<PluginSkipped> result = new ArrayList<>();
        for (JsonNode item : node) {
            if (item != null && item.isObject()) {
                String who = nonBlank(textOrNull(item, "who"), "unknown");
                String reason = nonBlank(textOrNull(item, "reason"), "skipped by plugin");
                result.add(new PluginSkipped(who, reason));
            }
        }
        return List.copyOf(result);
    }

    private static List<String> parsePathSegments(JsonNode node, boolean allowEmpty, String context) {
        if (node == null || !node.isArray()) {
            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                    context + " must be a string array", false);
        }
        if (!allowEmpty && node.isEmpty()) {
            throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                    context + " must not be empty", false);
        }
        List<String> segments = new ArrayList<>(node.size());
        for (JsonNode seg : node) {
            if (!seg.isTextual() || seg.asText().isBlank()) {
                throw new IdentityPluginException(422, "SOURCE_VALIDATION_FAILED",
                        context + " segments must be non-blank strings", false);
            }
            segments.add(seg.asText().trim());
        }
        return List.copyOf(segments);
    }

    private static JsonNode parseJson(String body, String pluginId) {
        if (body == null || body.isBlank()) {
            throw new IdentityPluginException(502, "BAD_PLUGIN_RESPONSE",
                    "Empty response from identity plugin [" + pluginId + "]", false);
        }
        try {
            JsonNode node = JSON.readTree(body);
            if (node == null || !node.isObject()) {
                throw new IdentityPluginException(502, "BAD_PLUGIN_RESPONSE",
                        "Non-object JSON response from identity plugin [" + pluginId + "]", false);
            }
            return node;
        } catch (IOException e) {
            throw new IdentityPluginException(502, "BAD_PLUGIN_RESPONSE",
                    "Malformed JSON response from identity plugin [" + pluginId + "]", false, e);
        }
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

    private static String nonBlank(String value, String fallback) {
        return value == null || value.isBlank() ? fallback : value.trim();
    }
}
