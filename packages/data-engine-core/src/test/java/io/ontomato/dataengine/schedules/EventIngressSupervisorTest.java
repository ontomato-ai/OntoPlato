package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.object;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.bean.trigger.Trigger;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;

class EventIngressSupervisorTest {
  @Test
  void startsOneConsumerPerActiveTriggerAndStopsItWhenTheDefinitionIsRemoved() throws Exception {
    var store = mock(TaskStore.class);
    var tasks = mock(PlatformTasks.class);
    var secrets = mock(TriggerSourceSecrets.class);
    var trigger = trigger();
    var ingress = object("kind", "kafka", "bootstrapServers", "kafka:9092",
        "topic", "hr.events", "consumerGroup", "employee-review");
    when(store.messageIngressTriggers()).thenReturn(List.of(trigger));
    when(secrets.ingressWithSecrets(trigger)).thenReturn(ingress);
    var provider = new FakeProvider();
    var supervisor = new EventIngressSupervisor(store, tasks, secrets, List.of(provider));

    supervisor.reconcile();
    assertEquals(1, provider.opened);
    supervisor.reconcile();
    assertEquals(1, provider.opened);
    provider.delivery.accept(CloudEvent.parse(object(
        "specversion", "1.0", "id", UUID.randomUUID(), "source", "hr",
        "type", "employee.review.requested", "data", object("employeeId", "staff-1")), null));
    verify(tasks).eventFromIngress(eq(trigger.id()), any(CloudEvent.class));

    when(store.messageIngressTriggers()).thenReturn(List.of());
    supervisor.reconcile();
    assertTrue(provider.session.closed);
  }

  private static Trigger trigger() {
    var definition = TaskDefinition.input(object(
        "title", "Employee review", "notifyEmail", null,
        "content", object(
            "source", object("kind", "event", "ingress", object(
                "kind", "kafka", "bootstrapServers", "kafka:9092", "topic", "hr.events",
                "consumerGroup", "employee-review"), "maxConcurrency", 2),
            "activation", object("kind", "workflow", "id", "employee-review", "inputs", object())),
        "frequency", object("kind", "event")), "UTC", false);
    return new Trigger("t1", "domain", "creator", "executor", List.of(), null,
        Trigger.PUBLISHED, 1, definition, null, object(), "en", true, null,
        null, null, 1, Instant.EPOCH, Instant.EPOCH);
  }

  private static final class FakeProvider implements EventIngressProvider {
    int opened;
    EventDelivery delivery;
    FakeSession session;

    @Override
    public String kind() { return "kafka"; }

    @Override
    public EventIngressSession open(Trigger trigger, JsonNode ingress, EventDelivery delivery) {
      opened += 1;
      this.delivery = delivery;
      this.session = new FakeSession(trigger.revision() + ":" + ingress);
      return session;
    }
  }

  private static final class FakeSession implements EventIngressProvider.EventIngressSession {
    private final String fingerprint;
    boolean closed;

    private FakeSession(String fingerprint) { this.fingerprint = fingerprint; }
    @Override public String fingerprint() { return fingerprint; }
    @Override public void close() { closed = true; }
  }
}
