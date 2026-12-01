package io.ontomato.dataengine.service.sys.bean;

import java.net.URI;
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
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.core.utils.Constants;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.service.identityplugin.ExternalIdentityResolver;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.IdentityPluginException;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.PasswordAuthResult;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginContract.VerifiedExternalIdentity;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginHttpClient;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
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

/**
 * 统一认证与一次性票据服务：本地密码优先，失败后仅对非内置账号回落至已登记的唯一账密插件；
 * 外部跳转认证统一经签名断言调用 {@link #issuePluginLoginTicket} 换取一次性票据（支持单域直登与多域选域）。
 */
@Slf4j
@Service
public class SSOSvcImpl implements SSOSvc {

    final UserSvc userSvc;
    final UserPermissionSvc userPermissionSvc;
    final SSOProps props;
    final IdentityPluginRegistry pluginRegistry;
    final IdentityPluginHttpClient pluginHttpClient;
    final ExternalIdentityResolver externalIdentityResolver;
    final DomainMembershipSvc domainMemberships;

    public SSOSvcImpl(UserSvc userSvc, UserPermissionSvc userPermissionSvc, SSOProps props) {
        this(userSvc, userPermissionSvc, props, IdentityPluginRegistry.empty(), null, null, null);
    }

    @Autowired
    public SSOSvcImpl(
            UserSvc userSvc,
            UserPermissionSvc userPermissionSvc,
            SSOProps props,
            IdentityPluginRegistry pluginRegistry,
            IdentityPluginHttpClient pluginHttpClient,
            ExternalIdentityResolver externalIdentityResolver,
            DomainMembershipSvc domainMemberships) {
        this.userSvc = userSvc;
        this.userPermissionSvc = userPermissionSvc;
        this.props = props;
        this.pluginRegistry = pluginRegistry == null ? IdentityPluginRegistry.empty() : pluginRegistry;
        this.pluginHttpClient = pluginHttpClient;
        this.externalIdentityResolver = externalIdentityResolver;
        this.domainMemberships = domainMemberships;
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
            throw new ServiceException("Incorrect username or password!");
        }

        boolean superAdmin = SystemUtils.SUPER_ADMIN.equals(user.getId());
        if (!superAdmin && !restrictedAllowedDomains.isEmpty()) {
            List<DomainOption> eligible = eligibleDomainsFor(user.getId(), restrictedAllowedDomains);
            if (eligible.isEmpty()) {
                throw new ServiceException("The user has no accessible business domain!");
            }
            if (!SystemUtils.isEmpty(domainId)) {
                String trimmed = domainId.trim();
                if (!restrictedAllowedDomains.contains(trimmed)) {
                    throw new ServiceException("The user is not authorized to access the selected domain!");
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
            throw new ServiceException("The user is not authorized to access the selected domain!");
        }
        signInDomainUser(detail);
        return detail;
    }

    private PasswordPluginAuth authenticateViaPasswordPlugin(String loginCode, String passwd) {
        if (SystemUtils.isEmpty(loginCode) || passwd == null || passwd.isEmpty()) {
            return null;
        }
        IdentityPluginConfig plugin = pluginRegistry.passwordPlugin().orElse(null);
        if (plugin == null || pluginHttpClient == null || externalIdentityResolver == null) {
            return null;
        }
        // Built-in superAdmin and domain built-in admins never send passwords to any external plugin.
        if (externalIdentityResolver.isBuiltinLoginCode(loginCode)) {
            return null;
        }
        try {
            PasswordAuthResult result = pluginHttpClient.verifyPassword(plugin, loginCode, passwd, null);
            if (!result.authenticated() || result.identity() == null) {
                return null;
            }
            UserDetail resolved = externalIdentityResolver.resolve(plugin.id(), result.identity(), plugin.authPolicy());
            return new PasswordPluginAuth(resolved, plugin.authPolicy().allowedDomains());
        } catch (IdentityPluginException e) {
            log.warn("Password authentication via identity plugin [{}] did not succeed: code={}, message={}",
                    plugin.id(), e.errorCode(), e.getMessage());
            return null;
        }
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
        IdentityPluginConfig plugin = pluginRegistry.find(pluginId)
                .orElseThrow(() -> new IdentityPluginException(404, "PLUGIN_NOT_FOUND",
                        "Identity plugin not found: " + pluginId, false));
        if (!plugin.allows(Capability.REDIRECT)) {
            throw new IdentityPluginException(403, "CAPABILITY_DISABLED",
                    "Identity plugin [" + pluginId + "] is not authorized for redirect login", false);
        }
        if (externalIdentityResolver == null || domainMemberships == null) {
            throw new IllegalStateException("Identity plugin runtime dependencies are not configured");
        }
        UserDetail account = externalIdentityResolver.resolve(pluginId, identity, plugin.authPolicy());
        List<DomainOption> eligibleDomains = eligibleDomainsFor(account.getId(), plugin.authPolicy().allowedDomains());
        if (eligibleDomains.isEmpty()) {
            throw new IdentityPluginException(403, "NO_AVAILABLE_DOMAIN",
                    "Local account [" + account.getLoginCode() + "] has no accessible business domain", false);
        }
        String normalizedHint = (domainHint == null || domainHint.isBlank()) ? null : domainHint.trim();
        if (normalizedHint != null) {
            boolean allowed = eligibleDomains.stream().anyMatch(d -> normalizedHint.equals(d.id()));
            if (!allowed) {
                throw new IdentityPluginException(403, "DOMAIN_NOT_AUTHORIZED",
                        "The account is not authorized to access domain [" + normalizedHint + "]", false);
            }
            return issueSessionTicket(account.getId(), normalizedHint);
        }
        if (eligibleDomains.size() == 1) {
            return issueSessionTicket(account.getId(), eligibleDomains.getFirst().id());
        }
        List<String> allowedIds = eligibleDomains.stream().map(DomainOption::id).toList();
        String ticket = LoginTicketStore.createDomainSelectionTicket(
                account.getId(), account.getLoginCode(), allowedIds, pluginId);
        return new PluginTicketIssueResult(ticket, true, LoginTicketStore.LOGIN_TICKET_TIMEOUT_SECONDS);
    }

    @Override
    public TicketRedemptionResult redeemTicket(String clientId, String deviceId, String ticket, String domainId) {
        ConsumedTicket consumed = LoginTicketStore.consume(ticket);
        if (consumed == null) {
            return TicketRedemptionResult.invalid();
        }
        if (!consumed.isDomainSelection()) {
            String tk = consumed.token();
            User user = SaTokenSession.getUserByToken(tk);
            if (user == null) {
                return TicketRedemptionResult.invalid();
            }
            if (userSvc.getUserDetailByUserId(user.getId(), user.getDomainId()) == null) {
                return TicketRedemptionResult.invalid();
            }
            return TicketRedemptionResult.signedIn(user, tk);
        }

        DomainSelectionPayload selection = consumed.domainSelection();
        if (selection == null || selection.userId() == null) {
            return TicketRedemptionResult.invalid();
        }
        UserSvc.AccountSummary enabled = userSvc.findEnabledAccount(selection.loginCode());
        if (enabled == null || !selection.userId().equals(enabled.id())) {
            return TicketRedemptionResult.invalid();
        }
        Set<String> allowedSet = Set.copyOf(selection.allowedDomainIds());
        List<DomainOption> currentDomains = eligibleDomainsFor(selection.userId(), allowedSet);
        if (currentDomains.isEmpty()) {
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
                return TicketRedemptionResult.chooseDomain(currentDomains, nextTicket);
            }
        } else {
            String target = chosenDomain;
            boolean stillEligible = currentDomains.stream().anyMatch(d -> target.equals(d.id()));
            if (!stillEligible) {
                return TicketRedemptionResult.invalid();
            }
        }

        UserDetail detail = userSvc.getUserDetailByUserId(selection.userId(), chosenDomain);
        if (detail == null) {
            return TicketRedemptionResult.invalid();
        }
        String tk = signInDomainUser(detail);
        return TicketRedemptionResult.signedIn(detail, tk);
    }

    private PluginTicketIssueResult issueSessionTicket(String userId, String domainId) {
        UserDetail detail = userSvc.getUserDetailByUserId(userId, domainId);
        if (detail == null) {
            throw new IdentityPluginException(403, "DOMAIN_NOT_AUTHORIZED",
                    "The user is not authorized to access domain [" + domainId + "]", false);
        }
        String ticket = LoginTicketStore.createTicket(signInDomainUser(detail));
        return new PluginTicketIssueResult(ticket, false, LoginTicketStore.LOGIN_TICKET_TIMEOUT_SECONDS);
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

    private String signInDomainUser(UserDetail detail) {
        userPermissionSvc.populateRoles(detail);
        SaTokenSession.removeExpiredTokens(detail.getId());
        StpUtil.login(detail.getId(), new SaLoginParameter().setIsShare(false).setIsConcurrent(true)
                .setExtra("domainId", detail.getDomainId()).setExtra("loginCode", detail.getLoginCode()).setExtra("userName", detail.getUserName())
                .setRightNowCreateTokenSession(true));
        StpUtil.getTokenSession().set(Constants.USER_KEY, detail);
        return StpUtil.getTokenValue();
    }

    @Override
    public User verifyToken(String token) {
        return SaTokenSession.getUserByToken(token);
    }

    @Override
    public String verifyTicket(String clientId, String deviceId, String ticket) {
        return LoginTicketStore.consumeTicket(ticket);
    }

    @Override
    public Object logout() {
        if (StpUtil.isLogin()) {
            StpUtil.logout();
        }
        return true;
    }
}
