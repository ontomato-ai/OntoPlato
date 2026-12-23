package io.ontomato.dataengine.config;

import io.ontomato.dataengine.filter.CorsFilter;
import org.springframework.beans.factory.annotation.Value;
import jakarta.servlet.Filter;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.multipart.MultipartResolver;
import org.springframework.web.multipart.support.StandardServletMultipartResolver;
import org.springframework.web.servlet.DispatcherServlet;

@Configuration
public class WebConfiguration {
  @Bean
  public FilterRegistrationBean<CorsFilter> corsFilter(@Value("${ONTOMATO_CORS_ALLOWED_ORIGINS:}") String allowedOrigins) {
    var registration = new FilterRegistrationBean<CorsFilter>();
    registration.setFilter(new CorsFilter(allowedOrigins));
    registration.addUrlPatterns("/*");
    registration.setOrder(-1001);
    return registration;
  }

  /**
   * Prevents upstream servlet filters (such as Sa-Token body-param lookups) from calling Tomcat's
   * {@code Request.parseParts()} on Action multipart uploads, which would consume the stream and
   * enforce the global {@code spring.servlet.multipart.*} cap instead of {@code ACTION_FILE_MAX_MIB}.
   */
  @Bean
  public FilterRegistrationBean<Filter> actionMultipartIsolationFilter() {
    var registration = new FilterRegistrationBean<Filter>();
    registration.setFilter((request, response, chain) -> {
      if (request instanceof HttpServletRequest http && isActionMultipartRequest(http)) {
        chain.doFilter(new QueryOnlyParameterRequestWrapper(http), response);
        return;
      }
      chain.doFilter(request, response);
    });
    registration.addUrlPatterns("/action/execute", "/action/trial");
    registration.setOrder(-1000);
    return registration;
  }

  /**
   * Isolates Action execution and trial multipart uploads from global Servlet multipart parsing so
   * unrelated endpoints keep the deployment's existing {@code spring.servlet.multipart.*} limits
   * unchanged while Action uploads stream directly under {@code ACTION_FILE_MAX_MIB}.
   */
  @Bean(name = DispatcherServlet.MULTIPART_RESOLVER_BEAN_NAME)
  public MultipartResolver multipartResolver() {
    return new StandardServletMultipartResolver() {
      @Override
      public boolean isMultipart(HttpServletRequest request) {
        if (isActionMultipartPath(request)) {
          return false;
        }
        return super.isMultipart(request);
      }
    };
  }

  static boolean isActionMultipartPath(HttpServletRequest request) {
    String uri = request.getRequestURI();
    String contextPath = request.getContextPath();
    String path = (contextPath != null && !contextPath.isEmpty() && uri.startsWith(contextPath))
        ? uri.substring(contextPath.length())
        : uri;
    return "/action/execute".equals(path) || "/action/trial".equals(path);
  }

  static boolean isActionMultipartRequest(HttpServletRequest request) {
    if (!"POST".equalsIgnoreCase(request.getMethod()) || !isActionMultipartPath(request)) {
      return false;
    }
    String contentType = request.getContentType();
    return contentType != null && contentType.toLowerCase(Locale.ROOT).startsWith("multipart/");
  }

  /** Serves only URL query parameters so {@code getParameter*} never triggers Servlet multipart parsing. */
  static final class QueryOnlyParameterRequestWrapper extends HttpServletRequestWrapper {
    private Map<String, String[]> queryParams;

    QueryOnlyParameterRequestWrapper(HttpServletRequest request) {
      super(request);
    }

    private Map<String, String[]> parsedQueryParams() {
      if (queryParams != null) return queryParams;
      String raw = getQueryString();
      if (raw == null || raw.isEmpty()) {
        queryParams = Map.of();
        return queryParams;
      }
      Map<String, List<String>> grouped = new LinkedHashMap<>();
      for (String pair : raw.split("&")) {
        if (pair.isEmpty()) continue;
        int eq = pair.indexOf('=');
        String key = decode(eq >= 0 ? pair.substring(0, eq) : pair);
        String value = eq >= 0 ? decode(pair.substring(eq + 1)) : "";
        grouped.computeIfAbsent(key, ignored -> new ArrayList<>()).add(value);
      }
      Map<String, String[]> result = new LinkedHashMap<>(grouped.size());
      for (var entry : grouped.entrySet()) {
        result.put(entry.getKey(), entry.getValue().toArray(String[]::new));
      }
      queryParams = Collections.unmodifiableMap(result);
      return queryParams;
    }

    private static String decode(String value) {
      try {
        return URLDecoder.decode(value, StandardCharsets.UTF_8);
      } catch (IllegalArgumentException ignored) {
        return value;
      }
    }

    @Override
    public String getParameter(String name) {
      String[] values = parsedQueryParams().get(name);
      return values != null && values.length > 0 ? values[0] : null;
    }

    @Override
    public Map<String, String[]> getParameterMap() {
      return parsedQueryParams();
    }

    @Override
    public Enumeration<String> getParameterNames() {
      return Collections.enumeration(parsedQueryParams().keySet());
    }

    @Override
    public String[] getParameterValues(String name) {
      String[] values = parsedQueryParams().get(name);
      return values == null ? null : values.clone();
    }
  }
}
