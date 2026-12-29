package io.ontomato.dataengine.controller.sys;

import java.net.InetAddress;
import java.net.URI;
import java.net.URLEncoder;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.ResponseCookie;
import org.springframework.http.ResponseEntity;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.util.MultiValueMap;
import org.springframework.web.bind.annotation.CookieValue;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import io.ontomato.dataengine.identity.spi.IdentityPlugin.BeginRequest;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.CompleteRequest;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import io.ontomato.dataengine.service.sys.SSOSvc;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.service.audit.PlatformAuditClient;
import jakarta.servlet.http.HttpServletRequest;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@RestController
@Owned
@RequestMapping(IdentityPluginRegistry.REDIRECT_PATH + "/{id:" + IdentityPluginConfig.ID_PATTERN + "}")
public class IdentityPluginRedirectController {
    static final String COOKIE = "ontomato_identity_flow";
    private static final Duration LIFETIME = Duration.ofMinutes(10);

    private record Flow(String pluginId, URI callback, String flowId, String flowParameter, String returnPath,
            Map<String, String> protocolState, Instant expiresAt) {}

    private final ConcurrentHashMap<String, Flow> flows = new ConcurrentHashMap<>();
    private final IdentityPluginRegistry plugins;
    private final SSOSvc sso;
    private final Clock clock;
    private final URI publicOrigin;
    private final String trustedGateway;
    private PlatformAuditClient audit;

    @Autowired(required = false)
    public void setAuditClient(PlatformAuditClient audit) {
        this.audit = audit;
    }

    @Autowired
    public IdentityPluginRedirectController(IdentityPluginRegistry plugins, SSOSvc sso, Environment environment) {
        this(plugins, sso, Clock.systemUTC(), environment.getProperty("ONTOMATO_PUBLIC_ORIGIN", ""),
                environment.getProperty("ONTOMATO_TRUSTED_GATEWAY", "gateway"));
    }

    public IdentityPluginRedirectController(IdentityPluginRegistry plugins, SSOSvc sso, Clock clock,
            String publicOrigin, String trustedGateway) {
        this.plugins = plugins;
        this.sso = sso;
        this.clock = clock;
        this.publicOrigin = publicOrigin.isBlank() ? null : parseOrigin(publicOrigin.strip());
        this.trustedGateway = trustedGateway;
    }

    @GetMapping("/login")
    public ResponseEntity<Void> login(@PathVariable("id") String id,
            @RequestParam(value = "redirect", required = false) String returnPath, HttpServletRequest request) {
        if (returnPath != null && !isLocalPath(returnPath)) {
            throw new IdentityPluginException(400, "INVALID_REQUEST", "The login return path must be site-relative");
        }
        URI callback = URI.create(origin(request) + callbackPath(id));
        // Alphanumeric 32-char hex (122 random bits from UUID v4) satisfies OAuth2 state restrictions (e.g. WeCom a-zA-Z0-9).
        String flowId = UUID.randomUUID().toString().replace("-", "");
        String userAgent = Objects.toString(request.getHeader("User-Agent"), "");
        var start = plugins.beginLogin(id,
                new BeginRequest(callback, flowId, request.getLocale().toLanguageTag(), userAgent));
        if (!isWebAddress(start.authorizationUri()) || start.flowParameter().isBlank()) {
            log.error("Identity plugin [{}] beginLogin returned an invalid redirect", id);
            throw new IdentityPluginException(502, "PLUGIN_CALL_FAILED",
                    GovernanceRefusals.currentCopy().get("auth.error.externalServiceUnavailable"),
                    "Identity plugin [" + id + "] beginLogin returned an invalid redirect");
        }
        String browser = UUID.randomUUID().toString();
        flows.put(browser, new Flow(id, callback, flowId, start.flowParameter(), returnPath,
                Map.copyOf(start.protocolState()), clock.instant().plus(LIFETIME)));
        return redirect(start.authorizationUri(), cookie(browser, callback.getRawPath())
                .secure("https".equalsIgnoreCase(callback.getScheme())).maxAge(LIFETIME).build());
    }

    @GetMapping("/callback")
    public ResponseEntity<Void> callback(@PathVariable("id") String id,
            @CookieValue(value = COOKIE, required = false) String browser,
            @RequestParam MultiValueMap<String, String> parameters,
            HttpServletRequest request) {
        Flow flow = browser == null ? null : flows.get(browser);
        if (flow == null || !flow.expiresAt().isAfter(clock.instant()) || !flow.pluginId().equals(id)
                || !List.of(flow.flowId()).equals(parameters.get(flow.flowParameter()))
                || !flows.remove(browser, flow)) {
            if (audit != null) audit.loginFailed(null, "identity-provider", "INVALID_LOGIN_FLOW");
            return completeInBrowser(id, "errorCode=INVALID_LOGIN_FLOW");
        }

        String query;
        try {
            var verified = plugins.completeLogin(id,
                    new CompleteRequest(flow.callback(), Map.copyOf(parameters), flow.protocolState()))
                    .orElseThrow(() -> new IdentityPluginException(401, "AUTH_FAILED", "External identity rejected"));
            var issued = sso.issuePluginLoginTicket(
                    verified.identity(), id, verified.domainHint(), verified.upstreamCredentials());
            query = "ticket=" + encode(issued.ticket());
            if (flow.returnPath() != null) {
                query += "&redirect=" + encode(flow.returnPath());
            }
        } catch (IdentityPluginException e) {
            if (audit != null) audit.loginFailed(null, "identity-provider", e.errorCode());
            query = "errorCode=" + encode(e.errorCode());
        }
        return completeInBrowser(id, query);
    }

    @Scheduled(fixedDelay = 60_000)
    void expireFlows() {
        Instant now = clock.instant();
        flows.values().removeIf(flow -> !flow.expiresAt().isAfter(now));
    }

    private URI origin(HttpServletRequest request) {
        if (publicOrigin != null) {
            return publicOrigin;
        }
        if (isGateway(request.getRemoteAddr())) {
            return parseOrigin(request.getHeader("X-Forwarded-Proto") + "://" + request.getHeader("X-Forwarded-Host"));
        }
        throw new IdentityPluginException(400, "INVALID_REQUEST", "Configure a public origin or use the trusted gateway");
    }

    private boolean isGateway(String remoteAddress) {
        try {
            return Arrays.asList(InetAddress.getAllByName(trustedGateway)).contains(InetAddress.getByName(remoteAddress));
        } catch (UnknownHostException e) {
            throw new IdentityPluginException(400, "INVALID_REQUEST", "Cannot resolve the trusted gateway");
        }
    }

    private static URI parseOrigin(String value) {
        URI uri;
        try {
            uri = URI.create(value);
        } catch (IllegalArgumentException e) {
            throw new IdentityPluginException(400, "INVALID_REQUEST", "Invalid public origin");
        }
        if (!isWebAddress(uri) || uri.getRawQuery() != null || uri.getRawFragment() != null
                || !(uri.getRawPath().isEmpty() || "/".equals(uri.getRawPath()))) {
            throw new IdentityPluginException(400, "INVALID_REQUEST", "Invalid public origin");
        }
        return URI.create(uri.getScheme() + "://" + uri.getRawAuthority());
    }

    private static boolean isWebAddress(URI uri) {
        return ("http".equalsIgnoreCase(uri.getScheme()) || "https".equalsIgnoreCase(uri.getScheme()))
                && uri.getHost() != null && uri.getRawUserInfo() == null;
    }

    private static boolean isLocalPath(String path) {
        return path.startsWith("/") && !path.startsWith("//") && !path.contains("\\")
                && path.length() <= 2048 && path.chars().noneMatch(Character::isISOControl);
    }

    private static ResponseCookie.ResponseCookieBuilder cookie(String value, String path) {
        return ResponseCookie.from(COOKIE, value).path(path).httpOnly(true).sameSite("Lax");
    }

    private static ResponseEntity<Void> redirect(URI location, ResponseCookie cookie) {
        return ResponseEntity.status(302).location(location).cacheControl(CacheControl.noStore())
                .header(HttpHeaders.SET_COOKIE, cookie.toString()).build();
    }

    private String callbackPath(String id) {
        return plugins.publicBasePath() + "/api/data-query" + IdentityPluginRegistry.REDIRECT_PATH + "/" + id + "/callback";
    }

    private ResponseEntity<Void> completeInBrowser(String id, String query) {
        URI location = URI.create(plugins.publicBasePath() + "/#/auth/callback?" + query);
        return redirect(location, cookie("", callbackPath(id)).maxAge(Duration.ZERO).build());
    }

    private static String encode(String value) {
        return URLEncoder.encode(value, StandardCharsets.UTF_8);
    }
}
