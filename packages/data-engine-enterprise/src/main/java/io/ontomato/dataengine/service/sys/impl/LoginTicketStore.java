package io.ontomato.dataengine.service.sys.impl;

import java.util.Arrays;
import java.util.List;
import java.util.UUID;

import io.ontomato.dataengine.core.utils.CommUtils;

import cn.dev33.satoken.session.SaSession;
import cn.dev33.satoken.session.SaSessionCustomUtil;

/**
 * One-time issuing and redemption of local login tickets (the sole owner).
 *
 * <p>A ticket here is the product's own one-time local login credential: on issuing, the already-established local login token
 * is written into a dedicated SaSession, and on redemption the token is taken out and the session deleted; it can be used only once and has a limited validity period.
 * A Service Ticket from an external CAS is not a ticket here and must not be passed straight into the redemption entry point.
 *
 * <p>Product boundary: one-time-ness holds within a single running instance -- the read and delete of a redemption run atomically under a process lock,
 * with the in-memory session as the source of truth; redemption does not create a new session for an invalid ticket. The session ID always concatenates a per-process random namespace
 * (the browser holds only the random ticket part); the namespace changes after a process restart, so an old ticket, even if
 * left behind by the asynchronous persistence of SaTokenDaoImpl 3.1.4 and read back on restart recovery, still has a session key in the old namespace
 * and naturally cannot match; unredeemed tickets become invalid after a restart, and consumed tickets never become valid again through asynchronous persistence or a restart.
 */
public final class LoginTicketStore {

    /** Ticket validity period (seconds), consistent with the existing /sso/login redirect ticket */
    public static final int LOGIN_TICKET_TIMEOUT_SECONDS = 300;

    /** Key that carries the login token in the ticket session */
    static final String TOKEN_KEY = "TOKEN";

    static final String KIND_KEY = "KIND";
    static final String KIND_SESSION = "SESSION";
    static final String KIND_DOMAIN_SELECTION = "DOMAIN_SELECTION";
    static final String USER_ID_KEY = "USER_ID";
    static final String LOGIN_CODE_KEY = "LOGIN_CODE";
    static final String ALLOWED_DOMAINS_KEY = "ALLOWED_DOMAINS";
    static final String PLUGIN_ID_KEY = "PLUGIN_ID";

    public record DomainSelectionPayload(String userId, String loginCode, List<String> allowedDomainIds, String pluginId) {}

    public record ConsumedTicket(String token, DomainSelectionPayload domainSelection) {
        public boolean isDomainSelection() {
            return domainSelection != null;
        }
    }

    /** Single-instance redemption lock: makes the read and delete of the same ticket atomic so that only one concurrent redemption succeeds */
    private static final Object CONSUME_LOCK = new Object();

    /**
     * Per-process random namespace. Session ID = namespace + ticket, concatenated the same way for create/read/delete;
     * the browser gets only the ticket part and cannot construct or reuse a session of another process (including this process before a restart).
     */
    private static final String SESSION_NAMESPACE = UUID.randomUUID().toString() + ":";

    private LoginTicketStore() {
    }

    /**
     * Session ID concatenation. A package-visible test seam, not a public extension surface: this class is final and the method is not public,
     * so cross-package code cannot call it; production callers always go through create/consume. Tests use it through SaTokenDao
     * to observe session presence and the limited validity period.
     */
    static String sessionId(String ticket) {
        return SESSION_NAMESPACE + ticket;
    }

    /**
     * Issues a one-time ticket for an already-established local login.
     *
     * @param token the already-established local login token
     * @return the one-time ticket
     */
    public static String createTicket(String token) {
        String ticket = UUID.randomUUID().toString();
        SaSession session = SaSessionCustomUtil.getSessionById(sessionId(ticket), true);
        session.set(KIND_KEY, KIND_SESSION);
        session.set(TOKEN_KEY, token);
        session.updateTimeout(LOGIN_TICKET_TIMEOUT_SECONDS);
        return ticket;
    }

    /**
     * Issues a one-time domain-selection continuation ticket for redirect login when an authenticated user belongs
     * to multiple eligible domains. Holds no active Sa-Token session yet.
     */
    public static String createDomainSelectionTicket(String userId, String loginCode,
            List<String> allowedDomainIds, String pluginId) {
        String ticket = UUID.randomUUID().toString();
        SaSession session = SaSessionCustomUtil.getSessionById(sessionId(ticket), true);
        session.set(KIND_KEY, KIND_DOMAIN_SELECTION);
        session.set(USER_ID_KEY, userId);
        session.set(LOGIN_CODE_KEY, loginCode);
        session.set(ALLOWED_DOMAINS_KEY, allowedDomainIds == null ? "" : String.join("\n", allowedDomainIds));
        session.set(PLUGIN_ID_KEY, pluginId == null ? "" : pluginId);
        session.updateTimeout(LOGIN_TICKET_TIMEOUT_SECONDS);
        return ticket;
    }

    /**
     * Redeems a one-time ticket of either kind ({@code SESSION} or {@code DOMAIN_SELECTION}) atomically under the
     * single-instance lock. Returns null when the ticket is empty, missing, expired or already consumed.
     */
    public static ConsumedTicket consume(String ticket) {
        if (CommUtils.isEmpty(ticket)) {
            return null;
        }
        synchronized (CONSUME_LOCK) {
            SaSession session = SaSessionCustomUtil.getSessionById(sessionId(ticket), false);
            if (session == null) {
                return null;
            }
            String kind = (String) session.get(KIND_KEY);
            String token = (String) session.get(TOKEN_KEY);
            String userId = (String) session.get(USER_ID_KEY);
            String loginCode = (String) session.get(LOGIN_CODE_KEY);
            String allowedRaw = (String) session.get(ALLOWED_DOMAINS_KEY);
            String pluginId = (String) session.get(PLUGIN_ID_KEY);
            SaSessionCustomUtil.deleteSessionById(sessionId(ticket));

            if (KIND_DOMAIN_SELECTION.equals(kind)) {
                if (CommUtils.isEmpty(userId)) {
                    return null;
                }
                List<String> allowed = (allowedRaw == null || allowedRaw.isEmpty())
                        ? List.of()
                        : Arrays.stream(allowedRaw.split("\n")).filter(s -> !s.isBlank()).toList();
                return new ConsumedTicket(null, new DomainSelectionPayload(userId, loginCode, allowed, pluginId));
            }
            if (CommUtils.isEmpty(token)) {
                return null;
            }
            return new ConsumedTicket(token, null);
        }
    }

    /**
     * Redeems a one-time SESSION ticket. Returns null when the session does not exist, the ticket is empty,
     * is a domain-selection ticket, or the session has no token.
     *
     * @param ticket the one-time ticket (external input submitted by the browser, possibly empty)
     * @return the corresponding local login token, or null when invalid
     */
    public static String consumeTicket(String ticket) {
        ConsumedTicket consumed = consume(ticket);
        return consumed == null ? null : consumed.token();
    }
}
