package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.object;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.dataAdapter.SecretCipher;
import java.util.Base64;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentMatchers;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

class TriggerSourceSecretsTest {
  @Test
  void keepsIngressCredentialsOutOfTheDefinition() {
    var db = mock(JdbcTemplate.class);
    when(db.query(anyString(), ArgumentMatchers.<RowMapper<com.fasterxml.jackson.databind.JsonNode>>any(), eq("t1")))
        .thenReturn(List.of());
    var cipher = new SecretCipher(Base64.getEncoder().encodeToString(new byte[32]), SecretCipher.Mode.DUAL);
    var service = new TriggerSourceSecrets(db, cipher);
    var definition = TaskDefinition.input(object(
        "title", "HR events", "notifyEmail", null,
        "content", object(
            "source", object("kind", "event", "ingress", object(
                "kind", "kafka", "bootstrapServers", "kafka:9092", "topic", "hr.events",
                "consumerGroup", "employee-review", "username", "ontomato", "password", "secret-value")),
            "activation", object("kind", "workflow", "id", "employee-review", "inputs", object())),
        "frequency", object("kind", "event")), "UTC", false);

    var prepared = service.prepare("t1", definition);
    assertFalse(prepared.definition().source().ingress().has("password"));
    assertTrue(prepared.sealed().path("password").asText().startsWith(SecretCipher.PREFIX));
    assertEquals("secret-value", cipher.decrypt(prepared.sealed().path("password").asText()));
  }
}
