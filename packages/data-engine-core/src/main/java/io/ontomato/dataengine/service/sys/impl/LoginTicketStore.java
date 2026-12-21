package io.ontomato.dataengine.service.sys.impl;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.time.Instant;
import java.time.Clock;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

import com.alibaba.fastjson2.JSON;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** Issues and atomically consumes purpose-bound, expiring login state. */
@Component
public final class LoginTicketStore {
    public static final int LOGIN_TICKET_TIMEOUT_SECONDS = 300;
    private static final Duration TICKET_LIFETIME = Duration.ofSeconds(LOGIN_TICKET_TIMEOUT_SECONDS);

    public record DomainSelectionPayload(String userId, String loginCode, List<String> allowedDomainIds, String pluginId) {}
    public record ConsumedTicket(String token, DomainSelectionPayload domainSelection) {
        public boolean isDomainSelection() { return domainSelection != null; }
    }

    private record LocalState(String json, String binding, Instant expiresAt) {}
    private final JdbcTemplate jdbc;
    private final Clock clock;
    private static final ConcurrentHashMap<String, LocalState> LOCAL = new ConcurrentHashMap<>();

    public LoginTicketStore() {
        this(Clock.systemUTC());
    }

    public LoginTicketStore(Clock clock) {
        this.jdbc = null;
        this.clock = clock;
    }

    @Autowired
    public LoginTicketStore(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
        this.clock = Clock.systemUTC();
    }

    public String createTicket(String token) {
        return issue("login", "", new ConsumedTicket(token, null), TICKET_LIFETIME);
    }

    public String createBrowserHandoff(String ticket) {
        return issue("browser", "", ticket, TICKET_LIFETIME);
    }

    public String consumeBrowserHandoff(String handle) {
        return consume("browser", handle, "", String.class);
    }

    public String createDomainSelectionTicket(String userId, String loginCode, List<String> allowed, String pluginId) {
        return issue("login", "", new ConsumedTicket(null, new DomainSelectionPayload(userId, loginCode,
                allowed == null ? List.of() : List.copyOf(allowed), pluginId)), TICKET_LIFETIME);
    }

    public ConsumedTicket consume(String ticket) {
        return consume("login", ticket, "", ConsumedTicket.class);
    }

    public String consumeTicket(String ticket) {
        ConsumedTicket result = consume(ticket);
        return result == null ? null : result.token();
    }

    public String issue(String purpose, String binding, Object payload, Duration ttl) {
        String handle = UUID.randomUUID().toString();
        String key = digest(handle);
        String json = JSON.toJSONString(payload);
        if (jdbc == null) {
            LOCAL.put(purpose + key, new LocalState(json, binding, clock.instant().plus(ttl)));
        } else {
            jdbc.update("""
                    INSERT INTO sys_one_time_state (key_digest, purpose, binding, payload, expires_at)
                    VALUES (?, ?, ?, ?, now() + ? * interval '1 second')
                    """, key, purpose, binding, json, ttl.toSeconds());
        }
        return handle;
    }

    public <T> T consume(String purpose, String handle, String binding, Class<T> type) {
        if (handle == null || !handle.matches("[0-9a-f-]{36}")) return null;
        String key = digest(handle);
        if (jdbc == null) {
            LocalState state = LOCAL.get(purpose + key);
            return state != null && state.expiresAt().isAfter(clock.instant()) && binding.equals(state.binding())
                    && LOCAL.remove(purpose + key, state) ? JSON.parseObject(state.json(), type) : null;
        }
        var rows = jdbc.queryForList("""
                DELETE FROM sys_one_time_state
                WHERE key_digest = ? AND purpose = ? AND binding = ? AND expires_at > now()
                RETURNING payload
                """, String.class, key, purpose, binding);
        return rows.isEmpty() ? null : JSON.parseObject(rows.getFirst(), type);
    }

    @Scheduled(initialDelay = 60_000, fixedDelay = 60_000)
    void cleanExpired() {
        if (jdbc == null) return;
        jdbc.update("""
                DELETE FROM sys_one_time_state WHERE key_digest IN (
                    SELECT key_digest FROM sys_one_time_state WHERE expires_at <= now()
                    ORDER BY expires_at LIMIT 1000 FOR UPDATE SKIP LOCKED
                )
                """);
    }

    private static String digest(String value) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException failure) {
            throw new IllegalStateException(failure);
        }
    }
}
