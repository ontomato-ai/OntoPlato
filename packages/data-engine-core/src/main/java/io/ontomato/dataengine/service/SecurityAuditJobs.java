package io.ontomato.dataengine.service;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.sys.UserSvc;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

@Slf4j
@Component
public class SecurityAuditJobs {
    private record Alert(String id, String event, long occurredAt, int attempts) {}
    public record DailyReport(LocalDate day, List<Map<String, Object>> counts) {}

    private final JdbcTemplate jdbc;
    private final HttpClient http;
    private final URI webhook;
    private final boolean reports;

    public SecurityAuditJobs(JdbcTemplate jdbc,
            @Value("${ONTOMATO_SECURITY_ALERT_WEBHOOK:}") String webhook,
            @Value("${ONTOMATO_SECURITY_AUDIT_ENABLED:false}") boolean reports) {
        this.jdbc = jdbc;
        this.webhook = parseWebhook(webhook);
        this.reports = reports;
        this.http = this.webhook == null ? null : HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3))
                .followRedirects(HttpClient.Redirect.NEVER).build();
    }

    public boolean alertsEnabled() { return webhook != null; }

    public void enqueue(String eventId) {
        jdbc.update("INSERT INTO security_alert_outbox (event_id) VALUES (?) ON CONFLICT DO NOTHING", eventId);
    }

    @Scheduled(initialDelay = 30_000, fixedDelay = 15_000)
    void deliverAlerts() {
        if (webhook == null) return;
        for (int i = 0; i < 8; i++) {
            UUID lease = UUID.randomUUID();
            List<Alert> ready = jdbc.query("""
                    UPDATE security_alert_outbox o
                    SET available_at = now() + interval '30 seconds', attempts = o.attempts + 1, lease_token = ?
                    FROM (
                        SELECT event_id FROM security_alert_outbox WHERE delivered_at IS NULL AND available_at <= now()
                        ORDER BY available_at, event_id LIMIT 1 FOR UPDATE SKIP LOCKED
                    ) next, audit_log a WHERE o.event_id = next.event_id AND a.id = o.event_id
                    RETURNING o.event_id, a.operation, a.operate_time, o.attempts
                    """, (row, index) -> new Alert(row.getString(1), row.getString(2), row.getLong(3), row.getInt(4)), lease);
            if (ready.isEmpty()) break;
            Alert alert = ready.getFirst();
            try {
                HttpRequest request = HttpRequest.newBuilder(webhook).timeout(Duration.ofSeconds(4))
                        .header("Content-Type", "application/json")
                        .header("Idempotency-Key", alert.id())
                        .POST(HttpRequest.BodyPublishers.ofString(JSONObject.of("id", alert.id(), "event", alert.event(),
                                "occurredAt", alert.occurredAt(), "severity", "warning").toJSONString())).build();
                int status = http.send(request, HttpResponse.BodyHandlers.discarding()).statusCode();
                if (status < 200 || status >= 300) {
                    postpone(alert, lease);
                    continue;
                }
                jdbc.update("""
                        UPDATE security_alert_outbox SET delivered_at = now(), lease_token = NULL
                        WHERE event_id = ? AND lease_token = ?
                        """, alert.id(), lease);
            } catch (IOException deliveryFailure) {
                postpone(alert, lease);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                return;
            }
        }
    }

    private void postpone(Alert alert, UUID lease) {
        int delay = Math.min(3600, 15 * (1 << Math.min(8, alert.attempts())));
        jdbc.update("""
                UPDATE security_alert_outbox SET available_at = now() + ? * interval '1 second', lease_token = NULL
                WHERE event_id = ? AND lease_token = ?
                """, delay, alert.id(), lease);
        log.warn("Security alert delivery deferred eventId={} attempt={}", alert.id(), alert.attempts());
    }

    @Scheduled(initialDelay = 30_000, fixedDelay = 300_000)
    void generateReports() {
        if (!reports) return;
        LocalDate today = LocalDate.now(ZoneOffset.UTC);
        for (int offset = 1; offset <= 7; offset++) {
            LocalDate day = today.minusDays(offset);
            long start = day.atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli();
            long end = day.plusDays(1).atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli();
            jdbc.update("""
                    INSERT INTO security_audit_daily_report (report_date, event_counts)
                    SELECT ?, COALESCE(json_agg(summary ORDER BY event, result), '[]'::json)::text
                    FROM (
                        SELECT operation AS event, description AS result, count(*) AS count
                        FROM audit_log WHERE bussiness = 'SECURITY' AND operate_time >= ? AND operate_time < ?
                        AND NOT EXISTS (SELECT 1 FROM security_audit_daily_report WHERE report_date = ?)
                        GROUP BY operation, description
                    ) summary
                    ON CONFLICT DO NOTHING
                    """, day, start, end, day);
        }
    }

    public DailyReport readReport(LocalDate day) {
        UserSvc.requireSuperAdmin();
        if (day == null || !day.isBefore(LocalDate.now(ZoneOffset.UTC))) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "A completed UTC report date is required");
        }
        var reportsForDay = jdbc.queryForList("SELECT event_counts FROM security_audit_daily_report WHERE report_date = ?",
                String.class, day);
        if (reportsForDay.isEmpty()) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Audit report is not yet available");
        List<Map<String, Object>> counts = new ArrayList<>(JSON.parseArray(reportsForDay.getFirst(), JSONObject.class));
        return new DailyReport(day, counts);
    }

    private static URI parseWebhook(String value) {
        if (value.isBlank()) return null;
        URI uri = URI.create(value);
        if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null || uri.getRawUserInfo() != null
                || uri.getRawFragment() != null || uri.getRawQuery() != null) {
            throw new IllegalArgumentException("Security alert webhook must be an HTTPS endpoint without credentials or parameters");
        }
        return uri;
    }
}
