package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import io.ontomato.dataengine.service.ActionCallerCredential;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;

class WriteFunctionOperationControllerCallerCredentialTest {
  @Test
  void readsEitherHostBoundCallerCredentialHeader() {
    MockHttpServletRequest token = new MockHttpServletRequest();
    token.addHeader("X-Ontomato-Caller-Token", " interactive-token ");
    assertEquals(ActionCallerCredential.ofToken("interactive-token"),
        WriteFunctionOperationController.callerCredential(token));

    MockHttpServletRequest apiKey = new MockHttpServletRequest();
    apiKey.addHeader("X-Ontomato-Caller-ApiKey", " background-api-key ");
    assertEquals(ActionCallerCredential.ofApiKey("background-api-key"),
        WriteFunctionOperationController.callerCredential(apiKey));

    assertEquals(ActionCallerCredential.none(),
        WriteFunctionOperationController.callerCredential(new MockHttpServletRequest()));
  }

  @Test
  void rejectsConflictingCallerCredentialHeaders() {
    MockHttpServletRequest request = new MockHttpServletRequest();
    request.addHeader("X-Ontomato-Caller-Token", "interactive-token");
    request.addHeader("X-Ontomato-Caller-ApiKey", "background-api-key");
    assertThrows(IllegalArgumentException.class,
        () -> WriteFunctionOperationController.callerCredential(request));
  }
}
