package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.vector.VectorNotReadyException;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.server.ResponseStatusException;

@RestControllerAdvice(assignableTypes = OntologyQueryController.class)
@Order(-100)
public class OntologyQueryErrors {
  private final LangService messages;

  public OntologyQueryErrors() {
    this((language, key) -> key);
  }

  @Autowired
  public OntologyQueryErrors(LangService messages) {
    this.messages = messages == null ? (language, key) -> key : messages;
  }

  @ExceptionHandler(VectorNotReadyException.class)
  public ResponseEntity<?> vectorNotReady(VectorNotReadyException error, HttpServletRequest request) {
    return failure(
        new AgentHttpException(HttpStatus.CONFLICT.value(), "VECTOR_NOT_READY", error.getMessage())
            .localized(VectorNotReadyException.MESSAGE_KEY, Map.of()),
        request);
  }

  public ResponseEntity<?> failure(Exception error) {
    return failure(error, null);
  }

  @ExceptionHandler(Exception.class)
  public ResponseEntity<?> failure(Exception error, HttpServletRequest request) {
    if (error instanceof VectorNotReadyException vectorNotReady) {
      return vectorNotReady(vectorNotReady, request);
    }
    if (error instanceof PlatformRefusalException refusal) {
      return ResponseEntity.status(refusal.getStatusCode()).body(BaseControllerAdvice.platformRefusalBody(refusal));
    }
    if (error instanceof AgentHttpException refused) {
      String code =
          refused.code() == null || refused.code().isBlank()
              ? "ONTOLOGY_QUERY_FAILED"
              : refused.code();
      String language = request == null ? null : request.getHeader(ControllerConst.LANG_HEADER_KEY);
      String message = refused.message(messages, language);
      return ResponseEntity.status(refused.status())
          .body(
              Map.of(
                  "error",
                  Map.of(
                      "code",
                      code,
                      "message",
                      message == null ? code : message)));
    }
    if (error instanceof OwnerRefusal refusal) {
      String code =
          refusal.code() == null || refusal.code().isBlank()
              ? "ONTOLOGY_QUERY_FAILED"
              : refusal.code();
      String message = refusal.getMessage();
      return ResponseEntity.status(422)
          .body(
              Map.of(
                  "error",
                  Map.of(
                      "code",
                      code,
                      "message",
                      message == null ? refusal.getClass().getSimpleName() : message)));
    }
    int status =
        error instanceof ResponseStatusException e
            ? e.getStatusCode().value()
            : error instanceof IllegalArgumentException
                || error instanceof io.ontomato.dataengine.dataAdapter.DslContractViolationException ? 400 : 500;
    String message =
        error instanceof ResponseStatusException e ? e.getReason() : error.getMessage();
    return ResponseEntity.status(status)
        .body(
            Map.of(
                "error",
                Map.of(
                    "code",
                    "ONTOLOGY_QUERY_FAILED",
                    "message",
                    message == null ? error.getClass().getSimpleName() : message)));
  }
}
