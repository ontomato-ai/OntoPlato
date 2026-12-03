package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;

import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/** Ensures non-JSON 404 runtime responses remain 404 so missing-resource cleanup can settle. */
class AgentRuntimeClientFailureTest {
  @Test
  void preserves404WhenRuntimeBodyIsNotJson() {
    var client =
        new AgentRuntimeClient("http://127.0.0.1:3001", "secret-token", "http://127.0.0.1:18087");

    for (String body : new String[] {"", "Not Found", "<html>404</html>", "{}"}) {
      AgentHttpException error = ReflectionTestUtils.invokeMethod(client, "failure", 404, body);
      assertNotNull(error);
      assertEquals(404, error.status());
      assertEquals("NOT_FOUND", error.code());
    }
  }

  @Test
  void parsesStructuredRuntimeErrorAndMapsOtherNonJsonFailuresTo503() {
    var client =
        new AgentRuntimeClient("http://127.0.0.1:3001", "secret-token", "http://127.0.0.1:18087");

    AgentHttpException structured =
        ReflectionTestUtils.invokeMethod(
            client,
            "failure",
            404,
            "{\"error\":{\"code\":\"RUN_NOT_FOUND\",\"message\":\"Run missing\"}}");
    assertNotNull(structured);
    assertEquals(404, structured.status());
    assertEquals("RUN_NOT_FOUND", structured.code());
    assertEquals("Run missing", structured.getMessage());

    AgentHttpException gatewayError =
        ReflectionTestUtils.invokeMethod(client, "failure", 502, "<html>Bad Gateway</html>");
    assertNotNull(gatewayError);
    assertEquals(503, gatewayError.status());
    assertEquals("DEPENDENCY_UNAVAILABLE", gatewayError.code());
  }
}
