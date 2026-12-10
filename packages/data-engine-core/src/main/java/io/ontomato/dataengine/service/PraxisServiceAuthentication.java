package io.ontomato.dataengine.service;

import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

/**
 * Shared internal service credential for the workflow execution plane (Praxis).
 *
 * <p>Scoped exclusively to {@code /internal/praxis/**} and {@code /internal/domains/ids} so
 * Praxis never shares the workbench service token and cannot invoke unrelated internal
 * endpoints.</p>
 */
@Component
public class PraxisServiceAuthentication {
  public static final String HEADER = "X-Ontopraxis-Admin-Token";
  public static final String INTERNAL_PREFIX = "/internal/praxis/";
  private final String token;

  public PraxisServiceAuthentication(@Value("${ONTOPRAXIS_ADMIN_TOKEN:}") String token) {
    this.token = token == null ? "" : token.trim();
  }

  public static boolean allowsPath(String requestPath) {
    return requestPath != null
        && (requestPath.startsWith(INTERNAL_PREFIX)
            || io.ontomato.dataengine.controller.InternalDomainController.IDS_PATH.equals(
                requestPath));
  }

  public boolean authenticated(HttpServletRequest request) {
    if (request == null || token.isBlank()) return false;
    String supplied = request.getHeader(HEADER);
    return supplied != null
        && MessageDigest.isEqual(
            token.getBytes(StandardCharsets.UTF_8),
            supplied.trim().getBytes(StandardCharsets.UTF_8));
  }

  public void authenticate(HttpServletRequest request) {
    if (!authenticated(request)) {
      throw new ResponseStatusException(
          HttpStatus.FORBIDDEN, "Praxis service authorization is required");
    }
  }
}
