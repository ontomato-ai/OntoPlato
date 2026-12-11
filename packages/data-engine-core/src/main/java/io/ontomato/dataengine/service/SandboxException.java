package io.ontomato.dataengine.service;

import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

/** A sandbox admission failure retains its code and missing class scope across query HTTP boundaries. */
public class SandboxException extends ResponseStatusException {
  private final String code;
  private final List<String> missingClasses;

  public SandboxException(HttpStatus status, String reason) {
    this(status, reason, List.of());
  }

  public SandboxException(HttpStatus status, String reason, List<String> missingClasses) {
    super(status, reason);
    this.code = reason.split(":", 2)[0];
    this.missingClasses = missingClasses == null ? List.of() : List.copyOf(missingClasses);
  }

  public String getCode() { return code; }
  public List<String> missingClasses() { return missingClasses; }
}
