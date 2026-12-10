package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.object;
import static org.junit.jupiter.api.Assertions.*;

import java.util.UUID;
import org.junit.jupiter.api.Test;

class CloudEventTest {
  @Test
  void acceptsOneCanonicalEnvelopeAcrossHttpAndMq() {
    var id = UUID.randomUUID();
    var event = CloudEvent.parse(object(
        "specversion", "1.0", "id", id, "source", "hr-system",
        "type", "employee.review.requested", "subject", "employee/staff01",
        "time", "2026-12-03T06:00:00Z", "datacontenttype", "application/json",
        "data", object("employeeId", "staff01")), id);
    assertEquals(id, event.id());
    assertEquals("staff01", event.data().path("employeeId").asText());
    assertTrue(event.accepts(java.util.List.of("employee.review.requested")));
    assertFalse(event.accepts(java.util.List.of("another.event")));
  }

  @Test
  void refusesAHeaderIdThatDoesNotMatchTheEventId() {
    var id = UUID.randomUUID();
    var error = assertThrows(ScheduleException.class, () -> CloudEvent.parse(object(
        "specversion", "1.0", "id", id, "source", "hr-system",
        "type", "employee.review.requested"), UUID.randomUUID()));
    assertEquals("IDEMPOTENCY_CONFLICT", error.code);
  }

  @Test
  void requiresAnObjectDataPayload() {
    var id = UUID.randomUUID();
    var error = assertThrows(ScheduleException.class, () -> CloudEvent.parse(object(
        "specversion", "1.0", "id", id, "source", "hr-system",
        "type", "employee.review.requested", "data", "not-an-object"), id));
    assertEquals("INVALID_REQUEST", error.code);
  }
}
