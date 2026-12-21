package io.ontomato.dataengine.filter;

import jakarta.servlet.*;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.web.cors.CorsConfiguration;
import org.springframework.web.cors.CorsUtils;

import java.io.IOException;
import java.util.Arrays;
import java.util.List;
import java.util.Set;

public class CorsFilter implements Filter {
    private static final String METHODS = "GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS";
    private static final Set<String> ALLOWED_METHODS = Set.of(METHODS.split(", "));
    private static final String HEADERS = "Accept-Language, Authorization, Content-Type, tk, X-API-Key, X-Client-Id, "
            + "X-Requested-With, X-Correlation-Id, X-Ontomato-Session-Activity";
    private final Set<String> origins;
    private final CorsConfiguration policy = new CorsConfiguration();

    public CorsFilter(String configuredOrigins) {
        origins = Set.copyOf(Arrays.stream(configuredOrigins.split(",")).map(String::trim)
                .filter(origin -> origin.matches("https?://(?:[A-Za-z0-9.-]+|\\[[0-9a-fA-F:]+\\])(?::[0-9]{1,5})?"))
                .toList());
        policy.setAllowedHeaders(List.of(HEADERS.split(", ")));
    }

    @Override
    public void doFilter(ServletRequest req, ServletResponse res, FilterChain chain) throws IOException, ServletException {
        HttpServletResponse response = (HttpServletResponse) res;
        HttpServletRequest request = (HttpServletRequest) req;
        String origin = request.getHeader("Origin");
        boolean preflight = CorsUtils.isPreFlightRequest(request);

        if (!origins.isEmpty()) response.addHeader("Vary", "Origin");
        if (preflight) {
            response.addHeader("Vary", "Access-Control-Request-Method, Access-Control-Request-Headers");
        }
        if (origin == null || !origins.contains(origin)) {
            if (preflight) response.setStatus(HttpServletResponse.SC_FORBIDDEN);
            else chain.doFilter(req, res);
            return;
        }

        if (preflight) {
            String headers = request.getHeader("Access-Control-Request-Headers");
            List<String> requestedHeaders = headers == null ? List.of() : Arrays.stream(headers.split(","))
                    .map(String::trim).toList();
            if (!ALLOWED_METHODS.contains(request.getHeader("Access-Control-Request-Method"))
                    || !requestedHeaders.isEmpty() && !requestedHeaders.equals(policy.checkHeaders(requestedHeaders))) {
                response.setStatus(HttpServletResponse.SC_FORBIDDEN);
                return;
            }
            response.setHeader("Access-Control-Allow-Methods", METHODS);
            response.setHeader("Access-Control-Allow-Headers", HEADERS);
            response.setHeader("Access-Control-Max-Age", "600");
        }
        response.setHeader("Access-Control-Allow-Origin", origin);
        response.setHeader("Access-Control-Expose-Headers", "X-Correlation-Id");
        if (preflight) response.setStatus(HttpServletResponse.SC_NO_CONTENT);
        else chain.doFilter(req, res);
    }
}
