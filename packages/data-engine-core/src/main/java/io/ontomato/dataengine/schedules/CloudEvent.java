package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.UUID;

/** The one event envelope accepted by every trigger ingress. */
record CloudEvent(
    UUID id,
    String source,
    String type,
    String subject,
    Instant time,
    ObjectNode data) {

  static CloudEvent parse(JsonNode input, UUID idempotencyKey) {
    if (input == null || !input.isObject()) throw bad("A CloudEvents JSON object is required");
    keys(input, "specversion", "id", "source", "type", "subject", "time", "datacontenttype", "data");
    if (!"1.0".equals(text(input, "specversion"))) throw bad("CloudEvent specversion must be 1.0");
    UUID id;
    try {
      id = UUID.fromString(text(input, "id"));
    } catch (IllegalArgumentException invalid) {
      throw bad("CloudEvent id must be a UUID");
    }
    if (idempotencyKey != null && !idempotencyKey.equals(id))
      throw new ScheduleException(409, "IDEMPOTENCY_CONFLICT",
          "Idempotency-Key must equal the CloudEvent id");
    String source = text(input, "source").trim();
    String type = text(input, "type").trim();
    if (source.isEmpty() || type.isEmpty()) throw bad("CloudEvent source and type are required");
    String subject = optionalText(input, "subject");
    if (subject != null) subject = subject.trim();
    Instant time = null;
    String timestamp = optionalText(input, "time");
    if (timestamp != null) {
      try {
        time = Instant.parse(timestamp);
      } catch (DateTimeParseException invalid) {
        throw bad("CloudEvent time must be an RFC 3339 timestamp");
      }
    }
    String contentType = optionalText(input, "datacontenttype");
    if (contentType != null && !"application/json".equals(contentType))
      throw bad("CloudEvent datacontenttype must be application/json");
    JsonNode payload = input.get("data");
    if (payload == null || payload.isNull()) payload = object();
    if (!payload.isObject()) throw bad("CloudEvent data must be an object");
    return new CloudEvent(id, source, type, subject, time, (ObjectNode) payload.deepCopy());
  }

  ObjectNode wire() {
    var value = object(
        "specversion", "1.0",
        "id", id.toString(),
        "source", source,
        "type", type,
        "datacontenttype", "application/json",
        "data", data);
    if (subject != null) value.put("subject", subject);
    if (time != null) value.put("time", time.toString());
    return value;
  }

  boolean accepts(List<String> eventTypes) {
    return eventTypes == null || eventTypes.isEmpty() || eventTypes.contains(type);
  }
}
