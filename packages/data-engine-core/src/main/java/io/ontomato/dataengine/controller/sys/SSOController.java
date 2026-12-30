package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.audit.PlatformAuditClient;

import java.util.List;
import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonUnwrapped;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc.DomainOption;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import io.ontomato.dataengine.config.SSOProps;
import io.ontomato.dataengine.controller.bean.LoginAuthVo;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.utils.AuthCrypto;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginViews.PublicProvidersView;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import io.ontomato.dataengine.service.sys.SSOSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.impl.LoginTicketStore;
import io.ontomato.dataengine.service.sys.impl.LoginProtection;
import io.ontomato.dataengine.service.sys.impl.LoginChallenge;
import io.ontomato.dataengine.service.sys.impl.LoginCaptcha;
import io.ontomato.dataengine.service.SecurityAudit;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.util.SystemUtils;

import cn.dev33.satoken.stp.StpUtil;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.Cookie;
import io.ontomato.dataengine.util.SaTokenSession;

/**
 * Fake SSO; after a successful login a long-lived token is issued directly
 */
@RestController
@Owned
@RequestMapping("/sso")
public class SSOController {


    @Autowired
    LoginTicketStore loginTickets = new LoginTicketStore();

    public static record TokenParam(String clientId, String deviceId, String tk, String ticket, String domainId) {
        public TokenParam(String clientId, String deviceId, String tk, String ticket) {
            this(clientId, deviceId, tk, ticket, null);
        }
    }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public static record PublicKeyResult(String publicKey, String algorithm, String challenge) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public static record LoginResult(boolean requiresDomainSelection, User user, String tk, String back,
            List<DomainOption> domains, String selectionTicket, LoginCaptcha.Challenge captcha) {
        public LoginResult(boolean requiresDomainSelection, User user, String tk, String back,
                List<DomainOption> domains, String selectionTicket) {
            this(requiresDomainSelection, user, tk, back, domains, selectionTicket, null);
        }
        public LoginResult(boolean requiresDomainSelection, User user, String tk, String back, List<DomainOption> domains) {
            this(requiresDomainSelection, user, tk, back, domains, null);
        }
    }

    final SSOProps props;
    final SSOSvc ssoSvc;
    final UserSvc userSvc;
    final io.ontomato.dataengine.service.sys.UserPermissionSvc userPermissionSvc;
    final IdentityPluginRegistry pluginRegistry;
    @Autowired(required = false)
    LoginProtection loginProtection;
    @Autowired(required = false)
    LoginChallenge loginChallenge;
    @Autowired(required = false)
    LoginCaptcha loginCaptcha;
    @Autowired(required = false)
    SecurityAudit securityAudit;
    private PlatformAuditClient audit;

    @Autowired(required = false)
    public void setAuditClient(PlatformAuditClient audit) {
        this.audit = audit;
    }

    public SSOController(SSOProps props, SSOSvc ssoSvc, UserSvc userSvc,
            io.ontomato.dataengine.service.sys.UserPermissionSvc userPermissionSvc) {
        this(props, ssoSvc, userSvc, userPermissionSvc, null);
    }

    @Autowired
    public SSOController(SSOProps props, SSOSvc ssoSvc, UserSvc userSvc,
            io.ontomato.dataengine.service.sys.UserPermissionSvc userPermissionSvc,
            IdentityPluginRegistry pluginRegistry) {
        this.props = props;
        this.ssoSvc = ssoSvc;
        this.userSvc = userSvc;
        this.userPermissionSvc = userPermissionSvc;
        this.pluginRegistry = pluginRegistry;
    }

    /**
     * Exposes registered login providers for the sign-in page (public metadata only; zero secrets or internal URLs).
     */
    @GetMapping("/providers")
    public ResponseEntity<R<PublicProvidersView>> providers() {
        PublicProvidersView view = pluginRegistry == null
                ? new PublicProvidersView(false, List.of())
                : pluginRegistry.publicProviders();
        return ResponseEntity.ok()
                .cacheControl(CacheControl.noStore())
                .body(R.of(view));
    }

    /**
     * Exposes this instance's active RSA public key for encrypting login and password payloads.
     * Deliberately unauthenticated and not restricted by CredentialDelivery.requireHuman.
     */
    @GetMapping("/publicKey")
    public ResponseEntity<R<PublicKeyResult>> publicKey() {
        return publicKeyResponse(null);
    }

    @GetMapping(path = "/publicKey", params = "purpose=login")
    public ResponseEntity<R<PublicKeyResult>> loginPublicKey() {
        return publicKeyResponse(loginChallenge != null && loginChallenge.enabled() ? loginChallenge.issue() : null);
    }

    private ResponseEntity<R<PublicKeyResult>> publicKeyResponse(String challenge) {
        return ResponseEntity.ok()
                .cacheControl(CacheControl.noStore())
                .body(R.of(new PublicKeyResult(UserEncryptUtil.publicKeyBase64(), AuthCrypto.RSA_ALGORITHM, challenge)));
    }
    @GetMapping("/login")
    public ResponseEntity<?> login(@RequestParam(required = false) String clientId,
            @RequestParam(required = false) String deviceId, @RequestParam(required = false) String back,
            HttpServletRequest request) {
        CredentialDelivery.requireHuman(request);
        return ssoSvc.auth(request, clientId, deviceId, back);
    }
    @PostMapping("/doLogin")
    public R<LoginResult> doLogin(@RequestBody LoginAuthVo requestVo, HttpServletRequest request) {
        try {
            R<LoginResult> result = passwordSignIn(requestVo, request);
            if (securityAudit != null && result.getData().user() != null) {
                User signedIn = result.getData().user();
                securityAudit.record(request, "password_sign_in", true, signedIn.getId(), signedIn.getDomainId(), null);
            }
            return result;
        } catch (io.ontomato.dataengine.service.OwnerRefusal | org.springframework.web.server.ResponseStatusException refused) {
            if (securityAudit != null) {
                boolean throttled = refused instanceof org.springframework.web.server.ResponseStatusException response
                        && response.getStatusCode() == HttpStatus.TOO_MANY_REQUESTS;
                securityAudit.record(request, throttled ? "password_sign_in_throttled" : "password_sign_in",
                        false, null, null, null);
            }
            throw refused;
        }
    }

    private R<LoginResult> passwordSignIn(LoginAuthVo requestVo, HttpServletRequest request) {
        CredentialDelivery.requireHuman(request);
        boolean sourceRisk = loginProtection != null && loginProtection.checkSource(request);
        boolean verifyRisk = loginProtection != null && loginCaptcha != null && loginCaptcha.enabled();
        LoginChallenge.Credentials credentials = loginChallenge != null && loginChallenge.enabled()
                ? loginChallenge.consume(requestVo.getEnvelope()) : null;
        if (verifyRisk) {
            String loginCode = credentials == null ? UserEncryptUtil.decrypt(requestVo.getLoginCode()) : credentials.loginCode();
            loginProtection.checkAccount(loginCode);
            if (sourceRisk || loginProtection.captchaForAccount(loginCode)) {
                String source = loginProtection.clientAddress(request);
                if (!loginCaptcha.consume(source, loginCode, requestVo.getCaptchaId(), requestVo.getCaptcha())) {
                    var challenge = loginCaptcha.issue(source, loginCode);
                    return new R<>(false, 428, GovernanceRefusals.currentCopy().get("auth.error.captchaRequired"),
                            new LoginResult(false, null, null, null, null, null, challenge));
                }
            }
        }
        User user;
        try {
            if (credentials != null) {
                user = ssoSvc.loginWithVerifiedChallenge(credentials.loginCode(), credentials.password(), credentials.domainId(),
                        credentials.newPassword());
            } else if (requestVo.getNewPassword() != null) {
                user = ssoSvc.doLogin(requestVo.getLoginCode(), requestVo.getPassword(), requestVo.getDomainId(), requestVo.getNewPassword());
            } else {
                user = ssoSvc.doLogin(requestVo.getLoginCode(), requestVo.getPassword(), requestVo.getDomainId());
            }
        } catch (RuntimeException error) {
            if (audit != null) {
                String loginCode = credentials == null ? decodedLoginCode(requestVo.getLoginCode()) : credentials.loginCode();
                audit.loginFailed(loginCode, "password", failureCode(error));
            }
            throw error;
        }
        if (!SystemUtils.SUPER_ADMIN.equals(user.getId()) && user.getDomainId() == null) {
            List<DomainOption> domains = userSvc.getDomainsByLoginCode(user.getLoginCode());
            if (user instanceof SSOSvc.RestrictedDomainLogin restricted && !restricted.allowedDomains().isEmpty()) {
                domains = domains.stream()
                        .filter(d -> restricted.allowedDomains().contains(d.id()))
                        .toList();
            }
            if (domains.isEmpty()) {
                if (audit != null) {
                    audit.loginFailed(user.getLoginCode(), "password", "AUTH_NO_ACCESSIBLE_DOMAIN");
                }
                throw GovernanceRefusals.authNoAccessibleDomain();
            }
            return R.of(new LoginResult(true, null, null, null, domains));
        }
        String tk = StpUtil.getTokenInfo().tokenValue;

        return R.of(new LoginResult(false, user, tk, props.getHomePageUrl(), null));
    }
    @PostMapping("/verifyTicket")
    public ResponseEntity<R<LoginResult>> verifyTicket(@RequestBody(required = false) TokenParam token, HttpServletRequest request) {
        CredentialDelivery.requireHuman(request);
        if (token == null) {
            throw new org.springframework.web.server.ResponseStatusException(
                    HttpStatus.BAD_REQUEST, GovernanceRefusals.currentCopy().get("auth.error.ticketRequired"));
        }
        boolean browserHandoff = token.ticket() == null;
        String ticket = token.ticket();
        HttpHeaders headers = new HttpHeaders();
        headers.setCacheControl(CacheControl.noStore());
        if (browserHandoff) {
            Cookie[] cookies = request.getCookies();
            String handle = null;
            if (cookies != null) {
                for (Cookie cookie : cookies) {
                    if (BrowserLoginHandoff.COOKIE.equals(cookie.getName())) {
                        handle = cookie.getValue();
                        break;
                    }
                }
            }
            ticket = loginTickets.consumeBrowserHandoff(handle);
            boolean secure = request.isSecure() || "https".equalsIgnoreCase(request.getHeader("X-Forwarded-Proto"));
            headers.add(HttpHeaders.SET_COOKIE, BrowserLoginHandoff.cookie(props.getPublicBasePath(), "", secure, 0).toString());
        }
        SSOSvc.TicketRedemptionResult redeemed = ticket == null ? SSOSvc.TicketRedemptionResult.invalid()
                : ssoSvc.redeemTicket(token.clientId, token.deviceId, ticket, token.domainId);
        if (!redeemed.valid()) {
            if (audit != null) audit.loginFailed(null, "ticket", "TICKET_INVALID");
            return ResponseEntity.status(HttpStatus.UNAUTHORIZED).headers(headers).body(new R<>(
                    false, HttpStatus.UNAUTHORIZED.value(), GovernanceRefusals.currentCopy().get("auth.error.ticketInvalid")));
        }
        if (redeemed.requiresDomainSelection()) {
            return ResponseEntity.ok().headers(headers).body(R.of(new LoginResult(
                    true, null, null, null, redeemed.domains(), redeemed.selectionTicket())));
        }
        return ResponseEntity.ok().headers(headers).body(R.of(new LoginResult(
                false, redeemed.user(), redeemed.tk(), null, null, null)));
    }

    private static String credential(TokenParam body, HttpServletRequest request, String header) {
        String value = body != null && body.tk() != null && !body.tk().isBlank() ? body.tk() : request.getHeader(header);
        if (value == null || value.isBlank()) {
            throw new org.springframework.web.server.ResponseStatusException(
                    HttpStatus.BAD_REQUEST, GovernanceRefusals.currentCopy().get("auth.error.credentialRequired"));
        }
        return value;
    }
    public static final class VerifiedUser {
        private final User user;
        private final boolean interactiveLogin;

        public VerifiedUser(User user, boolean interactiveLogin) {
            this.user = user;
            this.interactiveLogin = interactiveLogin;
        }

        @JsonUnwrapped
        public User getUser() {
            return user;
        }

        public boolean isInteractiveLogin() {
            return interactiveLogin;
        }

        @JsonInclude(JsonInclude.Include.NON_NULL)
        public Long getIdleTimeoutSeconds() {
            long timeout = SaTokenSession.idleTimeout();
            return interactiveLogin && timeout > 0 ? timeout : null;
        }
    }

    @PostMapping("/verify")
    public ResponseEntity<R<VerifiedUser>> verifyToken(@RequestBody(required = false) TokenParam token, HttpServletRequest request) {
        String rawToken = credential(token, request, "tk");
        User user = ssoSvc.verifyToken(rawToken);
        if (user == null) {
            return ResponseEntity.status(HttpStatus.UNAUTHORIZED).body(new R<>(
                    false, HttpStatus.UNAUTHORIZED.value(), GovernanceRefusals.currentCopy().get("auth.error.credentialExpired")));
        }
        boolean interactive = SaTokenSession.isInteractiveToken(rawToken);
        if (interactive && "1".equals(request.getHeader("X-Ontomato-Session-Activity"))) {
            CredentialDelivery.requireHuman(request);
            SaTokenSession.recordForegroundActivity(rawToken);
        }
        return ResponseEntity.ok().body(R.of(new VerifiedUser(user, interactive)));
    }
    @PostMapping("/verifyByApiKey")
    public ResponseEntity<R<User>> verifyByApiKey(@RequestBody(required = false) TokenParam apiKey, HttpServletRequest request) {
        UserDetail user = userSvc.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(credential(apiKey, request, "x-api-key")));
        if (user == null) {
            return ResponseEntity.status(HttpStatus.UNAUTHORIZED).body(new R<>(
                    false, HttpStatus.UNAUTHORIZED.value(), GovernanceRefusals.currentCopy().get("auth.error.apiKeyInvalid")));
        }
        return ResponseEntity.status(HttpStatus.OK).body(R.of(userPermissionSvc.populateRoles(user)));
    }

    /**
     * The member's internal Key of the login's domain, issued anew on every call (the previous one stops working). Only
     * the member's own interactive login may ask: a session opened by an API Key and the domainless superAdmin are
     * refused, and the target is always the login's own user and domain. The platform keeps a sealed copy for
     * runs without an online login; admins neither see nor manage it.
     */
    @PostMapping("/issueInternalApiKey")
    public ResponseEntity<R<String>> issueInternalApiKey(@RequestBody TokenParam login, HttpServletRequest request) {
        CredentialDelivery.requireHuman(request);
        String token = login == null ? null : login.tk;
        User user = SaTokenSession.getUserByToken(token);
        if (user == null) {
            return ResponseEntity.status(HttpStatus.UNAUTHORIZED).body(new R<>(
                    false, HttpStatus.UNAUTHORIZED.value(), GovernanceRefusals.currentCopy().get("auth.error.credentialExpired")));
        }
        if (user.getDomainId() == null || SaTokenSession.isApiKeySession(token)) {
            return ResponseEntity.status(HttpStatus.FORBIDDEN).body(new R<>(
                    false, HttpStatus.FORBIDDEN.value(),
                    GovernanceRefusals.currentCopy().get(
                            user.getDomainId() == null ? "domain.error.contextRequired" : "user.error.credentialInteractiveRequired")));
        }
        return ResponseEntity.ok(R.of(userSvc.issueInternalApiKey(user.getId(), user.getDomainId())));
    }
    @GetMapping("/logout")
    public R<Object> logout() {
        return R.of(ssoSvc.logout());
    }

    private static String decodedLoginCode(String encrypted) {
        if (encrypted == null || encrypted.isBlank()) return null;
        try {
            return UserEncryptUtil.decrypt(encrypted);
        } catch (RuntimeException ignored) {
            return null;
        }
    }

    private static String failureCode(RuntimeException error) {
        if (error instanceof OwnerRefusal refusal) return refusal.code();
        if (error instanceof org.springframework.web.server.ResponseStatusException status) {
            return "HTTP_" + status.getStatusCode().value();
        }
        return "AUTH_FAILED";
    }

}
