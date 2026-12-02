package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;

import com.alibaba.fastjson2.JSONObject;
import java.net.http.HttpRequest;
import java.time.Duration;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/** Ensures host runtime calls leave model chat timeout ownership solely to the model gateway. */
class AgentRuntimeClientTimeoutTest {
  @Test
  void modelChatRequestCarriesNoHostTimeout() {
    var client = new AgentRuntimeClient("http://127.0.0.1:3001", "secret-token", "http://127.0.0.1:18087");

    HttpRequest chatRequest = ReflectionTestUtils.invokeMethod(
        client, "request", "domain-a", "corr-1", "/v1/models/chat", "POST",
        JSONObject.of("model", "default"), null, false);
    assertNotNull(chatRequest);
    assertTrue(chatRequest.timeout().isEmpty(),
        "Host must not impose a fixed timeout on /v1/models/chat; model gateway owns timeout and retries");

    HttpRequest genericRequest = ReflectionTestUtils.invokeMethod(
        client, "request", "domain-a", "corr-1", "/v1/health", "GET", null, null, false);
    assertNotNull(genericRequest);
    assertEquals(Duration.ofSeconds(30), genericRequest.timeout().orElseThrow());
  }
}
