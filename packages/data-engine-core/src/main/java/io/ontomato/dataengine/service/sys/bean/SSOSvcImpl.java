package io.ontomato.dataengine.service.sys.bean;

import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.Set;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Service;

import cn.dev33.satoken.stp.SaTokenInfo;
import cn.dev33.satoken.stp.StpUtil;
import cn.dev33.satoken.stp.parameter.SaLoginParameter;
import cn.hutool.core.net.url.UrlBuilder;
import io.ontomato.dataengine.config.SSOProps;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.utils.Constants;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.service.audit.PlatformAuditClient;
import io.ontomato.dataengine.service.identityplugin.ExternalIdentityResolver;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginException;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.UpstreamCredential;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.VerifiedExternalIdentity;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import io.ontomato.dataengine.service.identityplugin.UpstreamCredentialStore;
import io.ontomato.dataengine.service.sys.SSOSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc.DomainOption;
import io.ontomato.dataengine.service.sys.impl.LoginTicketStore;
import io.ontomato.dataengine.service.sys.impl.LoginTicketStore.ConsumedTicket;
import io.ontomato.dataengine.service.sys.impl.LoginTicketStore.DomainSelectionPayload;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.util.SystemUtils;
import jakarta.servlet.http.HttpServletRequest;
import lombok.extern.slf4j.Slf4j;

/** Local authentication, external identity resolution and platform login tickets. */
@Slf4j
@Service
public class SSOSvcImpl implements SSOSvc {

    final UserSvc userSvc;
    final UserPermissionSvc userPermissionSvc;
    final SSOProps props;
    final IdentityPluginRegistry pluginRegistry;
    final ExternalIdentityResolver externalIdentityResolver;
    final DomainMembershipSvc domainMemberships;
    final UpstreamCredentialStore upstreamCredentials;
    private PlatformAuditClient audit;

    @Autowired(required = false)
    public void setAuditClient(PlatformAuditClient audit) {
        this.audit = audit;
    }

    public SSOSvcImpl(UserSvc userSvc, UserPermissionSvc userPermissionSvc, SSOProps props) {
        this(userSvc, userPermissionSvc, props, IdentityPluginRegistry.empty(), null, null, null);
    }

    public SSOSvcImpl(
            UserSvc userSvc,
            UserPermissionSvc userPermissionSvc,
            SSOProps props,
            IdentityPluginRegistry pluginRegistry,
            ExternalIdentityResolver externalIdentityResolver,
            DomainMembershipSvc domainMemberships) {
        this(userSvc, userPermissionSvc, props, pluginRegistry, externalIdentityResolver, domainMemberships, null);
    }

    @Autowired
    public SSOSvcImpl(
            UserSvc userSvc,
            UserPermissionSvc userPermissionSvc,
            SSOProps props,
            IdentityPluginRegistry pluginRegistry,
            ExternalIdentityResolver externalIdentityResolver,
            DomainMembershipSvc domainMemberships,
            @Autowired(required = false) UpstreamCredentialStore upstreamCredentials) {
        this.userSvc = userSvc;
        this.userPermissionSvc = userPermissionSvc;
        this.props = props;
        this.pluginRegistry = pluginRegistry;
        this.externalIdentityResolver = externalIdentityResolver;
        this.domainMemberships = domainMemberships;
        this.upstreamCredentials = upstreamCredentials;
    }

    /** 本地账密校验（空登录名或空口令一律拒绝，防止预建无密账号或全表误查）。 */
    public User loadLocalUserByCredentials(String loginCode, String passwd) {
        if (SystemUtils.isEmpty(loginCode) || passwd == null || passwd.isEmpty()) {
            return null;
        }
        String hashed = UserEncryptUtil.dbPasswdEnc(passwd);
        return userSvc.getUserByLoginCodeAndPassword(loginCode, hashed);
    }

    @Override
    public ResponseEntity<?> auth(HttpServletRequest request, String clientId, String deviceId, String back) {
        if (StpUtil.isLogin()) {
            SaTokenInfo tokenInfo = StpUtil.getTokenInfo();
            String target = (back == null || back.isBlank()) ? props.getHomePageUrl() : back;
            String ticket = LoginTicketStore.createTicket(tokenInfo.tokenValue);
            URI location = UrlBuilder.of(target).addQuery("ticket", ticket).toURI();
            return ResponseEntity.status(HttpStatus.FOUND)
                    .header(tokenInfo.tokenName, tokenInfo.tokenValue)
                    .location(location)
                    .build();
        }
        return ResponseEntity.status(HttpStatus.FOUND)
                .location(URI.create(props.getLoginPageUrl()))
                .build();
    }

    @Override
    public User doLogin(String loginCode, String passwd, String domainId) {
        loginCode = UserEncryptUtil.decrypt(loginCode);
        passwd = UserEncryptUtil.decrypt(passwd);
        User user = loadLocalUserByCredentials(loginCode, passwd);
        Set<String> restrictedAllowedDomains = Set.of();
        if (user == null) {
            PasswordPluginAuth pluginAuth = authenticateViaPasswordPlugin(loginCode, passwd);
            if (pluginAuth != null) {
                user = pluginAuth.user();
                restrictedAllowedDomains = pluginAuth.allowedDomains();
            }
        }
        if (user == null) {
            throw GovernanceRefusals.authInvalidCredentials();
        }

        boolean superAdmin = SystemUtils.SUPER_ADMIN.equals(user.getId());
        if (!superAdmin && !restrictedAllowedDomains.isEmpty()) {
            List<DomainOption> eligible = eligibleDomainsFor(user.getId(), restrictedAllowedDomains);
            if (eligible.isEmpty()) {
                throw GovernanceRefusals.authNoAccessibleDomain();
            }
            if (!SystemUtils.isEmpty(domainId)) {
                String trimmed = domainId.trim();
                if (!restrictedAllowedDomains.contains(trimmed)) {
                    throw GovernanceRefusals.authDomainNotAuthorized();
                }
                domainId = trimmed;
            } else if (eligible.size() == 1) {
                domainId = eligible.getFirst().id();
            } else {
                return new RestrictedUser(user, restrictedAllowedDomains);
            }
        }
        if (!superAdmin && SystemUtils.isEmpty(domainId)) {
            return user;
        }
        UserDetail detail = userSvc.getUserDetailByUserId(user.getId(), domainId);
        if (detail == null) {
            if (!superAdmin) {
                return restrictedAllowedDomains.isEmpty() ? user : new RestrictedUser(user, restrictedAllowedDomains);
            }
            throw GovernanceRefusals.authDomainNotAuthorized();
        }
        signInDomainUser(detail, "password");
        return detail;
    }

    private PasswordPluginAuth authenticateViaPasswordPlugin(String loginCode, String passwd) {
        if (SystemUtils.isEmpty(loginCode) || passwd == null || passwd.isEmpty()) {
            return null;
        }
        IdentityPluginConfig plugin = pluginRegistry.passwordPlugin().orElse(null);
        if (plugin == null || externalIdentityResolver.isBuiltinLoginCode(loginCode)) {
            return null;
        }
        return pluginRegistry.verifyPassword(plugin.id(), loginCode, passwd)
                .map(identity -> new PasswordPluginAuth(
                        externalIdentityResolver.resolve(plugin.id(), identity, plugin.authPolicy()),
                        plugin.authPolicy().allowedDomains()))
                .orElse(null);
    }

    private record PasswordPluginAuth(UserDetail user, Set<String> allowedDomains) {}

    private static final class RestrictedUser extends UserDetail implements SSOSvc.RestrictedDomainLogin {
        private final Set<String> allowedDomains;

        private RestrictedUser(User source, Set<String> allowedDomains) {
            setId(source.getId());
            setLoginCode(source.getLoginCode());
            setUserName(source.getUserName());
            setDomainId(null);
            this.allowedDomains = allowedDomains;
        }

        @Override
        public Set<String> allowedDomains() {
            return allowedDomains;
        }
    }

    @Override
    public PluginTicketIssueResult issuePluginLoginTicket(VerifiedExternalIdentity identity, String pluginId, String domainHint) {
        return issuePluginLoginTicket(identity, pluginId, domainHint, List.of());
    }

    @Override
    public PluginTicketIssueResult issuePluginLoginTicket(
            VerifiedExternalIdentity identity,
            String pluginId,
            String domainHint,
            List<UpstreamCredential> credentials) {
        IdentityPluginConfig plugin = pluginRegistry.find(pluginId)
                .orElseThrow(() -> new IdentityPluginException(404, "PLUGIN_NOT_FOUND",
                        "Identity plugin not found: " + pluginId));
        if (!plugin.allows(Capability.REDIRECT)) {
            throw new IdentityPluginException(403, "CAPABILITY_DISABLED",
                    "Identity plugin [" + pluginId + "] is not authorized for redirect login");
        }
        if (externalIdentityResolver == null || domainMemberships == null) {
            throw new IllegalStateException("Identity plugin runtime dependencies are not configured");
        }
        if (upstreamCredentials != null) {
            upstreamCredentials.validate(pluginId, credentials);
        }
        UserDetail account = externalIdentityResolver.resolve(pluginId, identity, plugin.authPolicy());
        List<DomainOption> eligibleDomains = eligibleDomainsFor(account.getId(), plugin.authPolicy().allowedDomains());
        if (eligibleDomains.isEmpty()) {
            throw new IdentityPluginException(403, "NO_AVAILABLE_DOMAIN",
                    GovernanceRefusals.currentCopy().get("auth.error.noAccessibleDomain"),
                    "Local account [" + account.getLoginCode() + "] has no accessible business domain");
        }
        String normalizedHint = (domainHint == null || domainHint.isBlank()) ? null : domainHint.trim();
        if (normalizedHint != null) {
            boolean allowed = eligibleDomains.stream().anyMatch(d -> normalizedHint.equals(d.id()));
            if (!allowed) {
                throw new IdentityPluginException(403, "DOMAIN_NOT_AUTHORIZED",
                        GovernanceRefusals.currentCopy().get("auth.error.domainNotAuthorized"),
                        "The account is not authorized to access domain [" + normalizedHint + "]");
            }
            return issueSessionTicket(account.getId(), normalizedHint, pluginId, credentials);
        }
        if (eligibleDomains.size() == 1) {
            return issueSessionTicket(account.getId(), eligibleDomains.getFirst().id(), pluginId, credentials);
        }
        List<String> allowedIds = eligibleDomains.stream().map(DomainOption::id).toList();
        String ticket = LoginTicketStore.createDomainSelectionTicket(
                account.getId(), account.getLoginCode(), allowedIds, pluginId);
        bindPendingUpstreamCredentials(ticket, pluginId, account.getId(), null, credentials);
        return new PluginTicketIssueResult(ticket, true, LoginTicketStore.LOGIN_TICKET_TIMEOUT_SECONDS);
    }

    @Override
    public TicketRedemptionResult redeemTicket(String clientId, String deviceId, String ticket, String domainId) {
        ConsumedTicket consumed = LoginTicketStore.consume(ticket);
        if (consumed == null) {
            discardPendingUpstreamCredentials(ticket);
            return TicketRedemptionResult.invalid();
        }
        if (!consumed.isDomainSelection()) {
            String tk = consumed.token();
            User user = SaTokenSession.getUserByToken(tk);
            if (user == null) {
                discardPendingUpstreamCredentials(ticket);
                return TicketRedemptionResult.invalid();
            }
            if (userSvc.getUserDetailByUserId(user.getId(), user.getDomainId()) == null) {
                discardPendingUpstreamCredentials(ticket);
                return TicketRedemptionResult.invalid();
            }
            activateUpstreamCredentials(ticket, tk, user.getId(), user.getDomainId());
            return TicketRedemptionResult.signedIn(user, tk);
        }

        DomainSelectionPayload selection = consumed.domainSelection();
        if (selection == null || selection.userId() == null) {
            discardPendingUpstreamCredentials(ticket);
            return TicketRedemptionResult.invalid();
        }
        UserSvc.AccountSummary enabled = userSvc.findEnabledAccount(selection.loginCode());
        if (enabled == null || !selection.userId().equals(enabled.id())) {
            discardPendingUpstreamCredentials(ticket);
            return TicketRedemptionResult.invalid();
        }
        Set<String> allowedSet = Set.copyOf(selection.allowedDomainIds());
        List<DomainOption> currentDomains = eligibleDomainsFor(selection.userId(), allowedSet);
        if (currentDomains.isEmpty()) {
            discardPendingUpstreamCredentials(ticket);
            return TicketRedemptionResult.invalid();
        }

        String chosenDomain = (domainId == null || domainId.isBlank()) ? null : domainId.trim();
        if (chosenDomain == null) {
            if (currentDomains.size() == 1) {
                chosenDomain = currentDomains.getFirst().id();
            } else {
                List<String> nextAllowedIds = currentDomains.stream().map(DomainOption::id).toList();
                String nextTicket = LoginTicketStore.createDomainSelectionTicket(
                        selection.userId(), selection.loginCode(), nextAllowedIds, selection.pluginId());
                if (upstreamCredentials != null) {
                    upstreamCredentials.transferPendingTicket(
                            ticket,
                            nextTicket,
                            Duration.ofSeconds(LoginTicketStore.LOGIN_TICKET_TIMEOUT_SECONDS));
                }
                return TicketRedemptionResult.chooseDomain(currentDomains, nextTicket);
            }
        } else {
            String target = chosenDomain;
            boolean stillEligible = currentDomains.stream().anyMatch(d -> target.equals(d.id()));
            if (!stillEligible) {
                discardPendingUpstreamCredentials(ticket);
                return TicketRedemptionResult.invalid();
            }
        }

        UserDetail detail = userSvc.getUserDetailByUserId(selection.userId(), chosenDomain);
        if (detail == null) {
            discardPendingUpstreamCredentials(ticket);
            return TicketRedemptionResult.invalid();
        }
        String tk = signInDomainUser(detail, "ticket");
        activateUpstreamCredentials(ticket, tk, detail.getId(), detail.getDomainId());
        return TicketRedemptionResult.signedIn(detail, tk);
    }

    private PluginTicketIssueResult issueSessionTicket(
            String userId, String domainId, String pluginId, List<UpstreamCredential> credentials) {
        UserDetail detail = userSvc.getUserDetailByUserId(userId, domainId);
        if (detail == null) {
            throw new IdentityPluginException(403, "DOMAIN_NOT_AUTHORIZED",
                    GovernanceRefusals.currentCopy().get("auth.error.domainNotAuthorized"),
                    "The user is not authorized to access domain [" + domainId + "]");
        }
        String ticket = LoginTicketStore.createTicket(signInDomainUser(detail, "identity-provider"));
        bindPendingUpstreamCredentials(ticket, pluginId, detail.getId(), detail.getDomainId(), credentials);
        return new PluginTicketIssueResult(ticket, false, LoginTicketStore.LOGIN_TICKET_TIMEOUT_SECONDS);
    }

    private void bindPendingUpstreamCredentials(
            String ticket, String pluginId, String userId, String domainId, List<UpstreamCredential> credentials) {
        if (upstreamCredentials != null && credentials != null && !credentials.isEmpty()) {
            upstreamCredentials.bindPendingTicket(
                    ticket,
                    pluginId,
                    userId,
                    domainId,
                    credentials,
                    Duration.ofSeconds(LoginTicketStore.LOGIN_TICKET_TIMEOUT_SECONDS));
        }
    }

    private void discardPendingUpstreamCredentials(String ticket) {
        if (upstreamCredentials != null) {
            upstreamCredentials.discardPendingTicket(ticket);
        }
    }

    private void activateUpstreamCredentials(String ticket, String sessionToken, String userId, String domainId) {
        if (upstreamCredentials != null) {
            upstreamCredentials.activateSessionFromTicket(ticket, sessionToken, userId, domainId);
        }
    }

    private List<DomainOption> eligibleDomainsFor(String userId, Set<String> allowedDomains) {
        List<DomainOption> all = domainMemberships != null
                ? domainMemberships.domains(userId)
                : List.of();
        if (allowedDomains == null || allowedDomains.isEmpty()) {
            return all;
        }
        return all.stream().filter(d -> allowedDomains.contains(d.id())).toList();
    }

    private String signInDomainUser(UserDetail detail, String method) {
        if (detail.getDomainId() != null && (detail.getMembershipId() == null || detail.getMembershipId().isBlank())) {
            throw new IllegalStateException("Domain sign-in requires an active membershipId");
        }
        userPermissionSvc.populateRoles(detail);
        SaTokenSession.removeExpiredTokens(detail.getId());
        StpUtil.login(detail.getId(), new SaLoginParameter().setIsShare(false).setIsConcurrent(true)
                .setExtra("domainId", detail.getDomainId()).setExtra("loginCode", detail.getLoginCode()).setExtra("userName", detail.getUserName())
                .setRightNowCreateTokenSession(true));
        var tokenSession = StpUtil.getTokenSession();
        if (detail.getDomainId() != null) {
            tokenSession.set(SaTokenSession.MEMBERSHIP_ID, detail.getMembershipId());
        }
        tokenSession.set(Constants.USER_KEY, detail);
        if (audit != null) audit.loginSucceeded(detail, method);
        return StpUtil.getTokenValue();
    }

    @Override
    public User verifyToken(String token) {
        return SaTokenSession.getUserByToken(token);
    }

    @Override
    public String verifyTicket(String clientId, String deviceId, String ticket) {
        String tk = LoginTicketStore.consumeTicket(ticket);
        if (tk == null) {
            discardPendingUpstreamCredentials(ticket);
            return null;
        }
        User user = SaTokenSession.getUserByToken(tk);
        if (user != null) {
            activateUpstreamCredentials(ticket, tk, user.getId(), user.getDomainId());
        } else {
            discardPendingUpstreamCredentials(ticket);
        }
        return tk;
    }

    @Override
    public Object logout() {
        if (StpUtil.isLogin()) {
            String token = StpUtil.getTokenValue();
            User user = null;
            try {
                user = SaTokenSession.getUserByToken(token);
            } catch (RuntimeException ignored) {
                // Logout must proceed even when the session snapshot can no longer be read for audit.
            }
            StpUtil.logout();
            if (audit != null) audit.logout(user);
            if (upstreamCredentials != null) {
                upstreamCredentials.revokeSession(token);
            }
        }
        return true;
    }
}
