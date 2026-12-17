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

  private static TaskDefinition http(Object... ingress) {
    var fields = new Object[ingress.length + 2];
    fields[0] = "kind";
    fields[1] = "http";
    System.arraycopy(ingress, 0, fields, 2, ingress.length);
    return TaskDefinition.input(object(
        "title", "Feedback", "notifyEmail", null,
        "content", object(
            "source", object("kind", "event", "ingress", object(fields)),
            "activation", object("kind", "workflow", "id", "feedback", "inputs", object())),
        "frequency", object("kind", "event")), "UTC", false);
  }

  @Test
  void anHttpIngressIsPublicOnlyWhenItSaysSoAndThenNamesItsPerMinuteLimit() {
    assertFalse(http().publicIngress());
    assertFalse(http("access", "member").publicIngress());
    var open = http("access", "public", "maxPerMinute", 30);
    assertTrue(open.publicIngress());
    assertEquals(30, open.maxPerMinute());
  }

  @Test
  void rejectsAPerMinuteLimitThatDoesNotMatchPublicAccess() {
    for (var refused : List.<Runnable>of(
        () -> http("access", "public"),
        () -> http("access", "member", "maxPerMinute", 30),
        () -> http("maxPerMinute", 30),
        () -> http("access", "public", "maxPerMinute", 0),
        () -> http("access", "public", "maxPerMinute", 1.5),
        () -> http("access", "anyone"))) {
      assertEquals("INVALID_REQUEST", assertThrows(ScheduleException.class, refused::run).code);
    }
  }

  @Test
  void onlyTheHttpIngressHasAnAccessSetting() {
    var error = assertThrows(ScheduleException.class, () -> TaskDefinition.input(object(
        "title", "Broker", "notifyEmail", null,
        "content", object(
            "source", object("kind", "event", "ingress", object("kind", "rabbitmq", "host", "rabbit",
                "queue", "feedback", "access", "public", "maxPerMinute", 30)),
            "activation", object("kind", "workflow", "id", "feedback", "inputs", object())),
        "frequency", object("kind", "event")), "UTC", false));
    assertEquals("INVALID_REQUEST", error.code);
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
