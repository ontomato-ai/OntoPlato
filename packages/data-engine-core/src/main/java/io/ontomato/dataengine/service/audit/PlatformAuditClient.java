package io.ontomato.dataengine.service.audit;

import cn.dev33.satoken.context.SaHolder;
import cn.dev33.satoken.stp.StpUtil;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.SaTokenSession;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

/**
 * Reports authentication events to the workbench-owned compliance audit store.
 *
 * <p>Audit delivery is asynchronous and best-effort: an unavailable workbench never blocks or fails a login, while a
 * bounded queue keeps an outage from growing memory without limit. Secrets (passwords, keys, credentials) are never
 * put into the event payload.</p>
 */
@Component
public class PlatformAuditClient {
  private static final Logger log = LoggerFactory.getLogger(PlatformAuditClient.class);
  private static final int QUEUE_CAPACITY = 1024;

  private final RestClient http;
  private final ThreadPoolExecutor executor;
  private final boolean configured;

  public PlatformAuditClient(
      @Value("${WORKBENCH_INTERNAL_URL:${AGENT_RUNTIME_CALLBACK_URL:http://127.0.0.1:3000}}") String url,
      @Value("${ONTOMATO_QUERY_SERVICE_TOKEN:}") String token) {
    this.configured = token != null && !token.isBlank();
    var requests = new SimpleClientHttpRequestFactory();
    requests.setConnectTimeout(3000);
    requests.setReadTimeout(5000);
    this.http = RestClient.builder()
        .requestFactory(requests)
        .baseUrl(url)
        .defaultHeader("X-Ontomato-Query-Service-Token", token == null ? "" : token)
        .build();
    var sequence = new AtomicInteger(1);
    this.executor = new ThreadPoolExecutor(
        1,
        1,
        0L,
        TimeUnit.MILLISECONDS,
        new ArrayBlockingQueue<>(QUEUE_CAPACITY),
        runnable -> {
          Thread thread = new Thread(runnable, "platform-audit-" + sequence.getAndIncrement());
          thread.setDaemon(true);
          return thread;
        },
        new ThreadPoolExecutor.DiscardPolicy());
  }

  public void loginSucceeded(User user, String method) {
    if (user == null) return;
    var event = baseEvent("login", "success");
    event.put("userId", user.getId());
    event.put("loginCode", user.getLoginCode());
    event.put("userName", user.getUserName());
    event.put("domainId", user.getDomainId());
    var details = new LinkedHashMap<String, Object>();
    details.put("method", safe(method, 40));
    event.put("details", details);
    submit(event);
  }

  public void loginFailed(String loginCode, String method, String reasonCode) {
    var event = baseEvent("login", "failure");
    event.put("loginCode", safe(loginCode, 255));
    var details = new LinkedHashMap<String, Object>();
    details.put("method", safe(method, 40));
    details.put("failureReason", safe(reasonCode, 80));
    event.put("details", details);
    submit(event);
  }

  public void logout(User user) {
    if (user == null) return;
    var event = baseEvent("logout", "success");
    event.put("userId", user.getId());
    event.put("loginCode", user.getLoginCode());
    event.put("userName", user.getUserName());
    event.put("domainId", user.getDomainId());
    submit(event);
  }

  /** Reports one completed controller request that changed state or moved a file. */
  public void requestCompleted(
      HttpServletRequest request,
      HttpServletResponse response,
      String path,
      long durationMs,
      List<String> fileNames) {
    User user = currentUser();
    if (user == null) return;
    String httpMethod = request.getMethod().toUpperCase(Locale.ROOT);
    String disposition = response.getHeader("Content-Disposition");
    boolean attachment = disposition != null && disposition.toLowerCase(Locale.ROOT).startsWith("attachment");
    String action = fileNames != null && !fileNames.isEmpty() ? "upload"
        : attachment ? "export"
        : switch (httpMethod) {
          case "POST" -> "create";
          case "PUT", "PATCH" -> "update";
          case "DELETE" -> "delete";
          default -> httpMethod.toLowerCase(Locale.ROOT);
        };
    String category = (fileNames != null && !fileNames.isEmpty()) || attachment ? "file" : "operation";
    var event = requestEvent(category, action, response.getStatus() >= 400 ? "failure" : "success", request);
    applyUser(event, user);
    event.put("method", httpMethod);
    event.put("path", safe(path, 1024));
    event.put("statusCode", response.getStatus());
    event.put("durationMs", (int) Math.min(Math.max(durationMs, 0), 86_400_000L));
    event.put("resourceType", resourceType(path));
    event.put("fileNames", fileNames == null ? List.of() : fileNames.stream().limit(100).toList());
    var details = new LinkedHashMap<String, Object>();
    details.put("httpMethod", httpMethod);
    if (attachment) {
      String fileName = fileNameFromDisposition(disposition);
      if (fileName != null && (fileNames == null || fileNames.isEmpty())) {
        event.put("fileNames", List.of(fileName));
      }
    }
    event.put("details", details);
    submit(event);
  }

  /** An explicit, semantic event for a controller operation whose HTTP shape alone does not say what happened. */
  public void operationEvent(
      String category,
      String action,
      String outcome,
      HttpServletRequest request,
      Map<String, Object> details) {
    User user = currentUser();
    if (user == null) return;
    var event = requestEvent(category, action, outcome, request);
    applyUser(event, user);
    event.put("method", request.getMethod().toUpperCase(Locale.ROOT));
    event.put("path", safe(request.getRequestURI().replaceFirst("^/api/data-query", ""), 1024));
    event.put("details", details == null ? Map.of() : details);
    submit(event);
  }

  private Map<String, Object> baseEvent(String action, String outcome) {
    var event = new LinkedHashMap<String, Object>();
    event.put("category", "auth");
    event.put("action", action);
    event.put("outcome", outcome);
    event.put("source", "data-engine");
    event.put("path", "/sso/" + action);
    HttpServletRequest request = currentRequest();
    if (request != null) {
      event.put("ipAddress", clientIp(request));
      String userAgent = request.getHeader("User-Agent");
      if (userAgent != null) event.put("userAgent", safe(userAgent, 1024));
    }
    return event;
  }

  private Map<String, Object> requestEvent(String category, String action, String outcome, HttpServletRequest request) {
    var event = new LinkedHashMap<String, Object>();
    event.put("category", category);
    event.put("action", action);
    event.put("outcome", outcome);
    event.put("source", "data-engine");
    applyRequestContext(event, request);
    return event;
  }

  private static void applyUser(Map<String, Object> event, User user) {
    event.put("userId", user.getId());
    event.put("loginCode", user.getLoginCode());
    event.put("userName", user.getUserName());
    event.put("domainId", user.getDomainId());
  }

  private static void applyRequestContext(Map<String, Object> event, HttpServletRequest request) {
    if (request == null) return;
    event.put("ipAddress", clientIp(request));
    String userAgent = request.getHeader("User-Agent");
    if (userAgent != null) event.put("userAgent", safe(userAgent, 1024));
  }

  private static User currentUser() {
    try {
      if (StpUtil.isLogin()) return SaTokenSession.getUserByToken(StpUtil.getTokenValue());
      var apiKey = ApiKeyRequest.current();
      return apiKey == null ? null : apiKey.user();
    } catch (RuntimeException ignored) {
      return null;
    }
  }

  private static String resourceType(String path) {
    if (path == null) return null;
    String[] segments = path.split("/");
    for (String segment : segments) {
      if (segment.isBlank() || "api".equals(segment) || "data-query".equals(segment)) continue;
      return safe(segment, 80);
    }
    return null;
  }

  private static String fileNameFromDisposition(String disposition) {
    if (disposition == null) return null;
    String marker = "filename=";
    int index = disposition.toLowerCase(Locale.ROOT).indexOf(marker);
    if (index < 0) return null;
    String value = disposition.substring(index + marker.length()).trim();
    int semicolon = value.indexOf(';');
    if (semicolon >= 0) value = value.substring(0, semicolon).trim();
    if (value.startsWith("\"") && value.endsWith("\"") && value.length() >= 2) {
      value = value.substring(1, value.length() - 1);
    }
    return value.isBlank() ? null : safe(value, 512);
  }

  private void submit(Map<String, Object> event) {
    if (!configured) return;
    executor.execute(() -> {
      try {
        http.post()
            .uri("/internal/audit/events")
            .contentType(MediaType.APPLICATION_JSON)
            .body(event)
            .retrieve()
            .toBodilessEntity();
      } catch (Exception error) {
        // Best-effort delivery: the login flow must stay independent of the audit transport.
        log.warn("Platform audit event delivery failed action={} reason={}", event.get("action"),
            error.getClass().getSimpleName());
      }
    });
  }

  private static HttpServletRequest currentRequest() {
    try {
      Object source = SaHolder.getRequest().getSource();
      return source instanceof HttpServletRequest request ? request : null;
    } catch (RuntimeException ignored) {
      return null;
    }
  }

  private static String clientIp(HttpServletRequest request) {
    String forwarded = request.getHeader("X-Forwarded-For");
    if (forwarded != null && !forwarded.isBlank()) {
      int comma = forwarded.indexOf(',');
      return safe(comma >= 0 ? forwarded.substring(0, comma) : forwarded, 128);
    }
    return safe(request.getRemoteAddr(), 128);
  }

  private static String safe(String value, int maxLength) {
    if (value == null) return null;
    String trimmed = value.trim();
    return trimmed.length() <= maxLength ? trimmed : trimmed.substring(0, maxLength);
  }
}
