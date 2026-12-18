package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter;
import com.fasterxml.jackson.annotation.JsonInclude;
import io.ontomato.dataengine.applications.ApplicationEntryEvents;
import jakarta.annotation.PostConstruct;
import java.time.OffsetDateTime;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.context.annotation.DependsOn;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.web.server.ResponseStatusException;

/**
 * Durable, strictly ordered platform lifecycle event stream exposed via {@code /platform/events/service}.
 * Producers lock the stream inside their own commit transaction so sequence order matches commit order.
 */
@Service
@DependsOn("jdbcInitDb")
public class PlatformEvents {
    public static final String TABLE = "sys_platform_event";
    public static final String ACCOUNT_DELETED = "account.deleted";
    public static final String MEMBER_REMOVED = "member.removed";
    public static final String DOMAIN_DELETED = "domain.deleted";
    public static final String APPLICATION_ENTRY_ROOTS_CHANGED = "application.entry-roots.changed";
    private static final long STREAM_LOCK_KEY = 60964989L;

    public interface PlatformEvent {
        String type();
        String sequence();
        String occurredAt();
    }

    public record AccountDeleted(String type, String sequence, String occurredAt, String userId)
            implements PlatformEvent {}

    public record MemberRemoved(String type, String sequence, String occurredAt,
                                String domainId, String userId, String membershipId,
                                @JsonInclude(JsonInclude.Include.NON_NULL) Long membershipSeq)
            implements PlatformEvent {}

    public record MembershipInstance(String membershipId, Long membershipSeq) {}

    public record DomainDeleted(String type, String sequence, String occurredAt,
                                String domainId, String domainName, String actorId, String actorLoginCode)
            implements PlatformEvent {}

    public record Page(List<PlatformEvent> events, String nextCursor, boolean hasMore) {}

    private final JdbcTemplate jdbc;

    public PlatformEvents(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @PostConstruct
    public void initialize() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS sys_platform_event (
                    sequence bigserial PRIMARY KEY,
                    event_type text NOT NULL,
                    occurred_at timestamptz NOT NULL DEFAULT now(),
                    payload jsonb NOT NULL
                )
                """);
    }

    public void lockStream() {
        if (!TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("Platform events require an active transaction");
        }
        lockStream(jdbc);
    }

    public static void lockStream(JdbcTemplate db) {
        // Preserve sequence order at commit across all platform event producers.
        db.execute("SELECT pg_advisory_xact_lock(" + STREAM_LOCK_KEY + ")");
    }

    public void appendAccountDeleted(Collection<String> userIds) {
        for (String id : userIds.stream().sorted().toList()) {
            jdbc.update(
                    "INSERT INTO sys_platform_event(event_type, payload) VALUES (?, ?::jsonb)",
                    ACCOUNT_DELETED,
                    JSON.toJSONString(JSONObject.of("userId", id), JSONWriter.Feature.WriteMapNullValue));
        }
    }

    public void appendMemberRemoved(String domainId, Map<String, MembershipInstance> membershipsByUser) {
        for (String userId : membershipsByUser.keySet().stream().sorted().toList()) {
            var membership = membershipsByUser.get(userId);
            if (membership.membershipId() == null || membership.membershipId().isBlank()
                    || membership.membershipSeq() == null || membership.membershipSeq() <= 0) {
                throw new IllegalArgumentException("Member removal requires a membership ID and sequence for user " + userId);
            }
            jdbc.update(
                    "INSERT INTO sys_platform_event(event_type, payload) VALUES (?, ?::jsonb)",
                    MEMBER_REMOVED,
                    JSON.toJSONString(JSONObject.of("domainId", domainId, "userId", userId,
                            "membershipId", membership.membershipId(), "membershipSeq", membership.membershipSeq()),
                            JSONWriter.Feature.WriteMapNullValue));
        }
    }

    public void appendDomainDeleted(String domainId, String domainName, String actorId, String actorLoginCode) {
        var payload = new JSONObject();
        payload.put("domainId", domainId);
        payload.put("domainName", domainName == null ? "" : domainName);
        payload.put("actorId", actorId);
        payload.put("actorLoginCode", actorLoginCode);
        jdbc.update(
                "INSERT INTO sys_platform_event(event_type, payload) VALUES (?, ?::jsonb)",
                DOMAIN_DELETED,
                JSON.toJSONString(payload, JSONWriter.Feature.WriteMapNullValue));
    }

    /** The application transaction holds the stream lock from before its first write. */
    public static Map<String, String> appendEntryRootsChanged(
            JdbcTemplate db, List<ApplicationEntryEvents.Event> changes) {
        if (changes.isEmpty()) return Map.of();
        return db.query("""
                INSERT INTO sys_platform_event(event_type, payload)
                SELECT ?, change FROM jsonb_array_elements(?::jsonb) AS changes(change)
                RETURNING sequence, payload ->> 'entryId' AS entry_id
                """, rs -> {
            var sequences = new LinkedHashMap<String, String>();
            while (rs.next()) sequences.put(rs.getString("entry_id"), rs.getString("sequence"));
            return sequences;
        }, APPLICATION_ENTRY_ROOTS_CHANGED, JSON.toJSONString(changes, JSONWriter.Feature.WriteMapNullValue));
    }

    public Page read(long after, int limit) {
        if (after < 0 || limit < 1 || limit > 500) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid platform event cursor or page size");
        }
        List<PlatformEvent> events = jdbc.query("""
                SELECT sequence, occurred_at, event_type, payload::text AS payload
                FROM sys_platform_event WHERE sequence > ? ORDER BY sequence LIMIT ?
                """, (row, index) -> {
            String sequence = row.getString("sequence");
            String occurredAt = row.getObject("occurred_at", OffsetDateTime.class).toInstant().toString();
            String type = row.getString("event_type");
            String rawPayload = row.getString("payload");
            return switch (type) {
                case ACCOUNT_DELETED -> {
                    var payload = JSON.parseObject(rawPayload);
                    yield new AccountDeleted(ACCOUNT_DELETED, sequence, occurredAt, payload.getString("userId"));
                }
                case MEMBER_REMOVED -> {
                    var payload = JSON.parseObject(rawPayload);
                    yield new MemberRemoved(MEMBER_REMOVED, sequence, occurredAt, payload.getString("domainId"),
                            payload.getString("userId"), payload.getString("membershipId"), payload.getLong("membershipSeq"));
                }
                case DOMAIN_DELETED -> {
                    var payload = JSON.parseObject(rawPayload);
                    yield new DomainDeleted(
                            DOMAIN_DELETED,
                            sequence,
                            occurredAt,
                            payload.getString("domainId"),
                            payload.getString("domainName"),
                            payload.getString("actorId"),
                            payload.getString("actorLoginCode"));
                }
                case APPLICATION_ENTRY_ROOTS_CHANGED -> {
                    var event = JSON.parseObject(rawPayload, ApplicationEntryEvents.Event.class);
                    yield new ApplicationEntryEvents.Event(
                            APPLICATION_ENTRY_ROOTS_CHANGED,
                            sequence,
                            occurredAt,
                            event.domainId(),
                            event.actorId(),
                            event.entryId(),
                            event.before(),
                            event.after());
                }
                default -> throw new IllegalStateException("Unexpected platform event type: " + type);
            };
        }, after, limit + 1);
        boolean hasMore = events.size() > limit;
        var page = List.copyOf(events.subList(0, Math.min(limit, events.size())));
        return new Page(page, page.isEmpty() ? Long.toString(after) : page.getLast().sequence(), hasMore);
    }
}
