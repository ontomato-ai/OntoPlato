package io.ontomato.dataengine.schedules;

import java.nio.charset.StandardCharsets;

final class EventIngressSupport {
  private EventIngressSupport() {}

  static CloudEvent parse(byte[] body) {
    if (body == null || body.length == 0) throw ScheduleJson.bad("CloudEvent body is empty");
    return CloudEvent.parse(ScheduleJson.parse(new String(body, StandardCharsets.UTF_8)), null);
  }

  /**
   * Broker admission failures that retrying the same payload cannot repair are acknowledged. Trigger-disabled and
   * dependency failures stay unacknowledged so the broker can redeliver after recovery.
   */
  static boolean permanent(Throwable error) {
    if (!(error instanceof ScheduleException refused)) return false;
    if ("TRIGGER_DISABLED".equals(refused.code) || "TASK_NOT_FOUND".equals(refused.code)) return false;
    if (refused.getStatusCode().value() == 401 || refused.getStatusCode().value() == 403) return false;
    return refused.getStatusCode().is4xxClientError();
  }
}
