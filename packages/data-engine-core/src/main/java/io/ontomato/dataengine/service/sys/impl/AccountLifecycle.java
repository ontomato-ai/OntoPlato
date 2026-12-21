package io.ontomato.dataengine.service.sys.impl;

import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;

import cn.dev33.satoken.stp.StpUtil;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

@Component
public class AccountLifecycle {
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final boolean enabled;

    public boolean enabled() { return enabled; }

    public AccountLifecycle(JdbcTemplate jdbc, TransactionTemplate transactions,
            @Value("${ONTOMATO_ACCOUNT_LIFECYCLE_ENABLED:false}") boolean enabled) {
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.enabled = enabled;
    }

    public void configure(String userId, Instant expiresAt, Integer idleDays) {
        if (!enabled) throw new ResponseStatusException(HttpStatus.CONFLICT, "Account lifecycle policy is disabled");
        if ((expiresAt != null && !expiresAt.isAfter(Instant.now()))
                || (idleDays != null && (idleDays < 1 || idleDays > 3650))) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid account lifecycle policy");
        }
        if (expiresAt == null && idleDays == null) {
            jdbc.update("DELETE FROM sys_account_lifecycle WHERE user_id = ?", userId);
        } else {
            OffsetDateTime expiry = expiresAt == null ? null : expiresAt.atOffset(ZoneOffset.UTC);
            jdbc.update("""
                    INSERT INTO sys_account_lifecycle (user_id, expires_at, idle_days, due_at)
                    VALUES (?, ?, ?, LEAST(CAST(? AS timestamp with time zone), now() + CAST(? AS integer) * interval '1 day'))
                    ON CONFLICT (user_id) DO UPDATE SET expires_at = EXCLUDED.expires_at, idle_days = EXCLUDED.idle_days,
                      due_at = EXCLUDED.due_at, suspended = false
                    """, userId, expiry, idleDays, expiry, idleDays);
        }
        StpUtil.logout(userId);
    }

    /** Refresh inactivity after successful interactive sign-in and cap the new session at account expiry. */
    public Long signInTimeout(String userId) {
        if (!enabled) return null;
        var result = jdbc.query("""
                UPDATE sys_account_lifecycle SET due_at = LEAST(expires_at, now() + idle_days * interval '1 day')
                WHERE user_id = ? AND NOT suspended AND due_at > now()
                RETURNING GREATEST(1, CEIL(EXTRACT(EPOCH FROM due_at - now())))::bigint
                """, (row, index) -> row.getLong(1), userId);
        if (!result.isEmpty()) return result.getFirst();
        requireCurrent(userId);
        return null;
    }

    public void requireCurrent(String userId) {
        if (!enabled) return;
        Boolean expired = jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM sys_account_lifecycle WHERE user_id = ? AND (suspended OR due_at <= now()))
                """, Boolean.class, userId);
        if (Boolean.TRUE.equals(expired)) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Account lifecycle policy prevents sign-in");
        }
    }

    public void configureMember(String domainId, String userId, Instant expiry, Integer idleDays) {
        validateScope(expiry, idleDays);
        String id = scopedId("SELECT id FROM sys_domain_membership WHERE domain_id = ? AND user_id = ?", domainId, userId);
        if (expiry == null && idleDays == null) {
            jdbc.update("DELETE FROM sys_member_lifecycle WHERE membership_id = ?", id);
        } else {
            var at = expiry == null ? null : expiry.atOffset(ZoneOffset.UTC);
            jdbc.update("""
                    INSERT INTO sys_member_lifecycle (membership_id, expires_at, idle_days, due_at)
                    VALUES (?, ?, ?, LEAST(CAST(? AS timestamptz), now() + CAST(? AS integer) * interval '1 day'))
                    ON CONFLICT (membership_id) DO UPDATE SET expires_at = EXCLUDED.expires_at,
                      idle_days = EXCLUDED.idle_days, due_at = EXCLUDED.due_at
                    """, id, at, idleDays, at, idleDays);
        }
        var sessions = StpUtil.getSessionByLoginId(userId, false);
        if (sessions == null) return;
        for (var terminal : sessions.terminalListCopy()) {
            String token = terminal.getTokenValue();
            var session = StpUtil.stpLogic.getTokenSessionByToken(token, false);
            if (session != null && session.get(io.ontomato.dataengine.util.SystemUtils.USER_KEY)
                    instanceof io.ontomato.dataengine.core.bean.User user && domainId.equals(user.getDomainId())) {
                StpUtil.kickoutByTokenValue(token);
            }
        }
    }

    public void configureServiceKey(String domainId, String keyId, Instant expiry) {
        validateScope(expiry, null);
        String id = scopedId("SELECT id FROM sys_api_key WHERE domain_id = ? AND id = ?", domainId, keyId);
        if (expiry == null) {
            jdbc.update("DELETE FROM sys_service_key_lifecycle WHERE key_id = ?", id);
        } else {
            jdbc.update("""
                    INSERT INTO sys_service_key_lifecycle (key_id, expires_at) VALUES (?, ?)
                    ON CONFLICT (key_id) DO UPDATE SET expires_at = EXCLUDED.expires_at
                    """, id, expiry.atOffset(ZoneOffset.UTC));
        }
    }

    public Long memberSignIn(String userId, String domainId) {
        if (!enabled || domainId == null) return null;
        var lifetime = jdbc.queryForList("""
                UPDATE sys_member_lifecycle p SET due_at = LEAST(p.expires_at, now() + p.idle_days * interval '1 day')
                FROM sys_domain_membership m WHERE p.membership_id = m.id AND m.user_id = ? AND m.domain_id = ?
                  AND p.due_at > now()
                RETURNING GREATEST(1, CEIL(EXTRACT(EPOCH FROM p.due_at - now())))::bigint
                """, Long.class, userId, domainId);
        if (!lifetime.isEmpty()) return lifetime.getFirst();
        if (!allowsMember(userId, domainId)) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Domain membership lifecycle prevents sign-in");
        }
        return null;
    }

    public boolean allowsMember(String userId, String domainId) {
        return !enabled || domainId == null || !Boolean.TRUE.equals(jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM sys_member_lifecycle p JOIN sys_domain_membership m ON m.id = p.membership_id
                  WHERE m.user_id = ? AND m.domain_id = ? AND p.due_at <= now())
                """, Boolean.class, userId, domainId));
    }

    public boolean allowsServiceKey(String id) {
        return !enabled || !Boolean.TRUE.equals(jdbc.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM sys_service_key_lifecycle WHERE key_id = ? AND expires_at <= now())
                """, Boolean.class, id));
    }

    private void validateScope(Instant expiry, Integer days) {
        if (!enabled) throw new ResponseStatusException(HttpStatus.CONFLICT, "Account lifecycle policy is disabled");
        if ((expiry != null && !expiry.isAfter(Instant.now())) || (days != null && (days < 1 || days > 3650))) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid account lifecycle policy");
        }
    }

    private String scopedId(String query, String domainId, String id) {
        if (domainId == null || id == null || id.isBlank()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "A domain and target are required");
        }
        return jdbc.queryForList(query, String.class, domainId, id).stream().findFirst()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
    }

    @Scheduled(initialDelay = 60_000, fixedDelay = 60_000)
    void suspendDueAccounts() {
        if (!enabled) return;
        List<String> suspended = transactions.execute(status -> {
            List<String> due = jdbc.queryForList("""
                    UPDATE sys_account_lifecycle p SET suspended = true
                    FROM (
                      SELECT user_id FROM sys_account_lifecycle WHERE NOT suspended AND due_at <= now()
                      ORDER BY due_at LIMIT 100 FOR UPDATE SKIP LOCKED
                    ) batch WHERE p.user_id = batch.user_id RETURNING p.user_id
                    """, String.class);
            jdbc.batchUpdate("UPDATE sys_user SET enable = 0 WHERE id = ? AND active = 1",
                    due.stream().map(id -> new Object[]{id}).toList());
            return due;
        });
        if (suspended != null) suspended.forEach(StpUtil::logout);
    }
}
