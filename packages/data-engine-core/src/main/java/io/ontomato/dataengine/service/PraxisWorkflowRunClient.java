package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Locale;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/**
 * Calls Praxis internal workflow-run administration endpoints when workflow revisions change.
 *
 * <p>Praxis is the single source of truth for active runs and termination reasons. When Praxis is
 * not configured on a deployment, queries return 0 and termination is skipped silently.</p>
 */
@Slf4j
@Service
public class PraxisWorkflowRunClient {

    public enum TerminationCause {
        SUPERSEDED("superseded"),
        DEACTIVATED("deactivated"),
        DELETED("deleted");

        private final String wire;

        TerminationCause(String wire) {
            this.wire = wire;
        }

        public String wire() {
            return wire;
        }
    }

    public record TerminationResult(int terminatedCount, String warning) {}

    private static final int MAX_ATTEMPTS = 3;
    private static final long[] RETRY_BACKOFF_MS = { 200L, 600L };

    private final String baseUrl;
    private final String adminToken;
    private final HttpClient http;
    private final long[] retryBackoffMs;

    @Autowired
    public PraxisWorkflowRunClient(
            @Value("${ONTOPRAXIS_BASE_URL:}") String baseUrl,
            @Value("${ONTOPRAXIS_ADMIN_TOKEN:}") String adminToken) {
        this(
                baseUrl,
                adminToken,
                HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build(),
                RETRY_BACKOFF_MS);
    }

    PraxisWorkflowRunClient(
            String baseUrl,
            String adminToken,
            HttpClient http,
            long[] retryBackoffMs) {
        this.baseUrl = trim(baseUrl);
        this.adminToken = trim(adminToken);
        this.http = http;
        this.retryBackoffMs = retryBackoffMs;
    }

    public boolean isConfigured() {
        return baseUrl != null && adminToken != null;
    }

    /**
     * Count non-terminal runs for one workflow in a domain.
     *
     * <p>Returns {@code 0} when Praxis is unconfigured or the domain is not registered; returns
     * {@code null} when Praxis is configured but the count request fails so callers avoid falsely
     * claiming zero affected runs.</p>
     */
    public Integer countActiveRuns(String domainId, String workflowId) {
        if (!isConfigured()) {
            return 0;
        }
        if (isBlank(domainId) || isBlank(workflowId)) {
            return 0;
        }
        try {
            HttpResponse<String> response = http.send(
                    buildCountRequest(domainId, workflowId),
                    HttpResponse.BodyHandlers.ofString());
            int status = response.statusCode();
            String body = response.body() == null ? "" : response.body();
            if (status == 404) {
                return 0;
            }
            if (status >= 200 && status < 300) {
                JSONObject parsed = JSON.parseObject(body);
                Integer count = parsed == null ? null : parsed.getInteger("count");
                if (count != null && count >= 0) {
                    return count;
                }
                log.warn("Praxis active-run count returned invalid payload for domain {} workflow {}: {}",
                        domainId, workflowId, abbreviate(body));
                return null;
            }
            log.warn("Praxis active-run count failed for domain {} workflow {}: HTTP {} {}",
                    domainId, workflowId, status, abbreviate(body));
            return null;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            log.warn("Praxis active-run count interrupted for domain {} workflow {}", domainId, workflowId);
            return null;
        } catch (Exception error) {
            log.warn("Praxis active-run count failed for domain {} workflow {}: {}",
                    domainId, workflowId, error.getMessage());
            return null;
        }
    }

    /**
     * Synchronously request Praxis to terminate active runs affected by a workflow lifecycle change.
     *
     * <p>Retries transient network and 5xx failures up to {@value #MAX_ATTEMPTS} attempts. Never
     * throws to roll back an already committed workflow change; surfaces a localized operator
     * warning instead.</p>
     */
    public TerminationResult terminateActiveRuns(
            String domainId,
            String workflowId,
            TerminationCause cause,
            Integer newVersion,
            String locale) {
        if (!isConfigured() || isBlank(domainId) || isBlank(workflowId)) {
            return new TerminationResult(0, null);
        }
        HttpRequest request = buildTerminateRequest(domainId, workflowId, cause, newVersion, locale);
        String lastError = null;
        for (int attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
            try {
                HttpResponse<String> response = http.send(request, HttpResponse.BodyHandlers.ofString());
                int status = response.statusCode();
                String body = response.body() == null ? "" : response.body();
                if (status >= 200 && status < 300) {
                    JSONObject parsed = JSON.parseObject(body);
                    int count = parsed == null || parsed.getInteger("terminatedCount") == null
                            ? 0
                            : parsed.getInteger("terminatedCount");
                    return new TerminationResult(count, null);
                }
                lastError = "HTTP " + status + " " + abbreviate(body);
                if (status < 500) {
                    break;
                }
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                lastError = "interrupted";
                break;
            } catch (Exception error) {
                lastError = error.getMessage() == null ? error.getClass().getSimpleName() : error.getMessage();
            }
            if (attempt < MAX_ATTEMPTS) {
                long delayMs = retryBackoffMs[Math.min(attempt - 1, retryBackoffMs.length - 1)];
                if (delayMs > 0) {
                    try {
                        Thread.sleep(delayMs);
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                        lastError = "interrupted";
                        break;
                    }
                }
            }
        }
        log.warn("Praxis failed to terminate {} runs for domain {} workflow {} (newVersion={}): {}",
                cause.wire(), domainId, workflowId, newVersion, lastError);
        return new TerminationResult(0, failureWarning(cause, locale, lastError));
    }

    HttpRequest buildCountRequest(String domainId, String workflowId) {
        String uri = trimSlash(baseUrl)
                + "/internal/domains/" + encodePathSegment(domainId)
                + "/workflows/" + encodePathSegment(workflowId)
                + "/active-runs/count";
        return HttpRequest.newBuilder(URI.create(uri))
                .timeout(Duration.ofSeconds(10))
                .header("accept", "application/json")
                .header(PraxisServiceAuthentication.HEADER, adminToken)
                .GET()
                .build();
    }

    HttpRequest buildTerminateRequest(
            String domainId,
            String workflowId,
            TerminationCause cause,
            Integer newVersion,
            String locale) {
        String uri = trimSlash(baseUrl)
                + "/internal/domains/" + encodePathSegment(domainId)
                + "/workflows/" + encodePathSegment(workflowId)
                + "/terminate-runs";
        JSONObject payload = new JSONObject();
        payload.put("cause", cause.wire());
        if (cause == TerminationCause.SUPERSEDED && newVersion != null) {
            payload.put("newVersion", newVersion);
        }
        if (!isBlank(locale)) {
            payload.put("locale", locale.trim());
        }
        return HttpRequest.newBuilder(URI.create(uri))
                .timeout(Duration.ofSeconds(10))
                .header("content-type", "application/json")
                .header("accept", "application/json")
                .header(PraxisServiceAuthentication.HEADER, adminToken)
                .POST(HttpRequest.BodyPublishers.ofString(payload.toJSONString()))
                .build();
    }

    private static String failureWarning(TerminationCause cause, String locale, String detail) {
        boolean english = locale != null && locale.trim().toLowerCase(Locale.ROOT).startsWith("en");
        if (english) {
            String scope = switch (cause) {
                case SUPERSEDED -> "previous-version";
                case DEACTIVATED -> "deactivated workflow";
                case DELETED -> "deleted workflow";
            };
            return "Could not automatically terminate in-progress " + scope
                    + " runs; please check Praxis service health"
                    + (isBlank(detail) ? "." : " (" + detail + ").");
        }
        String scope = switch (cause) {
            case SUPERSEDED -> "旧版";
            case DEACTIVATED -> "已停用流程的";
            case DELETED -> "已删除流程的";
        };
        return "未能自动终止" + scope + "在途实例，请检查 Praxis 服务状态"
                + (isBlank(detail) ? "。" : "（" + detail + "）。");
    }

    private static String encodePathSegment(String value) {
        return URLEncoder.encode(value.trim(), StandardCharsets.UTF_8).replace("+", "%20");
    }

    private static String trimSlash(String value) {
        return value == null ? "" : value.replaceAll("/+$", "");
    }

    private static String trim(String value) {
        return value == null || value.isBlank() ? null : value.trim();
    }

    private static boolean isBlank(String value) {
        return value == null || value.isBlank();
    }

    private static String abbreviate(String value) {
        if (value == null) {
            return "";
        }
        return value.length() <= 300 ? value : value.substring(0, 300);
    }
}
