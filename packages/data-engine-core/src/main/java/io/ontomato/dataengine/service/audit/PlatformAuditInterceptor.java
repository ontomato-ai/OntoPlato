package io.ontomato.dataengine.service.audit;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.multipart.MultipartHttpServletRequest;
import org.springframework.web.servlet.HandlerInterceptor;

/**
 * Records state-changing controller requests and file transfers made through the data engine, so operations that
 * never pass through the workbench HTTP layer are still present in the unified audit trail.
 */
@Component
@RequiredArgsConstructor
public class PlatformAuditInterceptor implements HandlerInterceptor {
  private static final String START = PlatformAuditInterceptor.class.getName() + ".start";
  private static final Pattern READ_LIKE_POST = Pattern.compile(
      "(?i)(/(query|queryPage|search|list|preview|validate|test|verify|describe|options|lookup|count|check|"
          + "form|resolve|read|panel-reads?))(?:/|$)");
  private static final List<String> EXCLUDED_PREFIXES = List.of(
      "/sso/", "/api/data-query/sso/", "/internal/", "/health", "/error",
      "/observe/logs", "/api/data-query/observe/logs");

  private final PlatformAuditClient audit;

  @Override
  public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
    request.setAttribute(START, System.nanoTime());
    return true;
  }

  @Override
  public void afterCompletion(
      HttpServletRequest request, HttpServletResponse response, Object handler, Exception ex) {
    if (!(handler instanceof HandlerMethod)) return;
    String path = pathOf(request);
    if (EXCLUDED_PREFIXES.stream().anyMatch(path::startsWith)) return;
    String method = request.getMethod().toUpperCase(Locale.ROOT);
    List<String> fileNames = uploadedFileNames(request);
    String disposition = response.getHeader("Content-Disposition");
    boolean attachment = disposition != null && disposition.toLowerCase(Locale.ROOT).startsWith("attachment");
    boolean mutation = "POST".equals(method) || "PUT".equals(method) || "PATCH".equals(method) || "DELETE".equals(method);
    if (mutation && "POST".equals(method) && READ_LIKE_POST.matcher(path).find()) mutation = false;
    if (!mutation && !attachment && fileNames.isEmpty()) return;
    long started = request.getAttribute(START) instanceof Long value ? value : System.nanoTime();
    long durationMs = (System.nanoTime() - started) / 1_000_000L;
    audit.requestCompleted(request, response, path, durationMs, fileNames);
  }

  private static String pathOf(HttpServletRequest request) {
    String uri = request.getRequestURI();
    String context = request.getContextPath();
    if (context != null && !context.isEmpty() && uri.startsWith(context)) {
      return uri.substring(context.length());
    }
    return uri;
  }

  private static List<String> uploadedFileNames(HttpServletRequest request) {
    if (!(request instanceof MultipartHttpServletRequest multipart)) return List.of();
    var names = new ArrayList<String>();
    var fields = multipart.getFileNames();
    while (fields.hasNext()) {
      String field = fields.next();
      for (MultipartFile file : multipart.getFiles(field)) {
        String original = file.getOriginalFilename();
        if (original != null && !original.isBlank()) {
          names.add(original.trim());
          if (names.size() >= 100) return List.copyOf(names);
        }
      }
    }
    return List.copyOf(names);
  }
}
