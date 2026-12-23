package io.ontomato.dataengine.service.sys;

import java.util.List;
import java.util.Set;

import org.springframework.http.ResponseEntity;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.UpstreamCredential;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.VerifiedExternalIdentity;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc.DomainOption;

import jakarta.servlet.http.HttpServletRequest;

public interface SSOSvc {

    /** Marker carried by an unsigned multi-domain login result when a password plugin restricts allowed domains. */
    interface RestrictedDomainLogin {
        Set<String> allowedDomains();
    }

    record PluginTicketIssueResult(String ticket, boolean requiresDomainSelection, int expiresInSeconds) {}

    record TicketRedemptionResult(boolean valid, boolean requiresDomainSelection, User user, String tk,
            List<DomainOption> domains, String selectionTicket) {

        public static TicketRedemptionResult invalid() {
            return new TicketRedemptionResult(false, false, null, null, null, null);
        }

        public static TicketRedemptionResult signedIn(User user, String tk) {
            return new TicketRedemptionResult(true, false, user, tk, null, null);
        }

        public static TicketRedemptionResult chooseDomain(List<DomainOption> domains, String selectionTicket) {
            return new TicketRedemptionResult(true, true, null, null, domains, selectionTicket);
        }
    }

    ResponseEntity<?> auth(HttpServletRequest request, String clientId, String deviceId, String back);

    String verifyTicket(String clientId, String deviceId, String ticket);

    default TicketRedemptionResult redeemTicket(String clientId, String deviceId, String ticket, String domainId) {
        throw new UnsupportedOperationException("redeemTicket is not implemented");
    }

    User doLogin(String loginCode, String passwd, String domainId);

    default User doLogin(String loginCode, String passwd, String domainId, String newPassword) {
        return doLogin(loginCode, passwd, domainId);
    }

    default User loginWithVerifiedChallenge(String loginCode, String password, String domainId, String newPassword) {
        throw new UnsupportedOperationException("Challenge sign-in is unavailable");
    }

    default PluginTicketIssueResult issuePluginLoginTicket(VerifiedExternalIdentity identity, String pluginId, String domainHint) {
        throw new UnsupportedOperationException("issuePluginLoginTicket is not implemented");
    }

    default PluginTicketIssueResult issuePluginLoginTicket(
            VerifiedExternalIdentity identity,
            String pluginId,
            String domainHint,
            List<UpstreamCredential> upstreamCredentials) {
        return issuePluginLoginTicket(identity, pluginId, domainHint);
    }

    User verifyToken(String token);

    Object logout();

}
