package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.object;
import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import org.junit.jupiter.api.Test;

class EventIngressDefinitionTest {
  @Test
  void acceptsTheThreeSupportedMqIngressShapes() {
    for (var ingress : List.of(
        object("kind", "kafka", "bootstrapServers", "kafka:9092", "topic", "hr.events",
            "consumerGroup", "employee-review", "eventTypes", List.of("employee.review.requested")),
        object("kind", "rabbitmq", "host", "rabbit", "port", 5672, "queue", "employee-review",
            "declareQueue", true),
        object("kind", "activemq", "brokerUrl", "tcp://activemq:61616", "queue", "employee-review"))) {
      var definition = TaskDefinition.input(object(
          "title", "Employee review", "notifyEmail", null,
          "content", object(
              "source", object("kind", "event", "ingress", ingress, "orderingKey", "/employeeId",
                  "maxConcurrency", 2),
              "activation", object("kind", "workflow", "id", "employee-review", "inputs", object())),
          "frequency", object("kind", "event")), "UTC", false);
      assertEquals("event", definition.source().kind());
      assertEquals(ingress.path("kind").asText(), definition.source().ingressKind());
      assertEquals("/employeeId", definition.source().orderingKey());
    }
  }

  @Test
  void rejectsAnMqIngressWithoutItsRequiredDestination() {
    var error = assertThrows(ScheduleException.class, () -> TaskDefinition.input(object(
        "title", "Broken Kafka", "notifyEmail", null,
        "content", object(
            "source", object("kind", "event", "ingress", object(
                "kind", "kafka", "bootstrapServers", "kafka:9092", "consumerGroup", "group")),
            "activation", object("kind", "workflow", "id", "employee-review", "inputs", object())),
        "frequency", object("kind", "event")), "UTC", false));
    assertEquals("INVALID_REQUEST", error.code);
  }
}
