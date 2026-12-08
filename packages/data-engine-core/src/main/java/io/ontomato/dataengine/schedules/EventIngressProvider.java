package io.ontomato.dataengine.schedules;

import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.bean.trigger.Trigger;

/** Internal protocol adapter for one MQ ingress. It is not a user-facing product resource. */
interface EventIngressProvider {
  String kind();

  EventIngressSession open(Trigger trigger, JsonNode ingress, EventDelivery delivery);

  @FunctionalInterface
  interface EventDelivery {
    void accept(CloudEvent event) throws Exception;
  }

  interface EventIngressSession extends AutoCloseable {
    String fingerprint();
    @Override void close();
  }
}
