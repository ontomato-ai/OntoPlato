package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

class ActionCallerCredentialTest {
  @Test
  void acceptsAtMostOneCredentialKind() {
    assertFalse(ActionCallerCredential.none().present());
    assertEquals("token", ActionCallerCredential.ofToken(" token ").token());
    assertEquals("api-key", ActionCallerCredential.ofApiKey(" api-key ").apiKey());
    assertThrows(IllegalArgumentException.class,
        () -> new ActionCallerCredential("token", "api-key"));
  }

  @Test
  void textNeverContainsCredentialValues() {
    assertFalse(ActionCallerCredential.ofToken("secret-token").toString().contains("secret-token"));
    assertFalse(ActionCallerCredential.ofApiKey("secret-key").toString().contains("secret-key"));
    assertTrue(ActionCallerCredential.ofApiKey("secret-key").present());
  }
}
