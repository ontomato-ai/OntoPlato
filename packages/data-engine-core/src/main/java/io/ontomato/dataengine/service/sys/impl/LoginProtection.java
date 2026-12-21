package io.ontomato.dataengine.service.sys.impl;

import java.nio.charset.StandardCharsets;
import java.net.InetAddress;
import java.net.UnknownHostException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.Set;
import java.util.stream.Collectors;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

@Component
public class LoginProtection {
    private final JdbcTemplate jdbc;
    private final boolean enabled;
    private final int failures;
    private final int sourceAttempts;
    private final Set<String> trustedProxies;

    public LoginProtection(JdbcTemplate jdbc,
            @Value("${ONTOMATO_LOGIN_PROTECTION_ENABLED:false}") boolean enabled,
            @Value("${ONTOMATO_LOGIN_FAILURE_LIMIT:6}") int failures,
            @Value("${ONTOMATO_LOGIN_SOURCE_PER_MINUTE:60}") int sourceAttempts,
            @Value("${ONTOMATO_LOGIN_TRUSTED_PROXY:}") String trustedProxy) {
        if (failures < 1 || failures > 10 || sourceAttempts < 1) {
            throw new IllegalArgumentException("Invalid login throttling limits");
        }
        this.jdbc = jdbc;
        this.enabled = enabled;
        this.failures = failures;
        this.sourceAttempts = sourceAttempts;
        this.trustedProxies = trustedProxy.isBlank() ? Set.of() : addressesOf(trustedProxy);
    }

    public boolean checkSource(HttpServletRequest request) {
        if (!enabled) return false;
        Integer count = jdbc.queryForObject("""
                INSERT INTO sys_login_throttle AS throttle (kind, subject, attempts, window_end)
                VALUES ('source', ?, 1, now() + interval '1 minute')
                ON CONFLICT (kind, subject) DO UPDATE SET
                  attempts = CASE WHEN throttle.window_end <= now() THEN 1 ELSE LEAST(throttle.attempts, ?) + 1 END,
                  window_end = CASE WHEN throttle.window_end <= now() THEN EXCLUDED.window_end ELSE throttle.window_end END
                RETURNING attempts
                """, Integer.class, key(clientAddress(request)), sourceAttempts);
        if (count != null && count > sourceAttempts) throw throttled();
        return count != null && count >= Math.max(2, sourceAttempts / 2);
    }

    public boolean captchaForAccount(String loginCode) {
        if (!enabled || loginCode == null || loginCode.isBlank()) return false;
        Boolean required = jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM sys_login_throttle WHERE kind = 'account'
                AND subject = ? AND window_end > now() AND attempts >= ? AND locked_until IS NULL)
                """, Boolean.class, key(loginCode), Math.max(1, Math.min(3, failures - 1)));
        return Boolean.TRUE.equals(required);
    }

    public String clientAddress(HttpServletRequest request) {
        String source = request.getRemoteAddr();
        String forwarded = request.getHeader("X-Real-IP");
        if (trustedProxies.contains(source) && forwarded != null && forwarded.matches("[0-9a-fA-F:.]{1,45}")) {
            return forwarded;
        }
        return source;
    }

    public void checkAccount(String loginCode) {
        if (!enabled || loginCode == null || loginCode.isBlank()) return;
        Boolean locked = jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM sys_login_throttle
                WHERE kind = 'account' AND subject = ? AND locked_until > now())
                """, Boolean.class, key(loginCode));
        if (Boolean.TRUE.equals(locked)) throw throttled();
    }

    public void failure(String loginCode) {
        if (!enabled || loginCode == null || loginCode.isBlank()) return;
        Boolean locked = jdbc.queryForObject("""
                INSERT INTO sys_login_throttle AS throttle (kind, subject, attempts, window_end, locked_until)
                VALUES ('account', ?, 1, now() + interval '24 hours',
                        CASE WHEN ? = 1 THEN now() + interval '20 minutes' END)
                ON CONFLICT (kind, subject) DO UPDATE SET
                  attempts = CASE WHEN throttle.window_end <= now() OR throttle.locked_until <= now()
                                  THEN 1 ELSE LEAST(throttle.attempts + 1, ?) END,
                  window_end = CASE WHEN throttle.window_end <= now() OR throttle.locked_until <= now()
                                    THEN EXCLUDED.window_end ELSE throttle.window_end END,
                  locked_until = CASE WHEN throttle.locked_until > now() THEN throttle.locked_until
                                      WHEN throttle.window_end <= now() OR throttle.locked_until <= now()
                                        THEN EXCLUDED.locked_until
                                      WHEN throttle.attempts + 1 >= ? THEN now() + interval '20 minutes'
                                 END
                RETURNING locked_until IS NOT NULL
                """, Boolean.class, key(loginCode), failures, failures, failures);
        if (Boolean.TRUE.equals(locked)) throw throttled();
    }

    public void clear(String loginCode) {
        if (!enabled || loginCode == null || loginCode.isBlank()) return;
        jdbc.update("DELETE FROM sys_login_throttle WHERE kind = 'account' AND subject = ?", key(loginCode));
    }

    @Scheduled(initialDelay = 60_000, fixedDelay = 60_000)
    void expireCounters() {
        if (!enabled) return;
        jdbc.update("""
                DELETE FROM sys_login_throttle t USING (
                  SELECT kind, subject FROM sys_login_throttle WHERE window_end <= now()
                    AND (locked_until IS NULL OR locked_until <= now())
                  ORDER BY window_end LIMIT 1000 FOR UPDATE SKIP LOCKED
                ) expired WHERE t.kind = expired.kind AND t.subject = expired.subject
                """);
    }

    private static ResponseStatusException throttled() {
        return new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS, "Too many sign-in attempts");
    }

    private static Set<String> addressesOf(String host) {
        try {
            return Arrays.stream(InetAddress.getAllByName(host)).map(InetAddress::getHostAddress)
                    .collect(Collectors.toUnmodifiableSet());
        } catch (UnknownHostException failure) {
            throw new IllegalArgumentException("Could not resolve the configured login proxy", failure);
        }
    }

    private static String key(String value) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }
}
